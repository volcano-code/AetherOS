"""Freeze every model turn before grading. No transport or target chosen by model text."""

import json
import time

from aetheros.ledger.models import canonical_json
from aetheros.integrations.hermes.workspace_client import parse_protocol_json
from . import pilot_repair, proposal
from .pilot import LOCATE, TASKS, edit_goal, fingerprint, index_for, locate_goal, render, selection
from .snapshot import digest


def write_new(path, data):
    with path.open("xb") as file:
        file.write(data)


def save(path, value):
    write_new(path, (json.dumps(value, indent=2, ensure_ascii=False) + "\n").encode())


def editor(task, version):
    if version == 2 and task.slug == "comfy-12166":
        return task.system + (
            " A previous attempt left the bug unchanged. Trace a text item through continue. "
            "Even if it cannot be previewed, it still contributes one to the total. "
        )
    return task.system


def policy(version):
    if type(version) is not int or version not in (1, 2):
        raise ValueError("unknown protocol")
    model = proposal.model_policy()
    del model["system_sha256"]  # Per-task edit systems and one shared locator, below.
    return dict(version=version, model=model, locate_sha256=digest(LOCATE.encode()),
                tasks=[dict(task.manifest(), system_sha256=digest(editor(task, version).encode()))
                       for task in TASKS], max_turns=2, retries=0)


def inputs(task, repo, version):
    with task.checkout(repo) as (root, tree):
        if tree != task.tree:
            raise ValueError("parent mismatch")
        return index_for(task, root, evidence=version == 2), (root / task.target).read_bytes()


def check_turn(turn, goal):
    usage = turn["metrics"]["usage"]
    m, runtime = turn["metrics"], turn["runtime"]
    if not (
        turn["prompt_sha256"] == digest(goal.encode())
        and m["local_inference"]["response_sha256"] == digest(turn["response"].encode())
        and m["usage_source"] == "ollama" and m["live_attempts"] == 0
        and m["provider_attempts"] == runtime["requests"] == 1
        and runtime["termination_confirmed"] is True and runtime["cleanup_confirmed"] is True
        and all(type(usage[k]) is int and usage[k] > 0
                for k in ("prompt_tokens", "completion_tokens", "total_tokens"))
        and usage["prompt_tokens"] + usage["completion_tokens"] == usage["total_tokens"]
        and usage["completion_tokens"] <= proposal.BUDGET.output_tokens
        and type(m["provider_ms"]) is int and m["provider_ms"] >= 0
    ):
        raise ValueError("inconsistent model turn")


def reconstruct(task, index, source, turns, *, recovery=False, legacy=False):
    """Rebuild the prompts as well as the exact admitted edit from original model outputs."""
    info = dict(id=task.slug, index_sha256=fingerprint(index), turns=turns, selected=None)

    def finish(status, patch=None):
        if len(turns) != consumed:
            raise ValueError("unexplained turns")
        return dict(info, status=status), patch

    consumed = 0
    if not turns:
        raise ValueError("missing model turn")
    check_turn(turns[0], locate_goal(task, index))
    consumed += 1
    try:
        pair = selection(index, turns[0]["response"])
    except ValueError:
        return finish("invalid_selection")
    if not pair:
        return finish("stopped")
    info["selected"] = list(pair)
    if pair != (task.target, task.symbol):
        return finish("outside_edit_scope")
    goal, lines = edit_goal(task, source)
    info["lines"] = lines
    if len(turns) < 2:
        raise ValueError("missing model turn")
    check_turn(turns[1], goal)
    consumed += 1
    try:
        output, patch = render(task, source, turns[1]["response"])
    except (ValueError, SyntaxError):
        if not recovery or task.slug not in ("humanize-320", "comfy-12166"):
            return finish("invalid_edit")
        if len(turns) != 3:
            raise ValueError("missing recovery turn")
        check_turn(turns[2], pilot_repair.goal_for(task, source))
        consumed += 1
        try:
            output, patch = pilot_repair.render_fields(task, source, turns[2]["response"],
                                                       legacy=legacy)
        except (ValueError, SyntaxError):
            return finish("invalid_edit")
    info.update(candidate_sha256=digest(output), patch_sha256=digest(patch))
    return finish("proposed", patch)


async def generate(repos, folder, version):
    # An existing directory, including an interrupted one, is never a fresh run.
    folder.mkdir(mode=0o700)
    spec = policy(version)
    save(folder / "protocol.json", spec)
    prepared = [inputs(t, repos[t.repo], version) for t in TASKS]
    rows = []
    for task, (index, source) in zip(TASKS, prepared, strict=True):
        slot = folder / task.slug
        slot.mkdir(mode=0o700)
        turns = []

        async def turn(goal, system):
            marker = slot / f"turn-{len(turns)+1}"
            write_new(marker.with_suffix(".started"), digest(goal.encode()).encode())
            value = await proposal.generate(goal, system=system)
            save(marker.with_suffix(".json"), value)
            turns.append(value)
            return value["response"]

        started = time.monotonic()
        # Any timeout or unconfirmed cleanup aborts the batch with its start marker intact.
        response = await turn(locate_goal(task, index), LOCATE)
        try:
            selected = selection(index, response)
        except ValueError:
            selected = None
        if selected == (task.target, task.symbol):
            await turn(edit_goal(task, source)[0], editor(task, version))
        row, patch = reconstruct(task, index, source, turns)
        if patch:
            write_new(slot / "fix.patch", patch)
        row["elapsed_ms"] = int(1000 * (time.monotonic() - started))
        save(slot / "proposal.json", row)
        rows.append(row)
    frozen = dict(protocol=spec, proposals=rows)
    save(folder / "frozen.json", frozen)
    return dict(batch_sha256=fingerprint(frozen), statuses=[row["status"] for row in rows])


