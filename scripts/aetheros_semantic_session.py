"""Public-only semantic editing mode for the R5-04 approval state machine."""

import asyncio
import json
from pathlib import Path

from scripts import aetheros_semantic as agent, aetheros_causal_propose as engine
from aetheros.history.admission import require
from aetheros.history.admit_runner import fingerprint
from aetheros.history.snapshot import digest
from aetheros.workbench import causal_context, grounded_revision, evidence_search


async def repair(
    repo,
    ticket,
    target,
    prior=None,
    *,
    model=True,
    contrast=False,
    portfolio=False,
    portfolio_retry=False,
    feedback_repair=False,
    profile=None,
    root=None,
    selection=False,
    intervention=False,
    branch_diagnosis=False,
    refine=False,
):
    """Rebuild a confirmed location. Neither target nor model receives a hidden test."""
    profile = profile or engine.MODEL
    require(not portfolio_retry or portfolio, "retry needs portfolio")
    require(
        not feedback_repair or (portfolio and not portfolio_retry),
        "feedback repair requires standalone portfolio",
    )
    if portfolio:
        require(
            not (contrast or refine or selection or intervention or branch_diagnosis),
            "conflicting portfolio strategy",
        )
        if feedback_repair:
            from scripts import aetheros_response as strategy
        elif portfolio_retry:
            from scripts import aetheros_portfolio_retry as strategy
        else:
            from scripts import aetheros_portfolio as strategy
    elif contrast:
        require(
            not (refine or selection or intervention or branch_diagnosis),
            "contrast is a standalone strategy",
        )
        from scripts import aetheros_contrast as strategy
    elif refine:
        require(intervention and model and not selection, "refine needs intervention model")
        from scripts import aetheros_intervention_refine as strategy
    elif intervention:
        require(not selection, "conflicting model modes")
        from scripts import aetheros_intervention as strategy
    elif selection:
        from scripts import aetheros_semantic_choice as strategy
    else:
        strategy = agent
    witness = engine.prior.Witness(
        None if prior else agent.ctx.spectrum, prior["calls"] if prior else None
    )

    def trace(program, driver, inputs):
        return causal_context.resolve(repo, program).trace(program, driver, inputs, run=witness)

    (index,) = [
        i for i, (c, *_) in enumerate(repo.index) if [c["path"], c["symbol"], c["start"]] == target
    ]
    hit = evidence_search._probe(
        repo, ticket, evidence_search.call_search.graph(repo), index, trace
    )
    require(hit.get("matched") is True, "diagnosis not reproducible")
    rows = []
    candidate = None
    points = {}
    if (intervention or contrast or portfolio) and not model:
        rows, candidate, points = await strategy.solve(repo, ticket, hit, None, trace)
    elif model:
        if prior:
            turns = iter(r["turn"] for r in prior["attempts"])
            client = engine.prior.long_agent.transport(profile)

            async def ask(prompt):
                turn = next(turns)
                return (*client.verify(prompt, turn, profile.arm), turn)

            rows, candidate, points = await strategy.solve(repo, ticket, hit, ask, trace)
            require(next(turns, None) is None, "unused response")
        else:
            async with grounded_revision.local_model(profile, root) as ask:
                rows, candidate, points = await strategy.solve(repo, ticket, hit, ask, trace)
    origin = ("selected" if selection else "written") if candidate else None
    fallback = []
    if branch_diagnosis:
        require(intervention, "branch diagnosis requires intervention mode")
        from scripts import aetheros_branch_probe

        points["branch_diagnosis"] = aetheros_branch_probe.diagnose(repo, ticket, hit, trace)
    if portfolio and candidate:
        origin = "rule" if points["attempts"][points["choice"]]["origin"] == "rules" else "written"
    if intervention or contrast or portfolio:
        fallback = points["probes"]
        if candidate and not rows:
            origin = "rule"
    elif not candidate and not any(r["error"] == "incomplete_execution" for r in rows):
        fallback, candidate = await agent.search.retry.solve(
            repo, grounded_revision.ground(ticket, hit), hit, None, trace=trace, mode="rules"
        )
        if candidate:
            origin = "rule"
    diff = candidate["diff"] if candidate else ""
    evidence = dict(
        version=strategy.VERSION,
        revision=repo.revision,
        repo=repo.key,
        model=profile.pin if model else None,
        ticket=fingerprint(vars(ticket)),
        location=dict(choice=0, probes=[hit]),
        attempts=rows,
        points=points,
        rules=fallback,
        origin=origin,
        calls=witness.close(),
        patch=digest(diff.encode()) if diff else None,
    )
    if prior:
        require(fingerprint(evidence) == fingerprint(prior), "semantic replay changed")
    return evidence, diff


