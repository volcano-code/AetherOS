"""Issue-only reproduction, independent of local weights and test containers."""

from copy import deepcopy
from unittest import TestCase
from unittest.mock import patch

from aetheros.workbench.local_repository import Repository, functions
from scripts import aetheros_unified as app, aetheros_reproduce as triage

issue = triage.issue
URI = "toy::" + "a" * 40
REPORT = "Increment should add the step\n[4,2] -> 6\n[7,0] -> 7"


def fixture():
    path = "pkg/api.py"
    body = b"def update(x, step=1):\n    return x-step\ndef wrong(x, step):\n    return x*step\n"
    return Repository("toy", "a" * 40, {path: body}, list(functions(path, body, "a" * 40)), [])


def result(first, second=7):
    return [dict(value=["value", v], events=[[2, "line", ""]]) for v in (first, second)]


class Reproduce(TestCase):
    def setUp(self):
        self.repo = fixture()
        self.enterContext(patch.object(issue.engine.Repository, "open", return_value=self.repo))
        self.enterContext(patch.object(issue, "rank", return_value=([0, 1], {}, [], {})))
        self.encoder = self.enterContext(patch.object(issue.vector_index, "VectorIndex"))
        self.encoder.return_value.score.return_value = dict(query="query")
        self.trace = self.enterContext(patch.object(issue.execution_context, "spectrum"))
        self.trace.side_effect = lambda p, d, x: result(2) if "update" in p else result(8, 0)

    def test_named_and_positional(self):
        self.assertIs(app.triage, triage)
        text = "调用 update(4,step=2) 应该返回 6。\nupdate(7,0) should return 7"
        report, ticket = triage.diagnose(URI, dict(issue=text))
        self.assertEqual(report["inferred"], 2)
        self.assertEqual(
            ticket["examples"],
            [dict(args=[4, 2], actual=2, expected=6), dict(args=[7, 0], actual=7, expected=7)],
        )
        self.assertTrue(
            all(
                call.args[1] in ("return update(*x)", "return wrong(*x)")
                for call in self.trace.call_args_list
            )
        )

    def test_anonymous(self):
        report, ticket = triage.diagnose(URI, dict(issue=REPORT))
        self.assertEqual(report["confirmed"], ["pkg/api.py", "update", 1])
        self.assertEqual(report["status"], "located")
        self.assertEqual(ticket["examples"][0]["actual"], 2)
        self.assertNotIn("actual", report)

    def test_structured(self):
        data = dict(
            issue="Increment",
            examples=[dict(args=[4, 2], expected=6), dict(args=[7, 0], expected=7)],
        )
        saved = deepcopy(data)
        self.assertEqual(triage.diagnose(URI, data)[0]["status"], "located")
        self.assertEqual(data, saved)

    def test_mixed_targets_or_unsafe(self):
        for text in (
            "update(1) -> 3\nwrong(2) -> 0",
            "update(2) -> 4\nupdate(2) -> 3",
            "update(open('path')) -> 8",
            "update(1) -> callback()",
            "update(**unknown) -> 0",
            "[2] -> 1",
            "update(3) -> 1e999",
            "\n".join(f"update({i}) -> 0" for i in range(9)),
        ):
            with self.subTest(text=text):
                state, ticket = triage.diagnose(URI, dict(issue=text))
                self.assertEqual(state["status"], "needs_input")
                self.assertIsNone(ticket)
        self.trace.assert_not_called()
        self.encoder.assert_not_called()

    def test_expected_error(self):
        report, ticket = triage.diagnose(
            URI, dict(issue="update(4,2) -> raises ValueError\nupdate(7,0) → 7")
        )
        self.assertEqual(ticket["examples"][0]["expected_error"], "ValueError")
        self.assertEqual(report["status"], "located")

    def test_actual_error_needs_confirmed_frame(self):
        observations = result(None)
        observations[0]["value"] = ["error", "ValueError"]
        self.trace.side_effect = lambda p, d, x: observations if "update" in p else result(8, 0)
        data = dict(issue="update(4,2) -> 6\nupdate(7,0) → 7")
        self.assertIsNone(triage.diagnose(URI, data)[1])
        observations[0]["frames"] = [[2, {}]]
        self.assertEqual(triage.diagnose(URI, data)[1]["examples"][0]["actual_error"], "ValueError")
        observations[0]["value"][1] = "NameError"
        self.assertIsNone(triage.diagnose(URI, data)[1])

    def test_unstable_observations(self):
        self.trace.side_effect = [result(2), result(8, 0), result(3), result(8, 0), result(3)]
        self.assertEqual(triage.diagnose(URI, dict(issue=REPORT))[0]["status"], "unstable")

    def test_ambiguous(self):
        self.trace.side_effect = lambda p, d, x: result(2) if "update" in p else result(3)
        self.assertEqual(triage.diagnose(URI, dict(issue=REPORT))[0]["status"], "ambiguous")

    def test_no_contrast(self):
        for raw in (result(7), result(2, 5), []):
            self.trace.side_effect = None
            self.trace.return_value = raw
            self.assertIsNone(triage.diagnose(URI, dict(issue=REPORT))[1])

    def test_already_correct(self):
        self.trace.side_effect = lambda p, d, x: result(6)
        self.assertEqual(
            triage.diagnose(URI, dict(issue="update(4,2) -> 6\nupdate(7,0) -> 7"))[0]["status"],
            "not_reproduced",
        )

    def test_natural_exceptions(self):
        for sentence in ("update(4) should raise ValueError", "update(4) 应抛出 ValueError。"):
            self.assertEqual(
                triage.extract(self.repo, sentence),
                ("update", [dict(args=[4], expected_error="ValueError")]),
            )

    def test_reject_missing_function(self):
        state, ticket = triage.diagnose(URI, dict(issue="not_a_symbol(4) -> 6"))
        self.assertEqual(state["status"], "ambiguous")
        self.assertIsNone(ticket)
        self.encoder.assert_not_called()

    def test_legacy(self):
        data = dict(issue="Regular", examples=[dict(args=[3], actual=2, expected=4)])
        with patch.object(issue, "diagnose") as original:
            triage.diagnose(URI, data)
            original.assert_called_once_with(URI, data)
