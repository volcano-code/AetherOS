"""Bounded model repair with counterexamples, shared by the operator and the offline study."""

import ast
from contextlib import nullcontext
from aetheros.history.admission import require
from aetheros.history.admit_runner import fingerprint
from . import (
    compact_edit,
    expression_agent as baseline,
    expression_edit as edit,
    expression_prompt as ranking,
    grounded_revision,
    local_execution,
    long_agent as runtime,
    recovery_prompt,
    repair_feedback as feedback,
    resolution,
    statement_edit,
)

VERSION = "R4-22"


def descriptor():
    return dict(resolution.descriptor(), version=VERSION, locator=resolution.VERSION)


def syntax(code):
    return fingerprint(
        {
            label: ast.dump(ast.parse(code[label]), include_attributes=False)
            for label in sorted(code)
        }
    )


def decode(repo, sites, table, raw):
    edits = [dict(at=e["at"], new=compact_edit.expression(table[e["at"]], e["new"])) for e in raw]
    plan = edit.bind(table, edits)
    changes, _, patch = compact_edit.apply(repo, sites, plan)
    return changes, patch, plan, edits != raw


def _reason(table, raw, why):
    info = ranking.hint(table, raw, why)
    if info.get("invalid"):
        info["hint"] += " Invalid: " + ", ".join(info["invalid"])
    return info["hint"]


