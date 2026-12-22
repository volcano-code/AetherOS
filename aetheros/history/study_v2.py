"""R4-07 preregistration, one-way candidate collection and scripted isolated approval."""
from collections import Counter
import re
from uuid import UUID

from aetheros.testing.backend import DockerTestBackend
from . import holdout, pair_batch, pair_protocol, repair_v2 as agent
from .admission import require
from .admit_catalog import PYTEST_IMAGE
from .admit_runner import fingerprint
from .pilot_batch import save
from .pilot_review import equivalent
from .snapshot import digest

ROOT = pair_protocol.ROOT
PUBLIC = ROOT / "docs/evidence/r4-07"
SCHEDULE = [dict(id=case+"-"+a, case=case, arm=a)
            for case, order in (("N1", "AB"), ("N2", "BA"), ("N3", "AB")) for a in order]
SOURCES = sorted(set(pair_protocol.SOURCES + [
    *("aetheros/history/" + name + ".py" for name in
      ("study_v2", "repair_v2", "patch_v2", "receipt_v2", "evidence_read", "function_search",
       "holdout", "holdout_checks", "blind_checks")),
    "aetheros/retrieval/v2/rank.py", "scripts/aetheros_repair_study.py",
]))
GRADED = {"passed", "regression_failed", "native_failed", "independent_failed", "recheck_failed"}


def policy(repo):
    return dict(version="R4-07.1", repository="Comfy-Org/ComfyUI", schedule=SCHEDULE,
                source_sha256={p: digest((ROOT / p).read_bytes()) for p in SOURCES},
                cases=[case.spec(repo) for case in holdout.cohort()],
                model=agent.receipt_v2.policy(), mcp_image=agent.evidence_read.locator.MCP_IMAGE,
                test_image=PYTEST_IMAGE, backend_digest=DockerTestBackend(PYTEST_IMAGE).digest,
                strategies=dict(A="BM25 top3 pick and edit once",
                                B="BM25 + sparse trigram and symbol RRF, structural rerank, "
                                  "pick, MCP read, inspect, optional second read, edit, optional correction"),
                limits=dict(top=agent.TOP, max_reads=agent.READS, trials=1, turns=agent.LIMIT,
                            file_edits=1, max_output_per_turn=agent.receipt_v2.MAX_OUTPUT,
                            network="none", paid_calls=0, model_retries=0, grading_retries=0),
                metrics=dict(denominator_per_arm=len(SCHEDULE)//2, unknown="retain denominator",
                             pass_rule="apply, both suites pass, identical clean reapplication and tests",
                             valid_pair="both tested", costs="confirmed usage only, null when incomplete",
                             analysis="descriptive only; N1/N2 known defect classes, N3 independently chosen"))


def _runs(rows, fixed, seen):
    require(len(rows) == len(fixed) == 2 and fixed[0]["suite"] in ("regression", "native")
            and fixed[1]["suite"] == "independent", "missing test suite")
    for row, ref in zip(rows, fixed, strict=True):
        ident = row["run_id"]
        require(UUID(ident).version == 4 and ident not in seen
                and row["backend_digest"] == DockerTestBackend(PYTEST_IMAGE).digest
                and all(row[k] == ref[k] for k in ("collection_sha256", "suite", "total"))
                and all(re.fullmatch("[0-9a-f]{64}", row[k]) for k in
                        ("revision", "observed_sha256", "collection_sha256"))
                and all(type(row[k]) is int for k in ("matched", "total", "duration_ms"))
                and row["duration_ms"] >= 0 and 0 <= row["matched"] <= row["total"]
                and row["total"] > 0, "invalid test receipt")
        seen.add(ident)


def validate_controls(controls, seen):
    require(set(controls) == {slot["case"] for slot in SCHEDULE}, "wrong control set")
    for record in controls.values():
        fixed = record["fixed"]
        for side in ("parent", "fixed"):
            _runs(record[side], fixed, seen)
            require(all((r["matched"] == r["total"]) == (side == "fixed") for r in record[side]),
                    "not a regression")


