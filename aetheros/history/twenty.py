"""Frozen development experiment. Only public inputs enter the candidate generator."""

from dataclasses import asdict, dataclass
from aetheros.integrations.hermes.workspace_client import parse_protocol_json
from aetheros.workbench import expression_agent as model, long_agent as runtime
from . import eighteen as base, nineteen, nineteen_audit as prior
from .admission import require, save_new
from .admit_runner import fingerprint
from .seventeen_score import located
from .snapshot import digest

EV = base.EV.parent / "r4-20"
DEV = base.EV.parent / "r4-19"
SOURCES = (
    "history/twenty",
    "history/twenty_score",
    "history/seventeen_score",
    "history/eighteen_score",
    "history/fifteen_score",
    "history/fourteen_score",
    "history/nineteen",
    "history/nineteen_audit",
    "history/path_patch",
    "history/patch_v2",
    "history/ten_model",
    "workbench/grounded_revision",
    "workbench/decision_events",
    "workbench/expression_edit",
    "workbench/expression_scope",
    "workbench/expression_prompt",
    "workbench/expression_agent",
)


@dataclass(frozen=True)
class Baseline:
    plan: dict
    frozen: dict
    report: dict
    development: dict
    recount: dict


def load(path):
    return parse_protocol_json(path.read_bytes())


def legacy():
    data = Baseline(
        *(load(base.EV / (n + ".json")) for n in ("plan", "frozen", "report")),
        load(DEV / "development.json"),
        load(DEV / "recount.json"),
    )
    prior.check(data.development, data.recount, data.plan, data.frozen, data.report)
    return data


def register(old):
    cases = old.development["cases"]
    return dict(
        scope="fixed_development_only",
        baseline=prior.BATCH,
        baseline_grades=prior.REPORT,
        development=fingerprint(old.development),
        recount=fingerprint(old.recount),
        protocol=digest((EV / "protocol.md").read_bytes()),
        primary=[row["id"] for row in cases],
        diagnostic=[
            r["task"] for r in old.recount["rows"] if r["arm"] == "agent" and not r["located"]
        ],
        public=sum(r["public_count"] for r in cases),
        held_out=sum(r["hidden_count"] for r in cases),
        shared_strategy=fingerprint(old.plan["strategy"]),
        profile=asdict(base.MODEL),
        version=old.frozen["session"]["version"],
        limits=model.descriptor(),
        sources={s: digest((base.ROOT / "aetheros" / (s + ".py")).read_bytes()) for s in SOURCES},
    )


def validate(plan, old):
    require(fingerprint(plan) == fingerprint(register(old)), "registration drift")


def conditions(record):
    """Normalize nonces, elapsed encoder time and extra bookkeeping only."""
    a = record["audit"]
    first = a["arms"]["agent"]["turns"][:1]
    result = dict(diagnosis=[t["request_sha256"] for t in first])
    for name in ("location", "pure_location"):
        loc = a[name]
        search = loc["search"].copy()
        if "encoder" in search:
            search["encoder"] = {k: v for k, v in search["encoder"].items() if k != "encode_ms"}
        result[name] = dict(loc, search=search)
    for arm in ("pure", "rules"):
        result[arm] = {
            k: v
            for k, v in a["arms"][arm].items()
            if k not in {"proofs", "events", "alias_grounded", "decision"}
        }
    return result


def targets(scope, plan):
    require(scope in ("primary", "diagnostic"), "unknown experiment")
    return [t for t in base.tasks() if t["id"] in plan[scope]]


