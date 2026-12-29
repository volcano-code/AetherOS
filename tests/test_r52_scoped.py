"""The confirmation policy can constrain locations and names but cannot supply an edit."""

import asyncio
import json
import unittest
from aetheros.workbench import reliable_agent as base, scoped_prompt, reliable_edit
from aetheros.history.ten_model import decode
from aetheros.history import reliable_study as study
import test_r52_agent as agent


class ScopeHints(unittest.TestCase):
    def test_do_not_switch_role_on_first_restored_full_request(self):
        sample = agent.Correction()
        sample.setUp()
        source = {"A": "def f(x, y):\n    z = x + y\n    if z:\n        return x\n    return y"}
        full = base.prompt(sample.ticket, source, {}, [], None)
        self.assertEqual(len(full["schema"]["properties"]), 3)
        client = scoped_prompt.Client(None, lambda: source)
        self.assertFalse(client.needs_hints(full))
        client.previous_width = 2
        self.assertFalse(client.needs_hints(full))
        client.previous_width = 3
        self.assertTrue(client.needs_hints(full))
        self.assertEqual(len(scoped_prompt.refine(full, source, set())["schema"]["properties"]), 3)

    def test_future_branch_and_loop_bindings_do_not_leak(self):
        available = scoped_prompt.live_names("""def f(x, /, *, y):
    if x:
        local = y
        both = x
    else:
        both = y
    for a, b in x:
        inner = a
    del y
    return both
""")
        self.assertEqual(available[3], {"x", "y"})
        self.assertEqual(available[6], {"x", "y"})
        self.assertEqual(available[7], {"x", "y", "both"})
        self.assertEqual(available[8], {"x", "y", "both", "a", "b"})
        self.assertEqual(available[10], {"x", "both"})

    def test_handlers_patterns_and_context_managers_have_local_bindings(self):
        live = scoped_prompt.live_names("""def f(x, manager):
    with manager as reader:
        value = reader(x)
    try:
        match x:
            case {"key": key, **extra}:
                return key, extra
            case [name, *tail]:
                return name, tail
    except ValueError as error:
        failure = str(error)
    a = x; b = a
    return b
""")
        original = {"x", "manager"}
        self.assertEqual(live[3], original | {"reader"})
        self.assertEqual(live[7], original | {"key", "extra"})
        self.assertEqual(live[9], original | {"name", "tail"})
        self.assertEqual(live[11], original | {"error"})
        self.assertEqual(live[12], original)
        self.assertEqual(live[13], original | {"a", "b"})

    def test_guard_and_replacement_have_distinct_syntax_and_grounding(self):
        sources = {"A": "def f(a, b):\n    x = b\n    if x < a:\n        return x\n    return b"}
        site = agent.Correction()
        site.setUp()
        prompt = base.prompt(site.ticket, sources, {}, [], None)
        copy = json.loads(json.dumps(prompt))
        q = scoped_prompt.refine(prompt, sources, set())
        self.assertEqual(prompt, copy)
        self.assertIn("A:2", q["context"])
        self.assertIn("before", q["context"])
        fields = q["schema"]["properties"]
        self.assertEqual(list(fields), ["fix", "operand", "guard"])
        self.assertEqual(fields["operand"]["properties"]["instead"], {"type": "string"})
        operands = fields["operand"]["properties"]["at"]["enum"]
        self.assertNotIn("A:2|x", operands)
        self.assertIn("A:3|x", operands)
        revised = scoped_prompt.refine(prompt, sources, {"A:3|x"})
        self.assertNotIn(
            "A:3|x", revised["schema"]["properties"]["operand"]["properties"]["at"]["enum"]
        )
        study.long_agent.transport(study.MODEL).payload(q, study.MODEL.arm)

    def test_never_add_guard_inside_generator(self):
        sources = {"A": "def gen(values):\n    for v in values:\n        yield v"}
        site = agent.Correction()
        site.setUp()
        q = scoped_prompt.refine(base.prompt(site.ticket, sources, {}, [], None), sources, set())
        self.assertNotIn("guard", q["schema"]["properties"])
        self.assertLessEqual(len(q["schema"]["properties"]), 3)

    def test_after_a_truncated_reply_the_model_is_asked_for_a_shorter_answer(self):
        sample = agent.Correction()
        sample.setUp()
        asked = []

        async def ask(q):
            asked.append(q)
            return None, "output_truncated", dict(response="{}", finish="length")

        s = {"A": "def plus(x, y):\n    return x - y"}
        client = scoped_prompt.Client(ask, lambda: s)
        rows, proposal = asyncio.run(
            base.solve(
                sample.repo,
                sample.ticket,
                sample.hit,
                client,
                trace=lambda *_: self.fail("unexpected run"),
            )
        )
        self.assertEqual(len(asked), len(rows))
        self.assertIsNone(proposal)
        self.assertEqual([len(q["schema"]["properties"]) for q in asked], [3, 2, 2])
        self.assertTrue(all(r["error"] == "output_truncated" for r in rows))

    def test_mixed_prose_keeps_the_existing_short_recovery_request(self):
        sample = agent.Correction()
        sample.setUp()
        asked = []

        async def ask(q):
            raw = agent.answer("return x + y")(q["schema"])
            if not asked:
                raw = "notes\n```json\n" + raw + "\n```"
            asked.append(q)
            return (*decode(q, raw, "stop"), dict(response=raw, finish="stop"))

        client = scoped_prompt.Client(ask, lambda: self.fail("unnecessary planning"))
        rows, proposal = asyncio.run(
            base.solve(
                sample.repo,
                sample.ticket,
                sample.hit,
                client,
                trace=lambda *_: agent.outcome(2, 2, 7),
            )
        )
        self.assertEqual(rows[0]["error"], "mixed_output")
        self.assertEqual(client.applied, [False, False])
        self.assertEqual([len(q["schema"]["properties"]) for q in asked], [3, 2])
        self.assertIsNotNone(proposal)

    def test_prompt_and_reply_remain_one_to_one_through_recovery(self):
        sample = agent.Correction()
        sample.setUp()
        issued = []

        async def ask(q):
            raw = agent.answer("return x - y" if not issued else "return x + y")(q["schema"])
            issued.append((q, raw))
            return (*decode(q, raw, "stop"), dict(response=raw, finish="stop"))

        def trace(*args):
            return agent.outcome(2, 2, 7)

        client = scoped_prompt.Client(ask, lambda: {"A": "def plus(x, y):\n    return x - y"})
        rows, proposal = asyncio.run(
            base.solve(sample.repo, sample.ticket, sample.hit, client, trace=trace)
        )
        self.assertEqual([p["stage"] for p, _ in issued], ["edit", "correct"])
        self.assertIn("return x + y", proposal["diff"])
        self.assertEqual([r["turn"]["response"] for r in rows], [raw for _, raw in issued])
        for row, (q, _) in zip(rows, issued, strict=True):
            choices, _ = reliable_edit.envelope(q["schema"], row["turn"])
            self.assertEqual(set(choices), {v["role"] for v in row["candidates"]})