def local_profile(cfg, replay=False):
    from scripts import aetheros_contrast as contrast

    settings = cfg.get("local_model")
    if settings is None:
        return engine.MODEL, None
    require(
        (cfg.get("contrast") is True or cfg.get("portfolio") is True)
        and not cfg.get("rules")
        and isinstance(settings, dict)
        and set(settings) == {"name", "pin", "root"},
        "expected an explicit local model",
    )
    root = Path(settings["root"])
    require(root.is_absolute(), "absolute model root required")
    profile = contrast.profile(settings["name"], settings["pin"])
    if not replay:
        engine.prior.long_agent.transport(profile, root)._mounts(profile.arm)
    return profile, root


def propose(cfg):
    profile, model_root = local_profile(cfg, "digest" in cfg)
    out = Path(cfg["output"])
    root = Path(cfg["source"].rsplit("::", 1)[0]).resolve(strict=True)
    require(
        not out.is_symlink() and not out.resolve().is_relative_to(root), "output inside repository"
    )
    repo = engine.Repository.open(cfg["source"])
    ticket = engine.parse(engine.delivery_bundle.load(Path(cfg["ticket"])))
    file = out / "evidence.json"
    patch = out / "proposal.patch"
    prior = None
    if "digest" in cfg:
        prior = engine.delivery_bundle.load(file)
        require(fingerprint(prior) == cfg["digest"], "semantic digest mismatch")
    else:
        out.mkdir(mode=0o700)
    evidence, diff = asyncio.run(
        repair(
            repo,
            ticket,
            cfg["confirmed"],
            prior,
            model=not cfg.get("rules"),
            feedback_repair=cfg.get("feedback_repair") is True,
            portfolio_retry=cfg.get("portfolio_retry") is True,
            portfolio=cfg.get("portfolio") is True,
            contrast=cfg.get("contrast") is True,
            profile=profile,
            root=model_root,
            refine=cfg.get("refine") is True,
            branch_diagnosis=cfg.get("branch_diagnosis") is True,
            intervention=cfg.get("intervention") is True,
            selection=cfg.get("selection") is True,
        )
    )
    if prior is None:
        with file.open("x") as f:
            json.dump(evidence, f, allow_nan=False)
        if diff:
            with patch.open("xb") as f:
                f.write(diff.encode())
    require(
        not patch.is_symlink()
        and (patch.read_bytes() == diff.encode() if diff else not patch.exists()),
        "patch mismatch",
    )
    rows = evidence["attempts"]
    return dict(
        status="review" if diff else "no_patch",
        version=evidence["version"],
        digest=fingerprint(evidence),
        revision=repo.revision,
        origin=evidence["origin"],
        patch=evidence["patch"],
        requests=len(rows),
        executions=sum(r["executed"] for r in rows),
        tokens=sum(r["turn"]["usage"]["total_tokens"] for r in rows),
        rule_attempts=len(evidence["rules"]),
        errors=[r["error"] for r in rows if r["error"]],
        selected=[r.get("selected") for r in rows],
        evidence=evidence["points"],
    ), diff
