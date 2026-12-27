"""Public manifests, paired generation and batch sealing. Grading is a separate command."""

from dataclasses import asdict
import re
from pathlib import Path
from collections import Counter

from aetheros.workbench import autopilot, recovery_agent, vector_index
from . import eighteen, repair_study as study, twenty, twentyone
from .admission import require
from .admit_runner import fingerprint
from .snapshot import digest
from .study_ledger import Ledger

EV = eighteen.EV.parent / "r4-22"
ROLES = {"development": "E", "blind": "F"}
EXTRA = (
    "history/study_ledger",
    "history/study_protocol",
    "history/repair_study",
    "history/fifteen_score",
    "history/ten_model",
    "history/eleven_model",
    "history/admission",
    "history/admit_runner",
    "workbench/compact_agent",
    "workbench/compact_edit",
    "workbench/guided_agent",
    "workbench/repair_feedback",
    "workbench/recovery_ops",
    "workbench/recovery_agent",
    "workbench/recovery_prompt",
    "workbench/local_execution",
    "workbench/expression_scope",
    "workbench/expression_edit",
    "workbench/expression_prompt",
    "workbench/expression_agent",
    "workbench/decision_events",
    "workbench/statement_edit",
    "workbench/grounded_revision",
    "workbench/revision_agent",
    "workbench/long_agent",
    "workbench/public_trace",
)


def development():
    plan = twenty.load(eighteen.EV / "plan.json")
    eighteen.validate(plan)
    tickets = {}
    for task in eighteen.tasks():
        key = task["id"]
        case = eighteen.CASES[key]
        ctrl = plan["controls"][key]
        rows = ctrl["public"]
        tickets[key] = dict(
            repo=task["repo"],
            parent=task["parent"],
            issue=case.issue,
            inputs=[case.rows[i] for i in rows],
            expected=[ctrl["after"][i] for i in rows],
            actual=[ctrl["before"][i] for i in rows],
            adapter=case.driver,
        )
    return dict(scope="development", tickets=tickets, commitment=fingerprint(plan))


def check_tickets(data):
    require(
        set(data) == {"tickets", "scope", "commitment"}
        and data["scope"] in ROLES
        and re.fullmatch("[a-f0-9]{64}", data["commitment"]),
        "invalid protocol",
    )
    scope = data["scope"]
    if scope == "development":
        require(fingerprint(data) == fingerprint(development()), "changed disclosed cohort")
    tickets = data["tickets"]
    require(
        1 <= len(tickets) <= 24
        and list(tickets) == [f"{ROLES[scope]}{i + 1:02d}" for i in range(len(tickets))],
        "cohort order",
    )
    seen = set()
    for item in tickets.values():
        require(
            set(item) == {"repo", "parent", "issue", "inputs", "expected", "actual", "adapter"}
            and re.fullmatch("[a-zA-Z0-9_][a-zA-Z0-9_.-]{0,90}", item["repo"])
            and re.fullmatch("[0-9a-f]{40}", item["parent"]),
            "invalid public ticket",
        )
        x, a, b = item["inputs"], item["actual"], item["expected"]
        require(
            0 < len(x) == len(a) == len(b) <= 8
            and len({fingerprint(i) for i in x}) == len(x)
            and all(
                type(t) is list and len(t) == 2 and t[0] in ("value", "error") for t in [*a, *b]
            ),
            "bad public observations",
        )
        require(
            type(item["issue"]) is str
            and 0 < len(item["issue"]) <= 2000
            and type(item["adapter"]) is str
            and "ENTRY" in item["adapter"],
            "bad public reproducer",
        )
        if scope == "blind":
            require(
                sum(fingerprint(i) != fingerprint(j) for i, j in zip(a, b, strict=True)) >= 3,
                "need three public counterexamples",
            )
        key = fingerprint([item["repo"], item["parent"], item["issue"]])
        require(key not in seen, "duplicate task")
        seen.add(key)
    require(
        scope != "blind" or max(Counter(row["repo"] for row in tickets.values()).values()) <= 8,
        "repository cap",
    )