def locator(t):
    """Diagnostic only. Pin the exact parent function, no reference code or held-out rows."""

    def given(repo, ticket, encode, trace):
        positions = [
            i
            for i, (cite, *_) in enumerate(repo.index)
            if located(t, dict(choice=0, probes=[dict(sites={"A": cite})]))
        ]
        require(len(positions) == 1, "missing diagnostic target")
        hit = runtime.ctx.options(repo, runtime.call_search.graph(repo), positions[0])
        obs = trace(
            runtime.ctx.bundle(repo, hit, {}), ticket.driver(hit["sites"]["A"]), ticket.inputs
        )
        require(
            obs and fingerprint([v["value"] for v in obs]) == fingerprint(ticket.actual),
            "diagnostic parent mismatch",
        )
        hit["observations"] = obs
        return dict(
            choice=0,
            ambiguous=False,
            probes=[hit],
            search=dict(given=True, order=positions, top=[0]),
        )

    return given


async def pair(t, scope, repo, ticket, ask, read, trace, encode):
    require(scope in ("primary", "diagnostic"), "unknown experiment")
    return await nineteen.pair(
        repo,
        ticket,
        ask,
        read,
        trace,
        encode,
        solver=model,
        locator=locator(t) if scope == "diagnostic" else None,
    )


def seal(plan, batch, scope):
    require(
        scope in ("primary", "diagnostic")
        and batch.get("scope") == scope
        and batch["plan"] == fingerprint(plan)
        and batch["profile"] == plan["profile"]
        and list(batch["records"]) == plan[scope],
        "broken batch seal",
    )
    session = batch["session"]
    require(
        session["version"] == plan["version"]
        and session["arm"] == base.MODEL.arm
        and session["removed"] is True
        and session["exited"] is True,
        "unconfirmed model session",
    )
    seen = set()
    for rec in batch["records"].values():
        a = rec["audit"]["arms"]["agent"]
        require(
            a["decision"]["policy"] == model.VERSION
            and len(a["turns"]) <= 1 + runtime.ROUNDS
            and a.get("runs", 0) <= runtime.MAX_RUNS,
            "wrong policy or budget",
        )
        for turn in a["turns"]:
            require(
                turn["sha256"] not in seen
                and turn["version"] == session["version"]
                and turn["model"] == base.MODEL.pin
                and turn["usage"]["completion_tokens"] <= runtime.LIMIT,
                "invalid or duplicate turn",
            )
            seen.add(turn["sha256"])


async def run(roots, old, plan, scope, output):
    validate(plan, old)
    tasks = targets(scope, plan)
    ledger = output / "ledger"
    output.mkdir()
    ledger.mkdir()
    save_new(output / "plan.json", plan)
    records = {}
    profile = base.MODEL
    client = runtime.transport(profile)
    async with client.session(profile.arm) as (complete, session):
        require(session["version"] == plan["version"], "model version drift")
        requester = runtime.autopilot.requester(client, profile.arm, complete)
        for t in tasks:
            key = t["id"]
            print(scope, key, "starting", flush=True)
            stream = []

            def trace(text, driver, rows):
                result = runtime.ctx.spectrum(text, driver, rows)
                stream.append(dict(request=fingerprint([text, driver, rows]), result=result))
                return result

            async def ask(prompt):
                answer, error, receipt = await requester(prompt)
                print(
                    key,
                    prompt["stage"],
                    receipt["usage"]["completion_tokens"],
                    "tokens",
                    receipt["elapsed_ms"],
                    "ms",
                    flush=True,
                )
                return answer, error, receipt

            repo, ticket = base.public(t, roots, old.plan)
            audit, _ = await pair(
                t,
                scope,
                repo,
                ticket,
                ask,
                runtime.autopilot.engine.read,
                trace,
                runtime.call_search.bge._run,
            )
            rec = records[key] = dict(audit=audit, stream=stream)
            save_new(ledger / (key + ".json"), rec)
            if scope == "primary":
                require(
                    fingerprint(conditions(rec))
                    == fingerprint(conditions(old.frozen["records"][key])),
                    "changed controls or diagnostic input",
                )
            print(key, audit["arms"]["agent"]["status"], flush=True)
    batch = dict(
        scope=scope,
        plan=fingerprint(plan),
        profile=asdict(profile),
        session=session,
        records=records,
    )
    seal(plan, batch, scope)
    save_new(output / "frozen.json", batch)
    return fingerprint(batch)
