"""Post-generation scoring only. The editor and inference entry point do not import this file."""

import ast
from collections import Counter
from aetheros.workbench import atomic_edit as editor, local_repository
from . import atomic_study as study, blind_score as blind
from . import focus_study as focus_study
from .admission import require
from .admit_runner import fingerprint
from .fourteen_score import same
from .fourteen_trace import failures

EV = study.EV
read = blind.read
PLAN = "35d920109e8c14aa6bcee448bb664ae3c2b1f7d9f281ccd7c159f0fdc7a18262"
REFERENCE = "e54fad4eb6b89fd1f726251662fbbd2ab88531de155cac8984356fcc01ce951a"
BATCH = "14d0a46a9b96af51354e260f3ded23dd44b5eab75ae6efcbe4dee83657afde7e"
REPORT = "0014800ba67bde517ddbc5e319d0a689a3fcb5039218470ecae16b6053e70eda"
FOCUS_PLAN = "41e206b58cbf836254e3af92b088a618ec7bbe29766fa5237e0d2126909950d4"
FOCUS_BATCH = "42ccdaf5c9f7d0ef0f46b15d125f44542d6050c79fce00167ca3ca4608add3e6"
FOCUS_REPORT = "f36d8ca7a3c95c245b48871a4150a0a164e05711be2ae541a580619e345f7fc7"


def reference(roots):
    """Test a known upstream function, without changing its original docstring or decorators."""
    *_, answer = blind.open_seal()
    blind.check_history(answer, roots)
    cases = {}
    for key, t in answer["tasks"].items():
        root = roots[t["repo"].split("/")[1]]
        repo = local_repository.Repository.open(str(root) + "::" + t["parent"])
        (site,) = [
            c for c, *_ in repo.index if c["path"] == t["path"] and c["start"] == t["lines"][0]
        ]
        sites = {"A": site}
        old = editor.function(editor.sources(repo, sites)["A"])
        new = editor.function(blind.oracle.function(root, t, True)[0])
        if ast.get_docstring(new) is not None:
            new.body.pop(0)
        if ast.get_docstring(old) is not None:
            new.body.insert(0, old.body[0])
        try:
            output = editor.render(repo, sites, [dict(at="A", op="rewrite", new=ast.unparse(new))])
            require(ast.dump(editor.function(output[0]["A"])) == ast.dump(new), "different AST")
            require(editor.from_diff(repo, sites, output[2]) == output, "patch roundtrip failure")
        except editor.EditError as exc:
            cases[key] = dict(accepted=False, layer=exc.layer, error=exc.code)
        else:
            cases[key] = dict(accepted=True)
    return dict(
        policy=editor.VERSION, tasks=cases, accepted=sum(x["accepted"] for x in cases.values())
    )


def check_reference(ref):
    require(
        fingerprint(ref) == REFERENCE
        and list(ref["tasks"]) == study.plan()["tasks"]
        and ref["accepted"] == sum(x["accepted"] for x in ref["tasks"].values()),
        "reference drift",
    )


def sealed(batch, experiment):
    plan = read(experiment.EV / "plan.json")
    registration, expected = (PLAN, BATCH) if experiment is study else (FOCUS_PLAN, FOCUS_BATCH)
    require(
        fingerprint(plan) == registration == batch["registration"]
        and fingerprint(batch) == expected
        and fingerprint(batch["records"]) == batch["seal"],
        "generation drift",
    )
    experiment.verify(plan, batch["records"])
    prior = blind.open_seal()
    blind.verify(*prior, read(blind.EV / "report.json"))
    return prior


def target_site(task, loc):
    """An exact match on B is a separate diagnostic, never a primary success."""
    if loc["choice"] is None:
        return None
    sites = loc["probes"][loc["choice"]]["sites"]
    for key, cite in sites.items():
        if blind.located(task, dict(choice=0, probes=[dict(sites={"A": cite})])):
            return key
    return None


