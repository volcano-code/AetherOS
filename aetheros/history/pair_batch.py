"""Freeze all slots before scripted approval. A stopped execution never dispatches twice."""

from contextlib import contextmanager
import fcntl
import re
import stat
from time import monotonic_ns
from uuid import UUID, uuid4

from aetheros.integrations.hermes.workspace_client import parse_protocol_json
from aetheros.security.approval import ApprovalRequest, decide
from aetheros.testing.backend import DockerTestBackend
from . import locator, pair_agent as agent, pair_judge, pair_protocol as policy, pair_score
from .admission import require
from .admit_runner import fingerprint
from .pilot_batch import save
from .pilot_files import _encoded
from .pilot_review import equivalent
from .snapshot import digest


def _regular(path):
    info = path.lstat()
    require(stat.S_ISREG(info.st_mode) and info.st_nlink == 1 and info.st_size < 4 * 1024**2,
            "unexpected evidence file")
    return path.read_bytes()


def _matching(path, obj):
    require(_regular(path) == _encoded(obj), "evidence changed")


def _slot_files(path, trace, proposal, patch):
    """Bind every turn and patch on disk, including count and local MCP settlement."""
    expected = {"trace.json": _encoded(trace), "proposal.json": _encoded(proposal)}
    if patch:
        expected["fix.patch"] = patch

    def expect_turn(label, turn):
        expected[label + ".started"] = turn["prompt_sha256"].encode()
        expected[label + ".json"] = _encoded(turn)

    if proposal["arm"] == "A":
        if trace["location"]:
            expect_turn("fixed", trace["location"])
    else:
        report = trace["location"]
        for i, step in enumerate(report["steps"], 1):
            expect_turn(f"autonomous/turn-{i}", step["turn"])
        expected["autonomous/report.json"] = _encoded(report)
        # SQLite itself is private. Check the live, locally settled read events as well.
        expected["autonomous/reads.sqlite"] = None
    if trace["editor"]:
        expect_turn("edit", trace["editor"])
    children = list(path.rglob("*"))
    require(not path.is_symlink() and not any(p.is_symlink() for p in children),
            "links in evidence")
    files = {p.relative_to(path).as_posix() for p in children if not p.is_dir()}
    require(files == expected.keys(), "extra or missing attempts")
    for name, raw in expected.items():
        actual = _regular(path / name)
        require(raw is None or raw == actual, "slot altered")
    if proposal["arm"] == "B":
        locator.check_local(trace["location"], path / "autonomous")


@contextmanager
def _lock(folder):
    # Use the pre-existing protocol file so a crashed writer leaves no stale lock.
    with (folder / "policy.json").open("rb") as handle:
        fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
        yield


def _earlier(path):
    require(not path.is_symlink(), "linked slot")
    data = {}
    for p in sorted(path.rglob("*")):
        require(not p.is_symlink(), "linked interruption record")
        if not p.is_dir():
            data[p.relative_to(path).as_posix()] = digest(_regular(p))
    return data


def _gather(folder, plan, pilot):
    rows, halted = [], False
    for slot in pair_score.schedule(pilot):
        path = folder / slot["id"]
        if (path / "proposal.json").is_file():
            require(not halted, "dispatch after interruption")
            rows.append(dict(slot=slot, trace=parse_protocol_json(_regular(path / "trace.json")),
                             proposal=parse_protocol_json(_regular(path / "proposal.json"))))
        elif path.exists():
            require(not halted, "multiple unconfirmed slots")
            rows.append(dict(slot=slot, status="unknown", partial=_earlier(path)))
            halted = True
        else:
            rows.append(dict(slot=slot, status="missing"))
            halted = True
    return dict(policy=plan, results=rows)


def _seal(folder, plan, pilot):
    require(not (folder / "frozen.json").exists(), "already frozen")
    _matching(folder / "policy.json", plan)
    records = _gather(folder, plan, pilot)
    require(any(r.get("status") != "missing" for r in records["results"]), "empty batch")
    save(folder / "frozen.json", records)
    return digest((folder / "frozen.json").read_bytes())


def seal_interrupted(folder, plan, pilot):
    with _lock(folder):
        return _seal(folder, plan, pilot)


