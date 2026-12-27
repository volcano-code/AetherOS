"""Constrain the edit prompt with parent AST facts. Preserve the frozen compact solver and guard."""

import ast
import importlib.util

from aetheros.history.admission import require
from aetheros.ledger import canonical_json
from . import compact_agent
from .expression_prompt import short

VERSION = "R4-20.2"


def descriptor():
    return dict(compact_agent.descriptor(), version=VERSION)


def constraints(slot, observations):
    """Hints only. Neither a patch template nor a source of new edit permissions."""
    node = slot.node
    if slot.role == "condition":
        for test in ast.walk(node):
            if not isinstance(test, ast.Compare) or len(test.ops) < 2:
                continue
            terms = [test.left, *test.comparators]
            parts = [
                ast.unparse(ast.Compare(terms[i], [op], [terms[i + 1]]))
                for i, op in enumerate(test.ops)
            ]
            return (
                "Read the chain as separate constraints: "
                + " AND ".join(parts)
                + ". For a range change, remove only an obsolete bound. "
                "Keep unrelated guards and any still valid bounds. "
                "Adding more conditions with AND cannot allow a previously excluded input."
            )
    if slot.role == "keywords":
        return "The original signature is fixed. If no names are unfilled, no keyword addition is legal."
    if (
        slot.role == "dict_value"
        and isinstance(node, ast.Call)
        and isinstance(node.func, ast.Attribute)
        and node.func.attr == "get"
    ):
        return (
            "Distinguish a missing key from a falsy value and a wrong type. "
            "If required, test with isinstance before using the value, and keep the existing "
            "default for all invalid cases. Apply any required length bound to valid values."
        )
    if slot.role == "element" and slot.ctx.keys and slot.ctx.fields:
        return (
            "A mapping lookup uses obj.field[key] with an existing field and an unquoted key alias. "
            "Distinguish keys from the values they identify. To extend a list, concatenate lists "
            "outside the method call. Keep the method argument in its original input domain."
        )
    if slot.role == "keyword" and isinstance(node, ast.Name):
        values = [row["value"] for row in observations]
        if values and all(v[0] == "value" and isinstance(v[1], str) for v in values):
            hint = (
                "Observed outputs are text. Keep a string-valued argument a string. "
                "A conditional expression can select between two strings."
            )
            if "re" in slot.available:
                hint += (
                    " Use a regex match as the condition, never as the string value. "
                    "In a regex {n,} means at least n occurrences, {n} means exactly n."
                )
            return hint
    if slot.role == "return" and isinstance(node, ast.Tuple):
        return (
            f"Return one tuple with {len(node.elts)} elements. The enclosing branch is already "
            "selected. Use only names bound here. Never copy an input or error transcript into code."
        )
    return ""


def feedback(history):
    if not history:
        return ""
    row = history[-1]
    repeated = (
        len(history) > 1 and row.get("proposal") and history[-2].get("proposal") == row["proposal"]
    )
    cause = str(row["error"])
    message = short(row.get("hint", ""), 360)
    return (
        f"Last attempt failed ({short(cause, 80)}). {message} "
        + ("That strategy failed twice. " if repeated else "")
        + "Start again from the original blank. Use a different approach and preserve working inputs."
    )


def build(repo, ticket, hit, table, keys, history, tool):
    # Reuse public observations, scope, dependency signatures, output schema and the same field order.
    # Do not include the previous program or the failed proposal in the new prompt.
    prompt = compact_agent.build(repo, ticket, hit, table, keys, [], tool)
    prompt["stage"] = "correct" if history else "edit"
    fields = prompt["schema"]["properties"]
    slots = [(field, table[k]) for field, k in zip(fields, keys, strict=True)]
    slot = slots[0][1]
    context = prompt["context"]
    if len(slots) == 1 and slot.role == "return" and isinstance(slot.node, ast.Constant):
        # Avoid suggesting unrelated available functions for a terminal constant.
        context = "\n".join(
            [
                "Task: " + short(ticket.issue, 1000),
                f"The function {short(slot.ctx.name, 120)} has already checked the preceding branches.",
                "Original expression: " + short(slot.raw, 315),
                "Only replace the constant value in: return ___",
                "Prefer a single Python scalar literal. No parsing, calls, conditions or return keyword. "
                "Keep quotes on string literals only.",
            ]
        )
    else:
        if len(slots) == 2:
            context += (
                "\nBoth original expressions must change. Each blank has its own scope. "
                "Keep existing function calls, including aliases, in the caller. "
                "Correct the called function using its own parameters."
            )
        for field, item in slots:
            hint = constraints(item, hit.get("observations", []))
            if hint:
                context += "\n" + field + ": " + short(hint, 620)

    correction = feedback(history)
    if correction:
        context += "\n" + correction

    def fits(body):
        messages = [dict(role="system", content=prompt["system"]), dict(role="user", content=body)]
        return len(canonical_json(messages).encode()) <= 7500

    if not fits(context):
        context = "\n".join(
            [
                "Task: " + short(ticket.issue, 240),
                *(field + " " + s.role + " original: " + short(s.raw, 225) for field, s in slots),
                short(correction, 320),
            ]
        )
    require(fits(context), "input_limit")
    return dict(prompt, context=context)


def _instance():
    # R4-20.1 pins its module bytes. Instantiate the bundled solver in a private namespace,
    # just as the local model transport does for each profile. No user-derived module paths.
    spec = importlib.util.spec_from_file_location(__package__ + "._guided", compact_agent.__file__)
    solver = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(solver)
    solver.build = build
    solver.VERSION = solver.Policy.VERSION = VERSION
    return solver


_policy = _instance()
solve = _policy.solve
generate = _policy.generate