def summarize(batch, prior, observations, experiment):
    data, _, previous, answer = prior
    tasks = {}
    all_rows = []
    for key, item in batch["records"].items():
        loc = previous["records"][key]["audit"]["location"]
        ctrl = answer["controls"][key]
        target = target_site(answer["tasks"][key], loc)
        correct = target == "A"
        rows = item["attempts"]
        all_rows.extend(rows)
        for i, row in enumerate(rows):
            require(row["stage"] == ("correct" if i else "edit"), "stage drift")
            if row["executed"]:
                bad = failures(row["observed"], data["tickets"][key]["expected"])
                require(
                    row.get("failed", []) == bad
                    and row["status"] == ("failed" if bad else "public_pass"),
                    "public grading drift",
                )
        submitted = bool(item["program"])
        hidden = observations.get(key, [])
        if submitted and target:
            expected = [ctrl["after"][i] for i in ctrl["hidden"]] if correct else ctrl["after"]
            require(len(hidden) == len(expected), "incomplete private grading")
            status = "passed" if fingerprint(hidden) == fingerprint(expected) else "hidden_failed"
            if not correct:
                status = "peer_passed" if status == "passed" else "peer_failed"
        else:
            require(key not in observations, "unsubmitted observations")
            status = (
                "no_location"
                if not rows
                else "wrong_location"
                if not correct
                else rows[-1]["status"]
            )
        counts = previous["records"][key]["audit"]["arms"]["agent"]["decision"]["counts"]
        tasks[key] = dict(
            prior_attempts=counts["edits"],
            prior_executed=counts["model_executions"],
            attempts=len(rows),
            executed=sum(r["executed"] for r in rows),
            located=correct,
            target=target,
            public=submitted and correct,
            observed_pass=submitted,
            status=status,
            observations=hidden,
            first_execution=next((i for i, r in enumerate(rows, 1) if r["executed"]), None),
        )
    require(set(observations) <= set(tasks), "unknown case")
    cases = list(tasks.values())
    turns = [r["turn"] for r in all_rows]
    totals = dict(
        tasks=len(tasks),
        selected=sum(bool(x["attempts"]) for x in cases),
        located=sum(x["located"] for x in cases),
        prior=dict(
            attempts=sum(x["prior_attempts"] for x in cases),
            executed=sum(x["prior_executed"] for x in cases),
            tasks_executed=sum(bool(x["prior_executed"]) for x in cases),
        ),
        execution_coverage=dict(
            gained=[k for k, x in tasks.items() if x["executed"] and not x["prior_executed"]],
            lost=[k for k, x in tasks.items() if not x["executed"] and x["prior_executed"]],
        ),
        attempts=len(turns),
        executed=sum(x["executed"] for x in cases),
        tasks_executed=sum(bool(x["executed"]) for x in cases),
        rescued_execution=sum((x["first_execution"] or 0) > 1 for x in cases),
        first_executed=sum(x["first_execution"] == 1 for x in cases),
        public=sum(x["public"] for x in cases),
        observed_pass=sum(x["observed_pass"] for x in cases),
        peer_passed=sum(x["status"] == "peer_passed" for x in cases),
        passed=sum(x["status"] == "passed" for x in cases),
        errors=dict(sorted(Counter(r["error"] for r in all_rows if r["error"]).items())),
        layers=dict(sorted(Counter(r["layer"] for r in all_rows).items())),
        tokens={
            k: sum(t["usage"][k] for t in turns)
            for k in ("prompt_tokens", "completion_tokens", "total_tokens")
        },
        model_ms=sum(t["elapsed_ms"] for t in turns),
        paid_calls=0,
    )
    return dict(
        batch=fingerprint(batch),
        scope=experiment.plan()["scope"],
        tasks=tasks,
        totals=totals,
    )


def verify(batch, report, experiment=study):
    prior = sealed(batch, experiment)
    check_reference(read(EV / "reference.json"))
    hidden = {k: v["observations"] for k, v in report["tasks"].items() if v["observations"]}
    same(report, summarize(batch, prior, hidden, experiment))
    require(
        fingerprint(report) == (REPORT if experiment is study else FOCUS_REPORT), "report drift"
    )
    return report["totals"]


async def reconstruct(key, item, loc, roots, record, execute, experiment):
    client = study.long_agent.transport(study.eighteen.MODEL)
    turns = iter(r["turn"] for r in record["attempts"])
    probes = iter(r["observed"] for r in record["attempts"] if "observed" in r)

    async def ask(prompt):
        turn = next(turns)
        answer, error = client.verify(prompt, turn, study.eighteen.MODEL.arm)
        return answer, error, turn

    def trace(text, driver, rows):
        recorded = next(probes)
        if execute:
            same(study.execution_context.spectrum(text, driver, rows), recorded)
        return recorded

    actual, program = await experiment.decide(key, item, loc, roots, ask, trace)
    require(not list(turns) and not list(probes), "unused receipts")
    same(actual, record)
    return program


async def grade(batch, roots, recorded=None, *, execute=False, experiment=study):
    prior = sealed(batch, experiment)
    data, _, previous, answer = prior
    require(
        set(roots) == {t["repo"] for t in data["tickets"].values()},
        "six distinct repositories required",
    )
    blind.check_history(answer, roots)
    programs = {}
    for key, item in data["tickets"].items():
        loc = previous["records"][key]["audit"]["location"]
        program = await reconstruct(
            key, item, loc, roots, batch["records"][key], execute, experiment
        )
        task = answer["tasks"][key]
        target = target_site(task, loc)
        if not program or not target:
            continue
        if target == "B":
            # Test the exact edited callee alone, with its own original entry point.
            (fn,) = [
                n
                for n in ast.parse(program).body
                if isinstance(n, ast.FunctionDef) and n.name == task["symbol"]
            ]
            program = ast.get_source_segment(program, fn)
        programs[key] = (program, target)
    observations = {}
    for key, (program, target) in programs.items():
        ctrl = answer["controls"][key]
        rows = [ctrl["rows"][i] for i in ctrl["hidden"]] if target == "A" else ctrl["rows"]
        driver = ctrl["driver"].replace("ENTRY", answer["tasks"][key]["symbol"])
        if recorded is None or execute:
            observations[key] = blind.oracle.observe(program, driver, rows)
        else:
            observations[key] = recorded["tasks"][key]["observations"]
    report = summarize(batch, prior, observations, experiment)
    if recorded is not None:
        same(recorded, report)
        verify(batch, report, experiment)
    return report
