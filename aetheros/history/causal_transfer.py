"""Disjoint panel C. Extend two frozen attempts only after their public stopping point.

A submission may never be replaced. The public search, base attempts, model
turns and their execution receipts are stored once. Every new probe and
additional edit is charged to the corresponding extension.
"""

from types import SimpleNamespace

from aetheros.workbench import (
    causal_investigate as agent,
    execution_context,
    grounded_revision,
    reliable_agent,
)
from . import causal_search_study as base
from .admission import require
from .admit_runner import fingerprint, hashes
from .fourteen_score import same
from .snapshot import digest

EV = base.EV.parent / "transfer"
prior = base.prior
read = base.read
score = base.score
MODEL = base.MODEL
EXTEND = {"rules_plus": "rules", "adaptive_plus": "adaptive"}
MODES = (*base.MODES, *EXTEND)
FILES = (
    "aetheros/workbench/causal_translation.py",
    "aetheros/workbench/causal_interventions.py",
    "aetheros/workbench/causal_operands.py",
    "aetheros/workbench/causal_investigate.py",
    "aetheros/history/causal_transfer.py",
    "scripts/aetheros_causal_transfer.py",
    "docs/evidence/r5-03/transfer/protocol.md",
)


def policy():
    inherited = base.policy()
    same(inherited, read(base.EV / "policy.json"))
    root = prior.base.eighteen.ROOT
    return dict(
        inherited=fingerprint(inherited),
        version=agent.VERSION,
        sources={p: digest((root / p).read_bytes()) for p in FILES},
        exclude=fingerprint(read(base.EV / "public.json")),
        size=base.old.LIMIT,
        extra_edits=1,
        diagnostic_probes=agent.probes.LIMIT,
        extra_requests=1,
        arms=list(MODES),
        shared_prefix=EXTEND,
        retries=0,
        primary="held passes including location / registered tasks",
    )


def register(data):
    plan = base.register(data)
    old = read(base.EV / "public.json")
    require(data["commitment"] != old["commitment"], "reused labels")
    for field in ("parent", "issue"):
        values = {r[field] for r in old["tickets"].values()}
        require(values.isdisjoint(r[field] for r in data["tickets"].values()), "reused problem")
    return dict(plan, policy=fingerprint(policy()))


def controls(data, plan, answer):
    from .nineteen_pool import Exclusions

    base.controls(data, plan, answer)
    old = read(base.EV / "controls.json")
    same(fingerprint(old), read(base.EV / "public.json")["commitment"])
    seen = Exclusions()
    for task in old["tasks"].values():
        seen.remember(task)
    for task in answer["tasks"].values():
        require(not seen.overlaps(task), "overlap with panel B")
        seen.remember(task)


def inputs():
    data, plan = (read(EV / n) for n in ("public.json", "plan.json"))
    same(policy(), read(EV / "policy.json"))
    same(register(data), plan)
    return data, plan


async def _extend(entry, item, roots, client, *, recorded=None, execute=False):
    repo, ticket = prior.base.protocol.inputs(roots, item)
    hit = base.old.hit(entry)
    public = grounded_revision.ground(ticket, hit) if hit else None
    result, programs, files = {}, {}, {}
    live = recorded is None
    for label, mode in EXTEND.items():
        original = entry["arms"][mode]
        old = None if live else recorded[label]
        trace = prior.Witness(
            execution_context.spectrum if live or execute else None, None if live else old["calls"]
        )
        session = None

        async def ask(prompt):
            nonlocal session
            require(mode == "adaptive" and session is None, "unregistered inference")
            if live:
                async with client.session(MODEL.arm) as (complete, session):
                    require(session["version"] == prior.VERSION, "model runtime drift")
                    response = await prior.autopilot.requester(client, MODEL.arm, complete)(prompt)
                print(entry["key"], "recovery", response[-1]["usage"]["total_tokens"], flush=True)
            else:
                session = old["session"]
                turn = old["row"]["turn"]
                response = (*client.verify(prompt, turn, MODEL.arm), turn)
            same(response[-1]["request_sha256"], fingerprint(client.payload(prompt, MODEL.arm)))
            return response

        info = row = candidate = None
        if hit and not original["program"]:
            info, row, candidate = await agent.recover(
                repo, public, hit, original["attempts"], ask, trace=trace, mode=mode
            )
        extra = dict(
            prefix=fingerprint(original),
            session=session,
            diagnosis=info,
            row=row,
            calls=trace.close(),
            program=None,
            modules=None,
        )
        if candidate:
            code, modules, diff = agent.render(repo, hit["sites"], row, candidate["edits"])
            require(
                (code, modules, diff)
                == (candidate["code"], candidate["modules"], candidate["diff"]),
                "untested edit",
            )
            program = execution_context.bundle(repo, hit, code)
            programs[label], files[label] = program, modules
            extra.update(program=digest(program.encode()), modules=hashes(modules))
        if not live:
            same(extra, old)
        result[label] = extra
    return result, programs, files


