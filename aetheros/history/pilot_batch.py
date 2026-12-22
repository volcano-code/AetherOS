"""Freeze every model turn before grading. No transport or target chosen by model text."""

import json
import time

from aetheros.integrations.hermes.completion import AdmissionError
from aetheros.integrations.hermes.workspace_client import parse_protocol_json
from aetheros.ledger.models import canonical_json
from . import proposal
from .pilot import LOCATE, TASKS, edit_goal, fingerprint, index_for, locate_goal, render, selection
from .snapshot import digest


def write_new(path, data):
    with path.open("xb") as file:
        file.write(data)


def save(path, value):
    write_new(path, (json.dumps(value, indent=2, ensure_ascii=False) + "\n").encode())


def policy():
    model = proposal.model_policy()
    del model["system_sha256"]  # Per-task edit systems and one shared locator, below.
    return dict(version=1, model=model, locate_sha256=digest(LOCATE.encode()),
                tasks=[task.manifest() for task in TASKS], max_turns=2, retries=0)


def inputs(task, repo):
    with task.checkout(repo) as (root, tree):
        if tree != task.tree:
            raise ValueError("parent mismatch")
        return index_for(task, root), (root / task.target).read_bytes()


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


def reconstruct(task, index, source, turns, failed):
    """Rebuild the prompts as well as the exact admitted edit from original model outputs."""
    info = dict(id=task.slug, index_sha256=fingerprint(index), turns=turns, selected=None)

    def finish(status, patch=None):
        if len(turns) != consumed or (failed != (status == "inference_error")):
            raise ValueError("unexplained turns")
        return dict(info, status=status), patch

    consumed = 0
    if not turns:
        return finish("inference_error")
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
        return finish("inference_error")
    check_turn(turns[1], goal)
    consumed += 1
    try:
        output, patch = render(task, source, turns[1]["response"])
    except (ValueError, SyntaxError):
        return finish("invalid_edit")
    info.update(candidate_sha256=digest(output), patch_sha256=digest(patch))
    return finish("proposed", patch)


async def generate(repos, folder):
    # An existing directory, including an interrupted one, is never a fresh run.
    folder.mkdir(mode=0o700)
    spec = policy()
    save(folder / "protocol.json", spec)
    prepared = [inputs(t, repos[t.repo]) for t in TASKS]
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
        failed = False
        try:
            response = await turn(locate_goal(task, index), LOCATE)
            try:
                selected = selection(index, response)
            except ValueError:
                selected = None
            if selected == (task.target, task.symbol):
                await turn(edit_goal(task, source)[0], task.system)
        except (AdmissionError, TimeoutError):
            # Unknown usage stays unknown. No retries or fallback.
            failed = True
        row, patch = reconstruct(task, index, source, turns, failed)
        if patch:
            write_new(slot / "fix.patch", patch)
        row["elapsed_ms"] = int(1000 * (time.monotonic() - started))
        save(slot / "proposal.json", row)
        rows.append(row)
    frozen = dict(protocol=spec, proposals=rows)
    save(folder / "frozen.json", frozen)
    return dict(batch_sha256=fingerprint(frozen), statuses=[row["status"] for row in rows])


def validate(frozen, repos, approved, folder=None):
    if (approved != fingerprint(frozen) or set(frozen) != {"protocol", "proposals"}
            or canonical_json(frozen["protocol"]) != canonical_json(policy())):
        raise ValueError("unapproved batch or changed protocol")
    prepared = []
    for task, row in zip(TASKS, frozen["proposals"], strict=True):
        index, source = inputs(task, repos[task.repo])
        rebuilt, patch = reconstruct(task, index, source, row["turns"],
                                     row["status"] == "inference_error")
        elapsed = row["elapsed_ms"]
        if (type(elapsed) is not int or elapsed < 0
                or canonical_json(dict(rebuilt, elapsed_ms=elapsed)) != canonical_json(row)):
            raise ValueError("proposal mismatch")
        if folder:
            slot = folder / task.slug
            for i, turn in enumerate(row["turns"], 1):
                raw = parse_protocol_json((slot / f"turn-{i}.json").read_bytes())
                if canonical_json(raw) != canonical_json(turn):
                    raise ValueError("changed turn")
            if patch and (slot / "fix.patch").read_bytes() != patch:
                raise ValueError("changed patch")
        prepared.append((task, row, patch))
    return prepared
