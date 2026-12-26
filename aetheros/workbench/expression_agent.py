"""Expression editor with the same localization, diagnosis, execution and rule budgets as R4-19."""

import ast

from aetheros.history.admit_runner import fingerprint
from . import expression_edit as edit
from . import expression_prompt as drafting
from . import grounded_revision as shared, revision_agent as statements
from . import long_agent as prior, statement_edit

VERSION = "R4-20"


def descriptor():
    return {**shared.descriptor(), "version": VERSION}


async def generate(repo, ticket, profile, root=None):
    async with shared.local_model(profile, root) as ask:
        return await shared.decide(
            repo,
            ticket,
            ask,
            prior.autopilot.engine.read,
            prior.ctx.spectrum,
            prior.call_search.bge._run,
            solver=Policy,
        )


async def solve(repo, ticket, location, ask, trace, read):
    attempts, turns, rejected = [], [], []
    result = dict(
        attempts=attempts, turns=turns, rejected=rejected, selected=None, status="not_located"
    )
    if location["choice"] is None:
        return result, None
    hit = location["probes"][location["choice"]]
    sites = hit["sites"]
    source = {label: prior.coedit.source(repo, cite) for label, cite in sites.items()}
    original = hit.get("observations", [])
    rank = prior.ft.localize(source["A"], original, ticket.expected)
    old = set(prior.ft.failures(original, ticket.expected))
    result.update(status="no_pass", sites=sites, rank=rank, runs=0)
    tool = "inspect_branch"
    if ask:
        answer, error, receipt = await ask(prior.diagnostic(ticket, hit, rank, source))
        turns.append(receipt)
        if answer:
            tool = answer["tool"]
        else:
            rejected.append(dict(error=error))
    result["proofs"] = {k: read(c, repo.excerpt(c)) for k, c in sites.items()}
    evidence = prior.inspect(tool, ticket, hit, rank)
    result.update(tool=tool, evidence=evidence)
    table = edit.catalog(repo, sites)
    blocked = set()

    def execute(changes, patch, origin, **metadata):
        # Keep exceptions from the runner separate from a model's static edit errors.
        key = fingerprint({k: ast.unparse(ast.parse(v)) for k, v in changes.items()})
        if key in blocked:
            return "duplicate_ast"
        blocked.add(key)
        entry = dict(
            origin=origin,
            patch=fingerprint(patch),
            functions=sorted(changes),
            failed=[],
            regressed=[],
            **metadata,
        )
        if original:
            result["runs"] += 1
            obs = trace(
                prior.ctx.bundle(repo, hit, changes), ticket.driver(sites["A"]), ticket.inputs
            )
            if obs is None:
                return "incomplete_execution"
            failures = prior.ft.failures(obs, ticket.expected)
            entry.update(events=obs, failed=failures, regressed=sorted(set(failures) - old))
        attempts.append(entry)
        if entry["failed"]:
            return "wrong_result"
        result.update(
            selected=len(attempts) - 1, status="public_pass" if original else "unverified"
        )
        return None

    failures = []
    if ask and table:
        for _ in range(prior.ROUNDS):
            prompt = drafting.prompt(ticket, hit, source, table, rank, tool, evidence, failures)
            answer, error, receipt = await ask(prompt)
            turns.append(receipt)
            edits = answer["edits"] if answer else []
            if edits:
                try:
                    plan = edit.bind(table, edits)
                    changes, _, patch = edit.apply(repo, sites, plan)
                except (SyntaxError, OverflowError, RecursionError, UnicodeError):
                    error = "compile_error"
                except ValueError as exc:
                    error = str(exc)[:80]
                else:
                    error = execute(changes, patch, "model", edits=plan)
                    if not error:
                        return result, changes
            why = error or "empty_edit"
            info = drafting.hint(table, edits, why)
            failure = statements.remember(
                attempts, failures, edits, why, ticket.expected, None, info.get("role", "undecoded")
            )
            failure.update(info)
            failures.append(failure)
            rejected.append(failure)
    if original:
        pool = prior.grammar.generate(source["A"], ticket.issue, rank)
        result.update(pool=len(pool), invalid_rules=0)
        for option in pool:
            if result["runs"] >= prior.MAX_RUNS:
                break
            changes = {"A": option.code}
            try:
                _, patch = statement_edit.render(repo, sites, changes)
            except (ValueError, SyntaxError, RecursionError, OverflowError):
                result["invalid_rules"] += 1
                continue
            error = execute(changes, patch, "grammar", family=option.family)
            if not error:
                return result, changes
    return result, None


class Policy:
    """The interactive and paired adapters reference the very same solver."""

    VERSION = VERSION
    solve = staticmethod(solve)