def _followed(entry, item, name, sessions):
    plus = entry["extra"][name]
    hit = base.old.hit(entry)
    mode = EXTEND[name]
    original = entry["arms"][mode]
    same(plus["prefix"], fingerprint(original))
    calls, info, row, session = (plus[k] for k in ("calls", "diagnosis", "row", "session"))
    require(
        (info is not None) == bool(hit and not original["program"]),
        "retry without location or after public pass",
    )
    probes = info["probes"] if info else []
    require(
        len(probes) <= agent.probes.LIMIT
        and len(calls) == len(probes) + int(bool(row and row["selected"])),
        "probe budget or incomplete ledger",
    )
    parent = hit["observations"] if hit else None
    for i, probe in enumerate(probes):
        observed = calls[i]["observed"]
        complete = reliable_agent._confirmed(observed, len(parent))
        require(
            probe["status"] == ("measured" if complete else "inconclusive"),
            "misclassified intervention",
        )
        if complete:
            _, feedback = reliable_agent._diagnose(SimpleNamespace(**item), parent, observed, [])
            for k, v in feedback.items():
                if k != "counterexample":
                    same(probe[k], v)
        else:
            require(i == len(probes) - 1 and row is None, "continued after incomplete measurement")
    prior_rows = original["attempts"]
    if row:
        require(
            info is not None
            and row["stage"] == "recover"
            and row["route"] is None
            and all(r["status"] in ("rejected", "failed") for r in prior_rows),
            "extra edit not allowed",
        )
        same(row["diagnostic"], fingerprint(info))
        same(row["origin"], "written" if row["turn"] else "rule")
        if row["selected"] is not None:
            require(
                all(score.first._sha(row[k]) for k in ("syntax", "patch"))
                and not any(row["syntax"] == r.get("syntax") for r in prior_rows + probes),
                "diagnostic or duplicate patch",
            )
            observed = calls[-1]["observed"]
            if reliable_agent._confirmed(observed, len(parent)):
                same(row["observed"], observed)
                error, facts = reliable_agent._diagnose(
                    SimpleNamespace(**item), parent, observed, prior_rows
                )
                same([row["error"], row["feedback"]], [error, facts])
                require(
                    row["executed"] and row["status"] == ("failed" if error else "public_pass"),
                    "false public result",
                )
            else:
                require(not row["executed"] and row["status"] == "inconclusive", "incomplete run")
        else:
            require(
                row["status"] == "rejected"
                and not row["executed"]
                and row["error"]
                and not any(k in row for k in ("syntax", "patch", "feedback", "observed")),
                "false rejection",
            )
    if row and row["turn"]:
        score.first._receipt(row["turn"])
        require(
            mode == "adaptive"
            and session
            and session["arm"] == MODEL.arm
            and session["version"] == prior.VERSION
            and session["exited"] is True
            and session["removed"] is True
            and score.first._sha(session["session_sha256"])
            and session["session_sha256"] not in sessions,
            "invalid or reused model session",
        )
        sessions.add(session["session_sha256"])
    else:
        require(session is None, "unused session")
    success = bool(row and row["status"] == "public_pass")
    if success:
        require(
            score.first._sha(plus["program"])
            and plus["modules"]
            and all(score.first._sha(x) for x in plus["modules"].values()),
            "unbound submission",
        )
    else:
        require(plus["program"] is None and plus["modules"] is None, "submission without success")
    return dict(
        attempts=prior_rows + ([row] if row else []),
        program=plus["program"] or original["program"],
        modules=plus["modules"] or original["modules"],
    )


def _audit(entry, item, order, sessions):
    base._audit(entry, item, order, sessions)
    same(list(entry["extra"]), list(EXTEND))
    updated = {n: _followed(entry, item, n, sessions) for n in EXTEND}
    return dict(entry, arms=entry["arms"] | updated)


