"""Recompute the delivery from the historical parent without a model or user ledger."""

from aetheros.integrations.hermes.workspace_client import parse_protocol_json
from aetheros.ledger.models import LedgerEvent, verify_event
from aetheros.ledger.store import GENESIS_HASH
from .contract import contract, run_suite
from .proposal import goal_for, render
from .snapshot import LICENSE_SHA, TARGET, checkout, digest
from .workflow import STREAM, intake, manifest


def _require(condition):
    if not condition:
        raise ValueError("inconsistent historical evidence")


def _validate(report, source):
    """Reconstruct omitted diff context before verifying all hash links and approvals."""
    events = list(report["events"])
    previous = GENESIS_HASH
    index = 0

    def take(kind, actors=("host",), action=None):
        nonlocal index, previous
        _require(index < len(events))
        row = events[index]
        event = LedgerEvent(**row)
        _require(event.stream_id == STREAM and event.event_type == kind and event.actor_id in actors)
        verify_event(event, previous, index + 1)
        if action:
            _require(event.payload == dict(action=action, reviewed=previous))
        previous = event.event_hash
        index += 1
        return event.payload

    def approve(action):
        take("approved", ("operator", "assistant"), action)

    while True:
        _require(index < len(events))
        stage = events[index]["event_type"]
        _require(stage in ("clarify", "ready"))
        entry = take(stage, ("operator",))
        fields, questions = intake(entry["request"])
        _require(entry == dict(version=index, request=fields, questions=questions, manifest=manifest()))
        _require(bool(questions) == (stage == "clarify"))
        if not questions:
            break
    approve("reproduce")
    original = take("reproduced")
    approve("propose")
    turn = take("generated", ("hermes",))
    metrics = turn["metrics"]
    usage, runtime = metrics["usage"], turn["runtime"]
    _require(turn["prompt_sha256"] == digest(goal_for(fields, source).encode())
             and metrics["local_inference"]["response_sha256"] == digest(turn["response"].encode())
             and metrics["provider_attempts"] == runtime["requests"] == 1
             and metrics["live_attempts"] == 0 and metrics["usage_source"] == "ollama"
             and runtime["termination_confirmed"] and runtime["cleanup_confirmed"]
             and usage["prompt_tokens"] + usage["completion_tokens"] == usage["total_tokens"])
    candidate, patch = render(source, turn["response"])
    _require(index < len(events) and "patch" not in events[index]["payload"])
    events[index] = dict(events[index], payload=dict(events[index]["payload"], patch=patch.decode()))
    proposed = take("proposed")
    _require(proposed["candidate_sha256"] == digest(candidate)
             and proposed["patch_sha256"] == digest(patch) and proposed["metrics"] == metrics)
    approve("apply")
    if index < len(events) and events[index]["event_type"] == "failed":
        _require(take("failed") == dict(action="apply", reason="CalledProcessError"))
        approve("apply")
    _require(take("applied") == dict(candidate_sha256=digest(candidate), suites=contract()))
    approve("test")
    tested = take("tested")
    _require(tested["patch_sha256"] == digest(patch))
    approve("export")
    _require(index == len(events))
    return candidate, patch, original, tested["grades"]


def verify(repo, *, bundle=None, report_path=None):
    if (bundle is None) == (report_path is None):
        raise ValueError("supply one report or delivery directory")
    report = parse_protocol_json((report_path or bundle / "report.json").read_bytes())
    _require(set(report) == {"events", "clean"})
    run_ids = set()

    def compare(observed, recorded):
        _require(recorded["run_id"] not in run_ids)
        run_ids.add(recorded["run_id"])
        stable = {k: v for k, v in observed.items() if k not in ("run_id", "duration_ms")}
        _require(all(recorded[k] == v for k, v in stable.items()))
        _require(type(recorded["duration_ms"]) is int and recorded["duration_ms"] >= 0)

    with checkout(repo) as root:
        candidate, patch, original, tested = _validate(report, (root / TARGET).read_bytes())
        if bundle:
            _require((bundle / "fix.patch").read_bytes() == patch
                     and digest((bundle / "LICENSE").read_bytes()) == LICENSE_SHA)
        baseline = run_suite(root, "regression", original=True)
        compare(baseline, original)
    with checkout(repo, patch) as root:
        _require((root / TARGET).read_bytes() == candidate)
        grades = [run_suite(root, suite) for suite in contract()]
        for actual, first, clean in zip(grades, tested, report["clean"], strict=True):
            _require(actual["matched"] == actual["total"])
            compare(actual, first)
            compare(actual, clean)
    return dict(status="verified", patch_sha256=digest(patch), baseline=baseline, grades=grades)
