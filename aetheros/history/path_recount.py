"""Check transfer receipts against their own strategy, never the primary cohort."""
import re
import runpy

from . import path_study as study
from .admission import require
from .admit_runner import fingerprint
from .snapshot import digest

INDEX = "02f25345722f0dc83548495863b3873a4d3d5b9410a1f80b77707d99249a9acf"


def checked():
    root = study.PUBLIC
    require(digest((root/"SHA256SUMS").read_bytes()) == INDEX, "unexpected transfer evidence index")
    replay = runpy.run_path(str(root.parent/"recount.py"))
    catalog, plan, frozen, report = replay["checked"](root, transfer=True)
    policy = study.policy()
    require(fingerprint({k: plan[k] for k in policy}) == fingerprint(policy), "different transfer policy")
    require(fingerprint(study.score(catalog, frozen, report["batch_sha256"], report["grades"]))
            == fingerprint(report), "transfer recount differs")
    control = study.s.pair_protocol.load_checked(root/"u10-reproduction.json", REPRO)
    probes = [e for e in frozen["rows"][-1]["events"] if e["stage"] == "probe"]
    require(compare("U10", 7, probes[6], control) == "temporary_names_only", "unexplained replay difference")
    return catalog, plan, frozen, report


# Replay-only comparison of a single *failed* public probe. Original receipts,
# candidate selection, score and all graded observations stay byte-exact.
REPRO = "9f57effd5c944bd51fec25939a8671149496138a4f9ca284b2697dfc86f1dd7a"
FAILED_TREE = "7d48e0d4f00d31556a8fe3db144635ee0bfcac46"
TEMP_ERROR = re.compile(
    r"""\{"double_close":true,"result":"\[Errno 2\] No such file or directory: """
    r"""'/c/h/e/c/k/p/o/i/n/t/_/(?:[a-z0-9_]/){8}t/m/p' -> '/tmp/tmp[a-z0-9_]{8}/checkpoint\.json'"\}"""
)


def compare(key, number, event, actual):
    old = event["public"]
    study.s.agent.validate_public(actual, {old["run_id"]}, old)
    for run in (old, actual):
        require(run["observed_sha256"] == fingerprint([x["actual"] for x in run["examples"]]),
                "unbound public output")
    if study.s.equivalent(old) == study.s.equivalent(actual):
        return "exact"
    require((key, number, event["tree"]) == ("U10", 7, FAILED_TREE), "unexpected public drift")

    def stable(run):
        rows = run["examples"]
        require(run["matched"] == 0 and len(rows) == 3 and TEMP_ERROR.fullmatch(rows[2]["actual"]),
                "unexpected exception")
        return {k: v for k, v in study.s.equivalent(run).items() if k not in {"observed_sha256", "examples"}}, (
            rows[:2], {k: v for k, v in rows[2].items() if k != "actual"})

    require(stable(old) == stable(actual), "non-temporary observation changed")
    return "temporary_names_only"


def execute(repo, catalog, frozen, report):
    """Run only after full source-dependent replay. Never call the model."""
    seen = set()
    study.validate_controls(catalog["controls"], seen)
    exact, variable = 0, 0
    for case, row, grade in zip(study.cohort(), frozen["rows"], report["grades"], strict=True):
        task = case.inputs(repo)
        parent = catalog["controls"][case.key]["public"]["parent"]
        current = study.path_trace.capture(case, task, parent)
        require(current["run_id"] != row["trace"]["run_id"] and all(
            fingerprint(current[k]) == fingerprint(row["trace"][k]) for k in current
            if k not in {"duration_ms", "run_id"}), "trace drift")

        def audit(request, event, diff, target=case):
            nonlocal exact, variable
            number = request["slot"]["attempt"]
            tree, module = target.apply(repo, diff, request["proposal"]["candidate_sha256"])
            require(event["tree"] == tree, "unexpected probe tree")
            mode = compare(target.key, number, event, target.probe(module))
            exact += int(mode == "exact")
            variable += int(mode == "temporary_names_only")

        patch = study.agent.replay(task, parent, frozen["plan_sha256"], row, seen, audit)
        if patch is not None:
            grant = study.s.pair_batch.approval(study.final(row), report["batch_sha256"])
            study.assess(case, repo, row, patch, grant, grade)
        print(case.key, "trace, probes and applicable grades reproduced", flush=True)
    require(exact + variable == report["summary"]["public_runs"] and variable <= 1, "missed public probe")
    return dict(exact_public=exact, temporary_names_only=variable)