def approved_plan(repo, path, approved):
    plan = pair_protocol.load_checked(path, approved)
    require(fingerprint(plan["protocol"]) == fingerprint(policy(repo)), "experiment changed")
    validate_controls(plan["controls"], set())
    return plan


def _read(path):
    return pair_batch.parse_protocol_json(pair_batch._regular(path))


def _prefix(folder, plan):
    pair_batch._matching(folder / "policy.json", plan)
    rows = []
    for slot in SCHEDULE:
        path = folder / slot["id"]
        if not path.exists():
            break
        require(not path.is_symlink() and (path / "proposal.json").is_file(), "incomplete slot, no retry")
        result = _read(path / "proposal.json")
        for number, event in enumerate(result["events"], 1):
            name = f"{number:02}-" + event["stage"]
            require(event["stage"] in ("pick", "inspect", "read", "edit", "correct"), "unknown event")
            pair_batch._matching(path / (name+".json"), event)
            pair_batch._matching(path / (name+".started"),
                                 dict(stage=event["stage"], input_sha256=event["input_sha256"]))
        require(len(list(path.glob("*.started"))) == len(result["events"]), "unrecorded dispatch")
        rows.append(dict(slot=slot, **result))
    return rows


async def generate(repo, folder, plan, approved):
    if not folder.exists():
        folder.mkdir(mode=0o700)
        save(folder / "policy.json", plan)
    cases = {c.key: c for c in holdout.cohort()}
    with pair_batch._lock(folder):
        rows = _prefix(folder, plan)
        require({p.name for p in folder.iterdir()} == {"policy.json", *(r["slot"]["id"] for r in rows)},
                "unexpected or sealed batch")
        for slot in SCHEDULE[len(rows):]:
            path = folder / slot["id"]
            result = await agent.run(cases[slot["case"]].inputs(repo), slot["arm"], path)
            rows.append(dict(slot=slot, **result))
            print(slot["id"], result["proposal"]["status"], flush=True)
        frozen = dict(plan_sha256=approved, rows=rows)
        require(fingerprint(_prefix(folder, plan)) == fingerprint(rows), "disk evidence changed")
        reconstruct(repo, frozen, approved)
        save(folder / "frozen.json", frozen)
    return digest((folder / "frozen.json").read_bytes())


def reconstruct(repo, frozen, approved):
    require(frozen["plan_sha256"] == approved, "unbound run")
    seen, jobs = set(), []
    cases = {c.key: c for c in holdout.cohort()}
    for slot, row in zip(SCHEDULE, frozen["rows"], strict=True):
        case = cases[slot["case"]]
        require(row["slot"] == slot and row["arm"] == slot["arm"]
                and type(row["elapsed_ms"]) is int and row["elapsed_ms"] >= 0, "slot mismatch")
        decision, patch = agent.replay(case.inputs(repo), row["arm"], row["events"], seen)
        require(fingerprint(decision) == fingerprint(row["proposal"]), "proposal mismatch")
        jobs.append((case, row, patch))
    return jobs


def judge(repo, plan, approved, folder, batch, output):
    frozen = pair_protocol.load_checked(folder / "frozen.json", batch)
    jobs = reconstruct(repo, frozen, approved)
    require(fingerprint(_prefix(folder, plan)) == fingerprint(frozen["rows"]), "ledger mismatch")
    output.mkdir(mode=0o700)
    save(folder / "grading.json", dict(batch=batch))
    grades = []
    for case, row, patch in jobs:
        if patch is None:
            grades.append(None)
            continue
        grant = pair_batch.approval(row, batch)
        path = output / row["slot"]["id"]
        save(path.with_suffix(".started"), grant)
        grade = dict(grant=grant, tree=None, after=[], clean=[])
        expected = row["proposal"]["candidate_sha256"]
        first = case.apply(repo, patch, expected)
        if first:
            tree, module = first
            _, native = case.judge_files(repo)
            grade.update(tree=tree, after=case.assess(module, native))
            if all(r["matched"] == r["total"] for r in grade["after"]):
                second = case.apply(repo, patch, expected)
                require(second == first, "non-reproducible candidate")
                grade["clean"] = case.assess(second[1], native)
        save(path.with_suffix(".json"), grade)
        grades.append(grade)
    report = score(plan, frozen, batch, grades)
    save(output / "report.json", report)
    return digest((output / "report.json").read_bytes())


