"""Read-only offline scoring on a frozen single-file candidate.

The independent driver transmits *observations* only. It never receives
expected outcomes or a reference implementation. No output from this suite
should be sent to a model or used as a reason to retry a repair.
"""

from dataclasses import asdict, dataclass, replace
from pathlib import Path
import tempfile
from uuid import uuid4

from aetheros.integrations.hermes.workspace_client import parse_protocol_json
from aetheros.ledger.models import canonical_json
from aetheros.testing.backend import BackendUnavailable, DockerTestBackend, TestBackendResult
from aetheros.testing.snapshot import SnapshotError, SnapshotStore
from aetheros.workspaces.files import WorkspaceSpec, _text_bytes

from .agent_cases import PUBLIC, readonly, references
from .catalog import Task, _sha, driver
from .private_driver import private_driver


@dataclass(frozen=True, slots=True)
class Grade:
    task: str
    suite: str
    status: str
    reason: str
    total: int
    matched: int | None
    suite_sha256: str
    source_sha256: str | None
    run_id: str | None
    backend_digest: str | None
    duration_ms: int | None
    feedback_codes: tuple[str, ...] = ()

    def to_dict(self) -> dict:
        return asdict(self)


def _validate(task, suite):
    if type(task) is not Task or PUBLIC.get(task.slug) is not task:
        raise ValueError("unknown task version")
    if suite not in ("development", "independent"):
        raise ValueError("unknown evaluation suite")


def _driver(task: Task, suite: str) -> str:
    if PUBLIC.get(task.slug) is task:
        return driver(task, suite)
    return private_driver(task, suite)


def _assess(task: Task, suite: str, result: TestBackendResult | None) -> Grade:
    examples = task.development if suite == "development" else task.independent
    script = _driver(task, suite)
    digest = _sha(script if suite == "development" else canonical_json({
        "driver": script, "expected": examples.outcomes,
    }))
    grade = Grade(
        task.slug, suite, "blocked", "backend_unavailable", len(examples.outcomes), None,
        digest, None, result.run_id if result else None, result.backend_digest if result else None,
        result.duration_ms if result else None,
    )
    if result is None:
        return grade
    if result.status not in {"passed", "failed"} or result.oom_killed:
        return replace(grade, reason="oom" if result.oom_killed else result.reason_code)
    invalid = replace(grade, status="invalid", reason="missing_or_invalid_observations")
    if not grade.total or len(result.stdout) > 17_000:
        return invalid
    try:
        data = parse_protocol_json(result.stdout.encode())
        if (type(data) is not dict or set(data) != {"case", "values"}
                or data["case"] != f"{task.slug}:{suite}:1"
                or type(data["values"]) is not list or len(data["values"]) != grade.total
                or canonical_json(data) + "\n" != result.stdout):
            return invalid
        observations = zip(data["values"], examples.outcomes, strict=True)
        missed = [i for i, (value, expected) in enumerate(observations)
                  if canonical_json(value) != expected]
    except (ValueError, TypeError, RecursionError, OverflowError):
        return invalid
    # Only the developer suite is expected to exit nonzero on a wrong value.
    # A child crash, a fake success log and an assertion mismatch must not
    # cause the same state transition.
    mismatch = bool(missed)
    expected_exit = int(suite == "development" and mismatch)
    if result.exit_code != expected_exit:
        return replace(invalid, reason="command_disagrees")
    return replace(
        grade, status="failed" if mismatch else "passed", matched=grade.total - len(missed),
        reason="assertion_mismatch" if mismatch else "all_matched",
        feedback_codes=tuple(task.development_codes[i] for i in missed) if expected_exit else (),
    )


def check_development(task: Task, result: TestBackendResult) -> Grade:
    """Recheck approved evidence without dispatch. Caller verifies snapshot binding."""
    _validate(task, "development")
    if not isinstance(result, TestBackendResult):
        raise TypeError("verified backend result required")
    return _assess(task, "development", result)


def grade(
    task: Task, source: str, backend: DockerTestBackend, *, suite: str = "independent",
) -> Grade:
    """Trusted offline evaluation only. No paths, commands, or tests from the candidate."""
    _validate(task, suite)
    return _grade_snapshot(task, source, backend, suite)


def _grade_snapshot(task: Task, source: str, backend: DockerTestBackend, suite: str) -> Grade:
    """Internal executor shared with sealed fixture QA after split validation."""
    raw = _text_bytes(source)
    if not isinstance(backend, DockerTestBackend):
        raise TypeError("a local Docker backend is required")
    run_id = str(uuid4())

    def blocked(reason):
        return replace(_assess(task, suite, None), reason=reason, source_sha256=_sha(source),
                       run_id=run_id, backend_digest=backend.digest)

    try:
        with tempfile.TemporaryDirectory(prefix="aetheros-grade-") as directory:
            root = Path(directory) / "input"
            (root / "tests").mkdir(parents=True)
            (root / task.path).write_bytes(raw)
            (root / "tests/__init__.py").write_bytes(b"")
            (root / "tests/test_contract.py").write_text(_driver(task, suite), encoding="utf-8")
            for path, text in references(task).items():
                (root / path).parent.mkdir(exist_ok=True)
                (root / path).write_text(text, encoding="utf-8")
            workspace = WorkspaceSpec(
                root, (task.path,), "evaluation-" + task.slug,
                read_only_paths=readonly(task),
            )
            store = SnapshotStore(Path(directory) / "snapshots")
            snapshot = store.capture(
                workspace, run_id=run_id, expected_revision=store.revision_for(workspace),
            )
            store.validate(snapshot)
            result = backend.run(run_id=run_id, snapshot_root=snapshot.root)
            store.validate(snapshot)
            if (not isinstance(result, TestBackendResult) or result.run_id != run_id
                    or result.image_id != backend.image_id or result.backend_digest != backend.digest):
                return blocked("unbound_result")
    except BackendUnavailable:
        return blocked("backend_unavailable")
    except SnapshotError:
        return blocked("snapshot_unverified")
    except OSError:
        return blocked("host_io_failure")
    return replace(_assess(task, suite, result), source_sha256=_sha(source), run_id=run_id)