def sources():
    names = set(twentyone.SOURCES)
    names.update(
        "aetheros/" + name + ".py"
        for name in (*eighteen.strategy()["files"], *twenty.SOURCES, *EXTRA)
    )
    names.add("docs/evidence/r4-22/development.md")
    names.update(("scripts/aetheros_study.py", "docs/evidence/r4-22/protocol.md"))
    return {name: digest((eighteen.ROOT / name).read_bytes()) for name in sorted(names)}


def register(data):
    check_tickets(data)
    dev = data["scope"] == "development"
    models = list(study.DEV) if dev else ["agent"]
    limits = recovery_agent.descriptor()
    runtime = study.runtime.transport(eighteen.MODEL)
    return dict(
        scope=data["scope"],
        public=fingerprint(data),
        commitment=data["commitment"],
        tasks=list(data["tickets"]),
        target=12 if dev else 24,
        shard_size=12,
        requests=limits["diagnostics"] + limits["edits"],
        limits=limits,
        arms=[*study.CONTROLS, *models],
        models=models,
        primary="agent",
        fallback="shared grammar",
        profile=asdict(eighteen.MODEL),
        local_version=study.VERSION,
        session="one per ticket, stateless calls",
        options=runtime.OPTIONS,
        vectors=vector_index.profile(),
        sources=sources(),
        stop="first public pass per arm; stop batch on missing receipt, drift or unauthorized execution",
    )


def validate(data, plan):
    require(fingerprint(register(data)) == fingerprint(plan), "experiment registration drift")


def inputs(roots, item):
    repo = eighteen.Repository.open(str(roots[item["repo"]]) + "::" + item["parent"])
    require(repo.revision == item["parent"], "unmatched revision")
    return repo, autopilot.Ticket(**{k: v for k, v in item.items() if k not in ("repo", "parent")})


async def run(data, plan, roots, folder, cache, keys):
    validate(data, plan)
    ledger = Ledger(folder, plan)
    state = ledger.status()
    require(
        not state["unknown"] and not state["interrupted"],
        "stop batch, outstanding request or interrupted slot",
    )
    require(
        keys and len(set(keys)) == len(keys) and set(keys) <= set(plan["tasks"]),
        "unknown task selection",
    )
    index = vector_index.VectorIndex(path=cache)
    for key in keys:
        if key in state["sealed"]:
            print(key, "sealed, skipping", flush=True)
            continue
        require(key == state["waiting"].pop(0), "execution order")
        print(key, "starting", flush=True)
        repo, ticket = inputs(roots, data["tickets"][key])
        claim = ledger.claim(key)
        result = await study.live(repo, ticket, plan["models"], index, claim)
        print(key, "sealed", result["timing"]["total_ms"], flush=True)


def validate_seal(data, plan, batch):
    validate(data, plan)
    require(
        batch["plan"] == fingerprint(plan)
        and list(batch["records"]) == plan["tasks"]
        and batch["receipts"] == {k: fingerprint(v) for k, v in batch["records"].items()},
        "batch mismatch",
    )
    seen = set()
    for record in batch["records"].values():
        study.validate(record, plan["models"], seen)
    return fingerprint(batch)


def seal(data, plan, folder):
    ledger = Ledger(Path(folder), plan)
    records = ledger.complete()
    batch = dict(
        plan=fingerprint(plan),
        records=records,
        receipts={k: fingerprint(v) for k, v in records.items()},
    )
    validate_seal(data, plan, batch)
    return batch


async def replay(data, plan, batch, roots, execute=False, cache=None):
    validate_seal(data, plan, batch)
    vectors = vector_index.VectorIndex(path=cache) if cache is not None else None
    seen = set()
    for k, record in batch["records"].items():
        repo, ticket = inputs(roots, data["tickets"][k])
        programs = await study.replay(
            repo, ticket, record, plan["models"], seen, execute, index=vectors
        )
        yield k, programs