def _grade(row, grade, batch, fixed, seen):
    status = row["proposal"]["status"]
    if status != "proposed":
        require(grade is None, "no authorized patch")
        return status
    require(grade["grant"] == pair_batch.approval(row, batch), "approval changed")
    if grade["tree"] is None:
        require(grade["after"] == grade["clean"] == [], "test without application")
        return "apply_failed"
    require(re.fullmatch("[a-f0-9]{40}", grade["tree"]), "invalid candidate tree")
    _runs(grade["after"], fixed, seen)
    for r in grade["after"]:
        if r["matched"] < r["total"]:
            require(not grade["clean"], "retest after failure")
            return r["suite"] + "_failed"
    _runs(grade["clean"], fixed, seen)
    return ("passed" if list(map(equivalent, grade["after"])) == list(map(equivalent, grade["clean"]))
            else "recheck_failed")


def score(plan, frozen, batch, grades):
    seen, rows = set(), []
    validate_controls(plan["controls"], seen)
    for slot, row, grade in zip(SCHEDULE, frozen["rows"], grades, strict=True):
        require(row["slot"] == slot, "wrong slot")
        state = _grade(row, grade, batch, plan["controls"][slot["case"]]["fixed"], seen)
        observed = [e["turn"]["metrics"] if "turn" in e else e["error"]
                    for e in row["events"] if e["stage"] != "read"]
        known = [m["usage"] for m in observed if m["usage"] is not None]
        ms = [m["provider_ms"] for m in observed if m["provider_ms"] is not None]
        require(all(type(t) is int and t >= 0 for t in ms)
                and sum(ms) <= row["elapsed_ms"], "impossible latency")
        usage = {k: sum(u[k] for u in known) if known else None
                 for k in ("prompt_tokens", "completion_tokens", "total_tokens")}
        steps = row["events"]
        rows.append(dict(slot, status=state, attempts=len(observed), confirmed=len(known),
                         usage=usage, provider_ms=sum(ms) if ms else None, elapsed_ms=row["elapsed_ms"],
                         reads=len(row["proposal"]["reads"]), corrections=sum(e["stage"] == "correct"
                         for e in steps), mcp_calls=sum(len(e.get("proof", [])) for e in steps),
                         test_ms=sum(t["duration_ms"] for s in ("after", "clean")
                                     for t in (grade or {}).get(s, []))))
    groups = {}
    for arm in "AB":
        group = [r for r in rows if r["arm"] == arm]
        groups[arm] = dict(denominator=len(group), passed=sum(r["status"] == "passed" for r in group),
                           statuses=dict(Counter(r["status"] for r in group)),
                           known_tokens=sum(r["usage"]["total_tokens"] or 0 for r in group),
                           complete=all(r["confirmed"] == r["attempts"] for r in group),
                           **{k: sum(r[k] for r in group) for k in ("confirmed", "attempts", "elapsed_ms",
                              "test_ms", "mcp_calls", "corrections")})
    grid, valid = Counter(), 0
    for i in range(0, len(rows), 2):
        pair = rows[i:i+2]
        passed = sorted(r["arm"] for r in pair if r["status"] == "passed")
        grid["".join(passed) or "neither"] += 1
        valid += all(r["status"] in GRADED for r in pair)
    summary = dict(arms=groups, grid={k: grid[k] for k in ("AB", "A", "B", "neither")},
                   valid_pairs=valid, paid_calls=0)
    return dict(batch_sha256=batch, grades=grades, rows=rows, summary=summary)
