"""Freeze every model turn before grading. No transport or target chosen by model text."""

import json
import time

from aetheros.ledger.models import canonical_json
from . import proposal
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


def reconstruct(task, index, source, turns):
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


def validate(frozen, repos, approved, folder=None):
    version = frozen["protocol"]["version"]
    if (approved != fingerprint(frozen) or set(frozen) != {"protocol", "proposals"}
            or canonical_json(frozen["protocol"]) != canonical_json(policy(version))):
        raise ValueError("unapproved batch or changed protocol")
    if folder:
        from .pilot_files import verify_files
        verify_files(folder, frozen)
    prepared = []
    for task, row in zip(TASKS, frozen["proposals"], strict=True):
        index, source = inputs(task, repos[task.repo], version)
        rebuilt, patch = reconstruct(task, index, source, row["turns"])
        elapsed = row["elapsed_ms"]
        if (type(elapsed) is not int or elapsed < 0
                or canonical_json(dict(rebuilt, elapsed_ms=elapsed)) != canonical_json(row)):
            raise ValueError("proposal mismatch")
        prepared.append((task, row, patch))
    return prepared