class Policy:
    VERSION = VERSION

    def __init__(self, native=None):
        self.native = native

    async def solve(self, repo, ticket, location, ask, trace, read):
        if not ask or location["choice"] is None:
            return await baseline.solve(repo, ticket, location, ask, trace, read)
        hit = location["probes"][location["choice"]]
        sites = hit["sites"]
        source = {key: runtime.coedit.source(repo, c) for key, c in sites.items()}
        original = hit.get("observations", [])
        old = set(runtime.ft.failures(original, ticket.expected))
        rank = runtime.ft.localize(source["A"], original, ticket.expected)
        answer, error, turn = await ask(runtime.diagnostic(ticket, hit, rank, source))
        tool = answer["tool"] if answer else "inspect_branch"
        evidence = runtime.inspect(tool, ticket, hit, rank)
        inspection = (
            tool
            + " "
            + ranking.short(
                {"suspicious lines": [x["at"] for x in evidence]}
                if tool == "inspect_branch"
                else evidence,
                170,
            )
        )
        result = dict(
            attempts=[],
            turns=[turn],
            rejected=[] if answer else [dict(error=error)],
            selected=None,
            status="no_pass",
            sites=sites,
            rank=rank,
            runs=0,
            tool=tool,
            evidence=evidence,
            proofs={k: read(c, repo.excerpt(c)) for k, c in sites.items()},
            focus=[],
        )
        records = []
        result["correction"] = dict(
            records=records,
            outcome="no_pass",
            repository=self.native["receipt"] if self.native else None,
        )
        history = []
        observed = []
        blocked = set()
        table = edit.catalog(repo, sites)

        def execute(changes, patch, origin, **attributes):
            key = syntax(changes)
            digest = fingerprint(patch)
            if self.native and (self.native["patch"] == digest or self.native.get("syntax") == key):
                return "previously_failed"
            if key in blocked:
                return "duplicate_ast"
            blocked.add(key)
            trial = dict(
                origin=origin,
                patch=digest,
                functions=sorted(changes),
                failed=[],
                regressed=[],
                **attributes,
            )
            if original:
                require(result["runs"] < runtime.MAX_RUNS, "execution budget")
                result["runs"] += 1
                text = runtime.ctx.bundle(repo, hit, changes)
                out = trace(text, ticket.driver(sites["A"]), ticket.inputs)
                if out is None:
                    return "incomplete_execution"
                failed = runtime.ft.failures(out, ticket.expected)
                trial.update(events=out, failed=failed, regressed=sorted(set(failed) - old))
                if origin == "model":
                    record = feedback.capture(
                        ticket=ticket,
                        sites=sites,
                        before=original,
                        patch=digest,
                        program=text,
                        edits=trial["edits"],
                        after=out,
                    )
                    records.append(
                        dict(
                            feedback.public_summary(record),
                            round=len(history),
                            request=result["turns"][-1]["request_sha256"],
                            uses=observed[-1]["receipt"] if observed else None,
                            progress=feedback.progress(observed, record),
                            focus=history[-1]["axis"],
                        )
                    )
                    history[-1]["feedback"] = record["receipt"]
                    observed.append(record)
            result["attempts"].append(trial)
            if trial["failed"]:
                return "wrong_result"
            result.update(
                selected=len(result["attempts"]) - 1,
                status="public_pass" if original else "unverified",
            )
            result["correction"]["outcome"] = (
                "unverified"
                if not original
                else "rules_public"
                if origin != "model"
                else "corrected_public"
                if len(observed) > 1
                else "first_pass"
            )
            return None

        for _ in range(runtime.ROUNDS if table else 0):
            ranking_spec = ranking.prompt(ticket, hit, source, table, rank, tool, evidence, history)
            previous = observed[-1] if observed else None
            keys, axis = recovery_prompt.choose(table, ranking_spec, history, previous)
            spec = recovery_prompt.build(
                repo, ticket, hit, table, keys, history, inspection, previous, self.native, axis
            )
            answer, error, turn = await ask(spec)
            result["turns"].append(turn)
            step = dict(
                anchors=keys,
                axis=axis,
                normalized=False,
                proposal=list(answer.values()) if answer else [],
            )
            history.append(step)
            result["focus"].append(
                dict(
                    anchors=keys,
                    axis=axis,
                    fields=list(spec["schema"]["properties"]),
                    normalized=False,
                    uses=previous["receipt"] if previous else None,
                )
            )
            raw = []
            if answer:
                try:
                    raw = recovery_prompt.translate(spec, answer, keys, previous)
                    changes, patch, edits, norm = decode(repo, sites, table, raw)
                except (
                    SyntaxError,
                    ValueError,
                    OverflowError,
                    RecursionError,
                    UnicodeError,
                ) as exc:
                    error = str(exc)[:80] if type(exc) is ValueError else "compile_error"
                else:
                    result["focus"][-1]["normalized"] = norm
                    error = execute(changes, patch, "model", edits=edits)
                    if not error:
                        return result, changes
            why = error or "empty_edit"
            step.update(
                error=why,
                hint=_reason(table, raw, why),
                avoid=[ranking.short(value, 115) for value in step["proposal"]],
            )
            repeated = why in ("duplicate_ast", "previously_failed") or (
                why == "wrong_result"
                and records[-1]["progress"] in ("same_execution", "same_output")
            )
            repeated_static = (
                why not in ("wrong_result", "incomplete_execution")
                and bool(raw)
                and any(
                    row["anchors"] == keys
                    and row["error"] == why
                    and row["proposal"] == step["proposal"]
                    for row in history[:-1]
                )
            )
            repeated = repeated or repeated_static
            step["repeated"] = repeated
            failure = dict(
                error=why, anchors=keys, hint=step["hint"], strategy=axis, repeated=repeated
            )
            if why == "wrong_result":
                failure.update(
                    failed_rows=observed[-1]["broken"], regressed=observed[-1]["regressed"]
                )
            result["rejected"].append(failure)
            if repeated_static:
                break

        # An explicitly requested repository correction must be a different model proposal.
        if original and not self.native:
            pool = runtime.grammar.generate(source["A"], ticket.issue, rank)
            result.update(pool=len(pool), invalid_rules=0)
            for option in pool:
                if result["runs"] >= runtime.MAX_RUNS:
                    break
                changes = {"A": option.code}
                try:
                    _, patch = statement_edit.render(repo, sites, changes)
                except (SyntaxError, ValueError, RecursionError, OverflowError):
                    result["invalid_rules"] += 1
                    continue
                if not execute(changes, patch, "grammar", family=option.family):
                    return result, changes
        result["correction"]["outcome"] = (
            "no_progress"
            if any(r.get("repeated") for r in result["rejected"])
            else "budget_exhausted"
            if table
            else "unsupported"
        )
        return result, None


solve = Policy().solve


async def generate(repo, ticket, profile, root=None, *, vectors, native=None, effect=None):
    def stage(name):
        return effect(name) if effect else nullcontext()

    def read(cite, text):
        with stage("read"):
            return local_execution.read(cite, text)

    def trace(*args):
        with stage("probe" if locating else "candidate"):
            return runtime.ctx.spectrum(*args)

    class Index:
        def score(self, repo, issue):
            with stage("index"):
                return vectors.score(repo, issue)

    locating = True

    def locate(*args):
        nonlocal locating
        result = resolution.locate(*args)
        locating = False
        return result

    async with grounded_revision.local_model(profile, root) as ask:

        async def request(prompt):
            with stage("diagnose" if prompt["stage"] in ("diagnostic", "diagnose") else "edit"):
                return await ask(prompt)

        return await grounded_revision.decide(
            repo,
            ticket,
            request,
            read,
            trace,
            Index(),
            solver=Policy(native),
            locator=locate,
        )
