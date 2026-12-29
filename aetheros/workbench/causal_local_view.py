"""Optional, private path report after replay. Nothing here runs the program."""

import ast
import json

from aetheros.history.admission import require
from aetheros.history.admit_runner import fingerprint
from aetheros.history.fourteen_score import same
from . import (
    atomic_edit,
    causal_closure,
    causal_context,
    causal_inspector,
    execution_context,
    reliable_agent,
)


def _blocks(repo, hit, text, original):
    """Recover A/B from the exact exercised source, excluding any binding shim."""
    original_text = execution_context.bundle(repo, hit, original)
    first = "\n".join(original[k] for k in sorted(original))
    require(original_text.startswith(first), "unexpected parent program")
    suffix = original_text[len(first) :]
    require(text.endswith(suffix), "changed binding")
    source = text.removesuffix(suffix)
    blocks = {"A": source}
    if "B" in original:
        a, b = ast.parse(source).body
        require(isinstance(a, ast.FunctionDef) and isinstance(b, ast.FunctionDef), "function pair")
        lines = source.split("\n")
        blocks = dict(A="\n".join(lines[: b.lineno - 1]), B="\n".join(lines[b.lineno - 1 :]))
    for tag, block in blocks.items():
        same(atomic_edit.function(block).name, atomic_edit.function(original[tag]).name)
    same(text, execution_context.bundle(repo, hit, blocks))
    return blocks


def _public_calls(result):
    """Label only the programs for which the solver actually called the executor."""

    def probes():
        for n, fact in enumerate((result.get("investigation") or {}).get("probes", []), 1):
            yield f"probe{n}", f"临时探测 {n}", fact

    remaining = probes()
    for number, row in enumerate(result["attempts"], 1):
        if row["stage"] in ("recover", "refine"):
            yield from remaining
        if row["executed"] or row["status"] == "inconclusive":
            origin = {"written": "模型", "rule": "规则"}[row["origin"]]
            yield f"edit{number}", f"第 {number} 轮 · {origin}", row
    yield from remaining


def _text(value):
    # Preserve large integers, float spellings and quoted strings through
    # JavaScript display, without exposing them in stdout.
    return json.dumps(value, ensure_ascii=False, allow_nan=False, separators=(",", ":"))


def _formatted(pair):
    return "抛出 " + pair[1] if pair[0] == "error" else _text(pair[1])


def _stage(blocks, obs):
    closure = causal_closure.focus(blocks, obs)
    return (
        (closure.sources, closure.observations, closure.offset) if closure else (blocks, obs, None)
    )


def _observation(context, program, driver, inputs, record):
    """Bind the displayed source to the raw execution, then undo line offsets."""

    def verify(code, adapter, rows):
        same(fingerprint([code, adapter, rows]), record["request"])
        return record["observed"]

    return context.trace(program, driver, inputs, run=verify)


def build(repo, ticket, result, captured, notes, *, execute):
    """Bind replay programs to their public results, including negative results.

    Append no program for a static rejection or incomplete run. Supplying an
    inaccurate call count, order, program or result invalidates the report.
    """
    point = result["location"]
    local = dict(receipt=fingerprint(result), executed=execute, notes=notes, examples=[])
    if point["choice"] is None:
        require(not captured and not result["calls"], "execution without match")
        return local
    hit = point["probes"][point["choice"]]
    require(hit["matched"] and len(captured) == len(result["calls"]), "unmatched program trace")
    parent = atomic_edit.sources(repo, hit["sites"])
    same([v["value"] for v in hit["observations"]], ticket.actual)
    versions = {"parent": ("父版本", *_stage(parent, hit["observations"]))}
    previous = "parent"
    context = causal_context.resolve(repo, execution_context.bundle(repo, hit, parent))
    same(context.receipt(), result["context"])
    driver = ticket.driver(hit["sites"]["A"])
    for (key, title, item), text, record in zip(
        _public_calls(result), captured, result["calls"], strict=True
    ):
        obs = _observation(context, text, driver, ticket.inputs, record)
        is_probe = key.startswith("probe")
        if is_probe:
            same(fingerprint(text), item["experiment"])
        if item["status"] == "inconclusive":
            require(
                not reliable_agent._confirmed(obs, len(ticket.inputs)),
                "unexpected complete observation",
            )
            continue
        require(reliable_agent._confirmed(obs, len(ticket.inputs)), "incomplete observations")
        if not is_probe and "observed" in item:
            same(obs, item["observed"])
        if not is_probe:
            previous = key
        feedback = item if is_probe else item["feedback"]
        same(feedback["outcomes"], fingerprint([r["value"] for r in obs]))
        shown = _blocks(repo, hit, text, parent)
        versions[key] = (title, *_stage(shown, obs))
    original = versions["parent"][1]
    cases = dict(
        issue=ticket.issue, expected=ticket.expected, aliases={"B": hit.get("edge", {}).get("name")}
    )
    variants = {}
    for key, (title, blocks, obs, offset) in versions.items():
        reference = versions[previous][1] if key == "parent" else original
        changes, _ = causal_inspector.changes(blocks, reference)
        v = causal_inspector.trace(blocks, obs, cases, changes, allow_empty=True)
        for r in v["rows"]:
            r["display"] = _formatted(r.pop("result"))
        variants[key] = dict(v, title=title, offset=offset)
    selected = hit["sites"]["A"]
    local["examples"].append(
        dict(
            key="local",
            revision=repo.revision[:10],
            file=selected["path"],
            symbol=selected["symbol"],
            inputs=[_text(v) for v in ticket.inputs],
            expected=[_formatted(v) for v in ticket.expected],
            variants=variants,
        )
    )
    return local
