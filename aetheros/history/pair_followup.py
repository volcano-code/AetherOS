"""R4-06 independent supplement. A failed attempt is final only for its own slot."""

from pathlib import Path
from time import monotonic_ns

from aetheros.integrations.hermes.completion import AdmissionError
from aetheros.integrations.hermes.workspace_client import parse_protocol_json
from . import pair_agent as agent, pair_batch as batch, pair_protocol as base, pair_score
from .admission import require
from .admit_runner import fingerprint
from .pilot_batch import save
from .snapshot import digest

PARENT = base.ROOT / "docs/evidence/r4-05/protocol.json"
PARENT_SHA = "ca8ff619b45a3a895800c638dbc41487e302403736fab8ce22c316506d76c146"
PRIMARY = "665a63f659fe9cbe1c50b5c62b7578fb05317e6072c8f3a8f97e267e6663ae8d"
POLICY = base.ROOT / "docs/evidence/r4-06/supplement/protocol.json"


def protocol():
    policy = base.check(PARENT, PARENT_SHA)
    policy["version"] = "R4-06.1"
    policy["metrics"]["interruption"] = "seal_failed_slot_continue_without_retry"
    policy["supplement"] = dict(
        parent_protocol=PARENT_SHA, primary_batch_sha256=PRIMARY,
        scope="separate_authorized_replication", merge_with_primary=False,
        model_changes=False, trials_per_slot=1, order="unchanged",
        grade_on="sealed_batch_only", unknown_counters="null_with_partial_evidence_separate",
        source_sha256={p.name: digest(p.read_bytes()) for p in (
            Path(__file__), Path(__file__).with_name("followup_grade.py"),
            base.ROOT / "scripts/aetheros_oss_followup.py")})
    return policy


def check(approved):
    policy = base.load_checked(POLICY, approved)
    require(fingerprint(policy) == fingerprint(protocol()), "supplement changed")
    return policy


def classify(exc):
    """Export only a fixed category, never arbitrary exception text or local paths."""
    if isinstance(exc, TimeoutError):
        return "timeout"
    if isinstance(exc, AdmissionError) and str(exc) == "provider_failure":
        cause = exc.__context__
        if isinstance(cause, ValueError):
            # The worker bundles multiple causes under a single label; no finer inference.
            return {
                "uncorrelated local completion": "completion_not_confirmed",
                "invalid local counters": "invalid_local_counters",
                "unclean local response": "unclean_local_response",
            }.get(str(cause), "provider_failure")
        return "provider_failure"
    if isinstance(exc, AdmissionError):
        return "unconfirmed_turn"
    if isinstance(exc, ValueError):
        return "unconfirmed_evidence"
    return "execution_error"


async def generate(repo, folder, approved):
    plan = check(approved)
    base.preflight(repo, images=True)
    folder.mkdir(mode=0o700)
    save(folder / "policy.json", plan)
    results = []
    with batch._lock(folder):
        for slot in pair_score.schedule():
            path = folder / slot["id"]
            require(not path.exists(), "slot already consumed")
            start = monotonic_ns()
            try:
                await batch._generate_slot(repo, slot, path)
            except Exception as exc:
                # Do not catch process cancellation / KeyboardInterrupt. A filesystem
                # failure recording the interruption also halts instead of retrying.
                path.mkdir(mode=0o700, exist_ok=True)
                save(path / "failure.json", dict(slot=slot["id"], category=classify(exc),
                                                 wall_ms=(monotonic_ns() - start) // 1_000_000))
                record = dict(slot=slot, status="unknown", partial=batch._earlier(path))
            else:
                record = dict(slot=slot, **{k: parse_protocol_json(batch._regular(path / (k + ".json")))
                                            for k in ("trace", "proposal")})
            results.append(record)
            print(slot["id"], record.get("status") or record["proposal"]["status"], flush=True)
        frozen = dict(policy=plan, results=results)
        save(folder / "frozen.json", frozen)
    return digest((folder / "frozen.json").read_bytes())


def reconstruct(repo, frozen, *, folder=None):
    """Validate the entire batch before any grading. Replay never consumes external patches."""
    require(frozen.keys() == {"policy", "results"}
            and fingerprint(frozen["policy"]) == fingerprint(protocol()), "wrong follow-up protocol")
    if folder is not None:
        batch._matching(folder / "policy.json", frozen["policy"])
        batch._matching(folder / "frozen.json", frozen)
        expected = {"policy.json", "frozen.json", *(s["id"] for s in pair_score.schedule())}
        require({p.name for p in folder.iterdir()} == expected, "unexpected or consumed batch")
    patches, sessions, indexes = [], set(), {}
    for slot, row in zip(pair_score.schedule(), frozen["results"], strict=True):
        require(row["slot"] == slot, "schedule drift")
        path = folder / slot["id"] if folder else None
        if row.get("status") == "unknown":
            require(row.keys() == {"slot", "status", "partial"} and "failure.json" in row["partial"],
                    "unrecorded interrupted dispatch")
            if path:
                require(batch._earlier(path) == row["partial"], "changed partial record")
            patches.append(None)
            continue
        require(row.keys() == {"slot", "proposal", "trace"}, "incomplete slot")
        task = agent.view(slot["case"], repo)
        trace = row["trace"]
        if "turns" in trace:
            from . import pair_rejection
            require(slot["arm"] == "B", "unexpected rejection")
            receipt, patch = pair_rejection.reconstruct(task, trace), None
            if path:
                observed = pair_rejection.from_disk(task, path, receipt["elapsed_ms"])
                require(fingerprint(observed) == fingerprint(trace), "changed rejection")
        else:
            receipt, patch = agent.reconstruct(task, slot["arm"], trace)
            if path:
                batch._slot_files(path, trace, receipt, patch)
        require(fingerprint(receipt) == fingerprint(row["proposal"]), "proposal changed")
        require(sessions.isdisjoint(receipt["sessions"]), "model session reused")
        sessions.update(receipt["sessions"])
        rev = receipt["index_revision"]
        require(indexes.setdefault(slot["case"], rev) == rev, "unequal index")
        patches.append(patch)
    return patches


def validate(repo, folder, approved):
    frozen = base.load_checked(folder / "frozen.json", approved)
    return frozen, reconstruct(repo, frozen, folder=folder)
