#!/usr/bin/env python3
"""Two synthetic edits and one tool selection. Never executes model output."""

import argparse
import ast
import asyncio
from hashlib import sha256
import json
from pathlib import Path
import sys
import time

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from aetheros.integrations.hermes import local_qwen as local  # noqa: E402
from aetheros.integrations.hermes.workspace_client import parse_protocol_json  # noqa: E402
from aetheros.ledger.models import canonical_json  # noqa: E402


def example(factor):
    source = "def scale(n):\n    return n\n"
    issue = f"The scale function must return its input multiplied by {factor}."
    reply = {"version": 1, "path": "solution.py", "context_digest": sha256(
        (issue + source).encode()).hexdigest(), "replacement": None, "explanation": None}
    user = {"input": {"body": issue, "source": source}, "reply": reply,
            "instructions": "Return only the reply JSON. Fill both nulls with strings. "
                            "Give complete Python source and a one-line explanation."}
    return local.payload([{"role": "user", "content": canonical_json(user)}], 512)


def selection():
    tools = [{"type": "function", "function": {
        "name": name, "description": purpose, "parameters": {"type": "object",
            "properties": {"symbol": {"type": "string"}}, "required": ["symbol"]},
    }} for name, purpose in (("find_definition", "Locate a symbol in source code."),
                              ("count_tests", "Count test cases for a symbol."))]
    return local.payload([{"role": "user", "content":
        "Use one tool to locate the definition of the symbol invoice_total. Do not answer in prose."}],
        256, tools=tools)


def check(msg, factor):
    if not factor:
        calls = msg.get("tool_calls", [])
        return (len(calls) == 1 and calls[0]["function"]["name"] == "find_definition"
                and calls[0]["function"]["arguments"] == {"symbol": "invoice_total"})
    if msg.get("tool_calls"):
        return False
    actual = parse_protocol_json(msg["content"].encode())
    expected = json.loads(example(factor)["messages"][0]["content"])["reply"]
    if (set(actual) != set(expected) or not actual["explanation"].strip()
            or any(actual[k] != v for k, v in expected.items() if v is not None)):
        return False
    tree = ast.dump(ast.parse(actual["replacement"]))
    return any(tree == ast.dump(ast.parse("def scale(n): return " + expr))
               for expr in (f"n * {factor}", f"{factor} * n"))


async def measure():
    rows = []
    for factor in (2, 3, None):
        request = example(factor) if factor else selection()
        row = {"case": f"scale_{factor}" if factor else "tool_choice",
               "request_sha256": sha256(canonical_json(request).encode()).hexdigest(),
               "passed": False}
        start = time.monotonic()
        try:
            async with asyncio.timeout(60):
                raw = await local._chat(request)
            msg, usage = local.result(raw)
            row.update(usage=usage, ollama=raw["version"], elapsed_ns=raw["elapsed_ns"],
                       response_sha256=sha256(canonical_json(msg).encode()).hexdigest())
            row["passed"] = check(msg, factor)
            if row["passed"]:
                row["result"] = ("find_definition" if not factor else
                                 json.loads(msg["content"])["replacement"])
        except Exception:
            row["error"] = "unconfirmed_generation"
        row["wall_ms"] = round((time.monotonic() - start) * 1000)
        rows.append(row)
    return {"version": 1, "profile": local.profile(), "rows": rows,
            "passed": all(r["passed"] for r in rows), "tool_executions": 0, "paid_calls": 0}


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    if args.output.resolve().is_relative_to(ROOT):
        parser.error("choose a new file outside the checkout")
    with args.output.open("x") as stream:
        data = asyncio.run(measure())
        json.dump(data, stream, sort_keys=True, indent=2)
        stream.write("\n")
    print(json.dumps([(r["case"], r["passed"], r["wall_ms"]) for r in data["rows"]]))
    raise SystemExit(int(not data["passed"]))