def validate(data, plan, batch):
    prior.check_seal(plan, batch)
    sessions = set()
    return dict(
        records={
            k: _audit(row, data["tickets"][k], plan["order"][k], sessions)
            for k, row in batch["records"].items()
        }
    )


async def generate(data, plan, roots, folder):
    require(not (EV / "controls.json").exists(), "answers already available")
    folder.mkdir(mode=0o700, parents=True, exist_ok=True)
    client = prior.long_agent.transport(MODEL)
    client._mounts(MODEL.arm)
    vectors = prior.vector_index.VectorIndex(path=folder / "vectors.sqlite")
    records = {}
    sessions = set()
    for k, item in data["tickets"].items():
        entry = prior.resume(folder, k, fingerprint(plan))
        if entry is None:
            print(k, "start", flush=True)
            entry, _, _ = await base._run(k, item, plan["order"][k], roots, client, vectors)
            entry["extra"], _, _ = await _extend(entry, item, roots, client)
            _audit(entry, item, plan["order"][k], sessions)
            prior.finish(folder, k, entry)
            print(k, "sealed", flush=True)
        else:
            _audit(entry, item, plan["order"][k], sessions)
        records[k] = entry
    batch = dict(registration=fingerprint(plan), records=records, seal=fingerprint(records))
    validate(data, plan, batch)
    prior.write(folder / "frozen.json", batch)


async def replay(data, plan, batch, roots, *, execute=False, cache=None):
    validate(data, plan, batch)
    programs, modules = {}, {}
    client = prior.long_agent.transport(MODEL)
    vectors = prior.vector_index.VectorIndex(path=cache) if cache else None
    for k, item in data["tickets"].items():
        primary = dict(batch["records"][k])
        extra = primary.pop("extra")
        entry, text, files = await base._run(
            k, item, plan["order"][k], roots, client, vectors, recorded=primary, execute=execute
        )
        _, more, changed = await _extend(
            entry, item, roots, client, recorded=extra, execute=execute
        )
        for name, mode in EXTEND.items():
            if mode in text:
                more[name], changed[name] = text[mode], files[mode]
        for name, program in (text | more).items():
            programs[k, name] = program
            modules[k, name] = (files | changed)[name]
        print(k, "replayed", flush=True)
    return programs, modules


def summarize(data, plan, batch, answer, observed):
    expanded = validate(data, plan, batch)
    controls(data, plan, answer)
    tasks, consumed = {}, {}
    additional = []
    for k, entry in expanded["records"].items():
        target = answer["tasks"][k]
        found = score.first.prior.blind_score.located(target, entry["location"])
        arms = {}
        for mode, arm in entry["arms"].items():
            obs = observed.get(k, {}).get(mode)
            status = score.first.confirmation.grade_arm(arm, found, answer["controls"][k], obs)
            if not arm["attempts"] and base.old.chosen(entry["location"]) is not None:
                status = (
                    "wrong_location"
                    if not found
                    else "no_option"
                    if entry["editable"]
                    else "no_anchor"
                )
            if obs is not None:
                consumed.setdefault(k, {})[mode] = obs
            arms[mode] = score.case(arm, status)
            if mode in EXTEND:
                more = entry["extra"][mode]
                details = more["diagnosis"]
                probes = len(details["probes"]) if details else 0
                row = more["row"]
                if row and row["turn"]:
                    additional.append(row["turn"])
                arms[mode].update(probes=probes, recovery=row and row["status"])
                base_mode = EXTEND[mode]
                if arm["program"] and arm["program"] == entry["arms"][base_mode]["program"]:
                    same(obs, observed.get(k, {}).get(base_mode))
        tasks[k] = dict(
            repo=target["repo"],
            target=target["qualified"],
            located=found,
            arms=arms,
            probes=len(entry["location"]["probes"]),
            editable=entry["editable"],
        )
    same(consumed, observed)
    prefix = score.costs(batch)
    extra = score._usage(additional)
    physical = {k: prefix[k] + extra[k] for k in extra}
    totals = {n: score.metrics([t["arms"][n] for t in tasks.values()]) for n in MODES}
    for name in EXTEND:
        totals[name]["probes"] = sum(t["arms"][name]["probes"] for t in tasks.values())
        totals[name]["extra_edits"] = sum(
            t["arms"][name]["recovery"] is not None for t in tasks.values()
        )
    return dict(
        batch=fingerprint(batch),
        tasks=tasks,
        physical=physical,
        additional=extra,
        totals=totals,
        observations=observed,
    )