def recovery_policy(parent, *, legacy=False):
    spec = dict(policy(2), continued_from=parent, max_turns=3, retries=1,
                recovery_system_sha256=digest(pilot_repair.SYSTEM.encode()))
    if not legacy:
        spec["field_schema"] = 2
    return spec


async def recover(repos, original, approved, folder):
    """Continue only v2 parser failures, with no judge output or re-localisation."""
    parent = parse_protocol_json((original / "frozen.json").read_bytes())
    prepared = validate(parent, repos, approved, original)
    if parent["protocol"] != policy(2):
        raise ValueError("only one continuation of an evidence batch")
    folder.mkdir(mode=0o700)
    spec = recovery_policy(approved)
    save(folder / "protocol.json", spec)
    rows = []
    for task, row, patch in prepared:
        slot = folder / task.slug
        slot.mkdir(mode=0o700)
        for i, turn in enumerate(row["turns"], 1):
            write_new(slot / f"turn-{i}.started", turn["prompt_sha256"].encode())
            save(slot / f"turn-{i}.json", turn)
        if row["status"] == "invalid_edit" and task.slug in ("humanize-320", "comfy-12166"):
            index, source = inputs(task, repos[task.repo], 2)
            goal = pilot_repair.goal_for(task, source)
            write_new(slot / "turn-3.started", digest(goal.encode()).encode())
            started = time.monotonic()
            correction = await proposal.generate(goal, system=pilot_repair.SYSTEM)
            elapsed = int(1000 * (time.monotonic() - started))
            save(slot / "turn-3.json", correction)
            updated, patch = reconstruct(task, index, source, [*row["turns"], correction],
                                         recovery=True)
            row = dict(updated, elapsed_ms=row["elapsed_ms"], recovery_ms=elapsed)
        save(slot / "proposal.json", row)
        if patch:
            write_new(slot / "fix.patch", patch)
        rows.append(row)
    frozen = dict(protocol=spec, proposals=rows)
    save(folder / "frozen.json", frozen)
    return dict(batch_sha256=fingerprint(frozen), statuses=[row["status"] for row in rows])


def validate(frozen, repos, approved, folder=None):
    version = frozen["protocol"]["version"]
    parent = frozen["protocol"].get("continued_from")
    legacy = "field_schema" not in frozen["protocol"]
    spec = recovery_policy(parent, legacy=legacy) if parent else policy(version)
    if (approved != fingerprint(frozen) or set(frozen) != {"protocol", "proposals"}
            or canonical_json(frozen["protocol"]) != canonical_json(spec)):
        raise ValueError("unapproved batch or changed protocol")
    if folder:
        from .pilot_files import verify_files
        verify_files(folder, frozen)
    prepared = []
    preceding = []
    for task, row in zip(TASKS, frozen["proposals"], strict=True):
        index, source = inputs(task, repos[task.repo], version)
        rebuilt, patch = reconstruct(task, index, source, row["turns"], recovery=bool(parent),
                                     legacy=legacy)
        elapsed = row["elapsed_ms"]
        if parent:
            old, _ = reconstruct(task, index, source, row["turns"][:2])
            preceding.append(dict(old, elapsed_ms=elapsed))
            if len(row["turns"]) == 3:
                if type(row["recovery_ms"]) is not int or row["recovery_ms"] < 0:
                    raise ValueError("bad recovery elapsed")
                rebuilt["recovery_ms"] = row["recovery_ms"]
        if (type(elapsed) is not int or elapsed < 0
                or canonical_json(dict(rebuilt, elapsed_ms=elapsed)) != canonical_json(row)):
            raise ValueError("proposal mismatch")
        prepared.append((task, row, patch))
    if parent and fingerprint(dict(protocol=policy(2), proposals=preceding)) != parent:
        raise ValueError("changed continuation parent")
    return prepared


def rerender(repos, original, approved, folder):
    """Migrate a pre-fix recovery batch using only its unmodified, verified responses."""
    previous = parse_protocol_json((original / "frozen.json").read_bytes())
    prepared = validate(previous, repos, approved, original)
    prior = previous["protocol"]
    if "continued_from" not in prior or "field_schema" in prior:
        raise ValueError("expected legacy structured fields")
    folder.mkdir(mode=0o700)
    spec = recovery_policy(prior["continued_from"])
    save(folder / "protocol.json", spec)
    rows = []
    for task, row, _ in prepared:
        slot = folder / task.slug
        slot.mkdir(mode=0o700)
        index, source = inputs(task, repos[task.repo], 2)
        updated, patch = reconstruct(task, index, source, row["turns"], recovery=True)
        for key in ("elapsed_ms", "recovery_ms"):
            if key in row:
                updated[key] = row[key]
        for i, turn in enumerate(row["turns"], 1):
            write_new(slot / f"turn-{i}.started", turn["prompt_sha256"].encode())
            save(slot / f"turn-{i}.json", turn)
        save(slot / "proposal.json", updated)
        if patch:
            write_new(slot / "fix.patch", patch)
        rows.append(updated)
    frozen = dict(protocol=spec, proposals=rows)
    save(folder / "frozen.json", frozen)
    return dict(batch_sha256=fingerprint(frozen), statuses=[row["status"] for row in rows],
                model_calls=0, rerendered_from=approved)