async def _generate_slot(repo, slot, path):
    task = agent.view(slot["case"], repo)
    started = monotonic_ns()
    try:
        await agent.propose(task, slot["arm"], path)
    except ValueError:
        if slot["arm"] != "B":
            raise
        # Only a deterministically reproducible bad model answer can end this
        # slot as invalid. Infrastructure failures still halt the whole run.
        from . import pair_rejection
        trace = pair_rejection.from_disk(task, path, (monotonic_ns()-started)//1_000_000)
        receipt = pair_rejection.reconstruct(task, trace)
        save(path / "trace.json", trace)
        save(path / "proposal.json", receipt)


async def generate(repo, folder, plan, pilot):
    folder.mkdir(mode=0o700)
    save(folder / "policy.json", plan)
    with _lock(folder):
        for slot in pair_score.schedule(pilot):
            await _generate_slot(repo, slot, folder / slot["id"])
        return _seal(folder, plan, pilot)


def validate(repo, frozen, approved, plan, pilot, folder=None, *, closing=False):
    """Rebuild all candidate bytes before any test. Never consume an external patch."""
    require(digest(_encoded(frozen)) == approved and frozen.keys() == {"policy", "results"}
            and fingerprint(frozen["policy"]) == fingerprint(plan), "batch or policy drift")
    if folder is not None:
        _matching(folder / "policy.json", plan)
        _matching(folder / "frozen.json", frozen)
        require(fingerprint(_gather(folder, plan, pilot)) == fingerprint(frozen), "batch files drift")
        names = {"policy.json", "frozen.json"} | {
            r["slot"]["id"] for r in frozen["results"] if r.get("status") != "missing"}
        if closing:
            names.add("grading.json")
        require({p.name for p in folder.iterdir()} == names, "unregistered files in batch")
    prepared, sessions, indexes = [], set(), {}
    halted = False
    for slot, row in zip(pair_score.schedule(pilot), frozen["results"], strict=True):
        require(row["slot"] == slot, "changed run order")
        if row.get("status") == "missing":
            require(row.keys() == {"slot", "status"}, "malformed missing slot")
            halted = True
            prepared.append(None)
            continue
        require(not halted, "out-of-order continuation")
        if row.get("status") == "unknown":
            require(row.keys() == {"slot", "status", "partial"} and type(row["partial"]) is dict,
                    "malformed interruption")
            halted = True
            prepared.append(None)
            continue
        require(row.keys() == {"slot", "trace", "proposal"}, "unrecognized row")
        task = agent.view(slot["case"], repo)
        rejection = "turns" in row["trace"]
        if rejection:
            from . import pair_rejection
            require(slot["arm"] == "B", "unexpected rejection")
            rebuilt, patch = pair_rejection.reconstruct(task, row["trace"]), None
        else:
            rebuilt, patch = agent.reconstruct(task, slot["arm"], row["trace"])
        require(fingerprint(rebuilt) == fingerprint(row["proposal"]), "changed model observation")
        revision = task.index().index.revision
        require(indexes.setdefault(slot["case"], revision) == revision, "different retrieval projections")
        require(sessions.isdisjoint(rebuilt["sessions"]), "reused model session")
        sessions.update(rebuilt["sessions"])
        if folder is not None and rejection:
            path = folder / slot["id"]
            _matching(path / "proposal.json", rebuilt)
            _matching(path / "trace.json", row["trace"])
            observed = pair_rejection.from_disk(task, path, rebuilt["elapsed_ms"])
            require(fingerprint(observed) == fingerprint(row["trace"]), "altered rejection")
        elif folder is not None:
            _slot_files(folder / slot["id"], row["trace"], rebuilt, patch)
        prepared.append(patch)
    return prepared


def approval(row, approved):
    """This is a scripted local test approval. Never apply to an external working tree."""
    action = fingerprint(dict(batch=approved, slot=row["slot"], proposal=row["proposal"],
                              scope="temporary_git_index_and_isolated_tests"))
    request = ApprovalRequest(row["slot"]["id"], "offline-pairs", action)
    decision = decide(request, actor_id="scripted-evaluation", action_digest=action, approve=True)
    return dict(action_sha256=action, by=decision.decided_by, status=decision.status.value)


def _check_grade(record, row, protocol, admission, seen):
    key = row["slot"]["case"]
    if key == "P0":
        parent = policy.pilot_spec()["parent"]
        backend = DockerTestBackend(policy.pilot_spec()["image"]).digest
        collection = pair_judge.humanize_contract.COLLECTION
        totals = [20, 12]
    else:
        spec = next(s for s in protocol["cases"] if s["case"]["key"] == key)
        parent = spec["case"]["parent"]
        backend = spec["backend_digest"]
        runs = next(g["runs"] for g in admission["groups"] if g["id"] == key)
        collection = next(t["collection_sha256"] for t in runs if t["suite"] == "native")
        scores = next(g["scores"] for g in admission["summary"]["results"] if g["id"] == key)
        totals = [scores[s]["total"] for s in ("native", "independent")]
    prop = row["proposal"]
    require(record["key"] == key and record["parent"] == parent["commit"]
            and record["parent_tree"] == parent["tree"] and type(record["applied"]) is bool
            and all(record[k] == prop[k] for k in ("candidate_sha256", "patch_sha256")),
            "wrong candidate under test")
    if not record["applied"]:
        require(record["candidate_tree"] is None and not record["after"] and not record["clean"],
                "unapplied candidate")
        return "invalid"
    require(re.fullmatch("[0-9a-f]{40}", record["candidate_tree"])
            and record["candidate_tree"] != parent["tree"], "unexpected tree")
    for phase in ("after", "clean"):
        run = record[phase]
        if run == [] and phase == "clean":
            continue
        for test, suite, total in zip(run, ("native", "independent"), totals, strict=True):
            run_id = test["run_id"]
            require(UUID(run_id).version == 4 and run_id not in seen and test["suite"] == suite
                    and test["backend_digest"] == backend
                    and re.fullmatch("[0-9a-f]{64}", test["revision"])
                    and (suite != "native" or test["collection_sha256"] == collection)
                    and type(test["duration_ms"]) is int and test["duration_ms"] >= 0
                    and type(test["matched"]) is int and 0 <= test["matched"] <= total
                    and test["total"] == total and re.fullmatch("[0-9a-f]{64}", test["observed_sha256"]),
                    "invalid test observation")
            seen.add(run_id)
    for test in record["after"]:
        if test["matched"] != test["total"]:
            require(record["clean"] == [], "unexpected retest")
            return test["suite"] + "_failed"
    return ("passed" if [equivalent(t) for t in record["after"]] ==
            [equivalent(t) for t in record["clean"]] else "recheck_failed")


def score(frozen, approved, grades, pilot):
    protocol, admission = policy.inputs()
    rows, seen = [], set()
    blocked = False
    for row, result in zip(frozen["results"], grades, strict=True):
        prop = row.get("proposal")
        slot = row["slot"]
        if prop is None:
            require(result is None, "unconfirmed test dispatch")
            rows.append(dict(slot, status=row["status"], located=False, applied=False,
                             calls=None, tokens=None, elapsed_ms=None))
            continue
        status = prop["status"]
        applied = False
        if status == "proposed":
            if result == {"unconfirmed": "not_dispatched"}:
                status, blocked = "unknown", True
            else:
                require(not blocked and result["approval"] == approval(row, approved),
                        "approval drift or unauthorized continuation")
                receipt = result["receipt"]
                if receipt is None:
                    status, blocked = "unknown", True
                else:
                    status = _check_grade(receipt, row, protocol, admission, seen)
                    require(status == receipt["status"], "wrong test outcome")
                    applied = receipt["applied"]
        else:
            require(result is None, "test without an edit")
        rows.append(dict(slot, status=status, located=prop["located"], applied=applied,
                         calls=prop["calls"], tokens=prop["usage"]["total_tokens"],
                         elapsed_ms=prop["elapsed_ms"]))
    return dict(rows=rows, summary=pair_score.summarize(rows, pilot=pilot))


def _judge(repo, folder, approved, plan, pilot, output, frozen, closing):
    patches = validate(repo, frozen, approved, plan, pilot, folder, closing=closing)
    protocol, admission = policy.inputs()
    if closing:
        marker = parse_protocol_json(_regular(folder / "grading.json"))
        require(marker["batch"] == approved and not (output / "report.json").exists(),
                "different or already closed grading")
        _matching(output / "grading.json", marker)
    else:
        output.mkdir(mode=0o700)
        marker = dict(batch=approved, session=str(uuid4()))
        save(output / "grading.json", marker)
        save(folder / "grading.json", marker)
    grades = []
    for row, patch in zip(frozen["results"], patches, strict=True):
        if not patch:
            grades.append(None)
            continue
        slot = row["slot"]
        grant = approval(row, approved)
        started = output / (slot["id"] + ".started")
        completed = started.with_suffix(".json")
        if closing:
            if not started.exists():
                require(not completed.exists(), "result without approval")
                grades.append(dict(unconfirmed="not_dispatched"))
            else:
                _matching(started, grant)
                grades.append(parse_protocol_json(_regular(completed)) if completed.exists()
                              else dict(approval=grant, receipt=None))
            continue
        save(started, grant)
        receipt = pair_judge.grade(key=slot["case"], repo=repo, patch=patch,
                                    candidate_sha256=row["proposal"]["candidate_sha256"],
                                    protocol=protocol, admission=admission)
        result = dict(approval=grant, receipt=receipt)
        save(completed, result)
        grades.append(result)
    report = dict(batch_sha256=approved, grades=grades, **score(frozen, approved, grades, pilot))
    save(output / "report.json", report)
    return report


def judge(repo, folder, approved, plan, pilot, output, *, closing=False):
    frozen = policy.load_checked(folder / "frozen.json", approved)
    with _lock(folder):
        return _judge(repo, folder, approved, plan, pilot, output, frozen, closing)


def replay(repo, frozen, approved, plan, pilot, report):
    validate(repo, frozen, approved, plan, pilot)
    grades = report["grades"]
    expected = dict(batch_sha256=approved, grades=grades, **score(frozen, approved, grades, pilot))
    require(fingerprint(expected) == fingerprint(report), "changed pair report")
    return report["summary"]
