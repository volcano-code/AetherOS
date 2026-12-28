"""The next proposal must see verified public feedback within the local model's byte budget."""

from unittest import TestCase

from aetheros.history import eighteen, native_score
from aetheros.ledger import canonical_json
from aetheros.workbench import delivery_agent as agent, long_agent


def feedback():
    return dict(
        changes=["+" + "x" * 159 for _ in range(4)],
        tests=["tests/test_orders.py::test_missing_quantity"]
        + [f"tests/test_{'other' * 36}.py::test_case{i}" for i in range(11)],
        failed=13,
        total=301,
        receipt="private_receipt",
        syntax="private_syntax",
        hidden=["private_test"],
        trace="private_trace",
    )


class RevisionPrompt(TestCase):
    def check(self, text, errors, details, issue=None):
        issue = issue or "Correct missing quantities " + "空" * 380
        prompt = agent._prompt(issue, text, details, errors)
        context = prompt["context"]
        self.assertEqual(prompt["stage"], "correct")
        self.assertIn(issue, context)
        self.assertIn("1|def quantity", context)
        if details["tests"]:
            self.assertIn(details["tests"][0], context)
        self.assertRegex(context, r'"failed":\s*13\b')
        self.assertRegex(context, r'"total":\s*301\b')
        self.assertNotIn("private_", context)
        if errors:
            self.assertIn("duplicate_ast", context)
        self.assertLessEqual(len(canonical_json(context).encode()), 6350)
        client = long_agent.transport(eighteen.MODEL)
        self.assertTrue(client.payload(prompt, eighteen.MODEL.arm)["messages"])
        return context

    def test_four_long_changes_do_not_hide_public_failures(self):
        context = self.check("def quantity(n):\n    return n\n", [], feedback())
        self.assertIn("+xxx", context)

    def test_escaping_and_long_source_cannot_evict_feedback_or_last_error(self):
        text = "def quantity(n):\n" + '    value = "单\'位"\n' * 620 + "    return n\n"
        edits = [dict(at="2", op="replace", new="return " + repr("失败" * 240))]
        errors = [dict(error="duplicate_ast", edits=edits)]
        details = dict(feedback(), changes=["+" + '"\\' * 79] * 4)
        self.check(text, errors, details)

    def test_no_safe_public_name_still_keeps_counts(self):
        details = dict(feedback(), tests=[])
        context = self.check("def quantity(n):\n    return n\n", [], details)
        self.assertNotIn("tests/", context)

    def test_full_size_node_and_escaped_report_keep_original_line_numbers(self):
        base = "tests/test_types.py::test_"
        first = base + "x" * (2048 - len(base))
        details = dict(feedback(), tests=[first, "tests/test_types.py::test_extra"])
        text = "def quantity(n):\n    return n\n"
        error = dict(error="duplicate_ast", edits=[dict(at="2", new="值" * 260)])
        context = self.check(text, [error], details, issue='"' * 1200)
        self.assertIn("2|    return n", context)

    def test_prompt_revision_is_separate_from_the_native_study(self):
        study = native_score.registration()
        self.assertEqual(study["strategy"]["version"], "R4-23.5")
        self.assertNotEqual(study["strategy"]["version"], agent.descriptor()["version"])
        self.assertEqual(
            study["strategy"],
            dict(agent.descriptor(), version="R4-23.5"),
        )
