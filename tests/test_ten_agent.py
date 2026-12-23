"""Synthetic control-flow and mock receipt tests. No checkout or network."""
import asyncio
from copy import deepcopy
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from aetheros.history import ten_agent as a, ten_model as model, ten_patch as editor
from aetheros.history import function_search as search
from aetheros.history.snapshot import digest
from test_repair_v2 import SMALL, evidence
from test_repair_v4 import PIN, Fake, receipt


def change(line, value, end=None):
    return dict(at=str(line), end=str(end or line), new=value)


def answer(text):
    return dict(cause="Both inputs are needed.", changes=[change(2, text)])


def turn(request, response):
    raw = dict(version="1.2.3", manifest=model.local.q.PIN, elapsed_ns=1, response=dict(
        model=model.local.q.MODEL, message=dict(role="assistant", content=json.dumps(response)),
        done=True, done_reason="stop", prompt_eval_count=21, eval_count=15))
    return model.inspect(raw, request, raw["version"], 0)


class Structured(unittest.TestCase):
    def setUp(self):
        self.parent = receipt(["-1", "1"])
        self.hits = search.search(SMALL.files, SMALL.revision, SMALL.issue, k=3, hybrid=True)
        self.enterContext(patch.object(a.search_v3, "replay", return_value=self.hits))
        self.enterContext(patch.object(a.evidence_read, "read", side_effect=evidence))
        self.prompts = []

    def collect(self, *ideas):
        seq = iter([dict(rank="1"), *ideas])

        async def generate(prompt):
            self.prompts.append(prompt)
            return turn(prompt, next(seq))

        with TemporaryDirectory() as folder:
            return asyncio.run(a.run(Fake(), None, {}, self.parent, PIN, Path(folder)/"job", generate))

    def test_public_counterexample_drives_repair_on_original(self):
        row = self.collect(answer("return a"), dict(answer("return a + b"), bad_row="1"))
        self.assertEqual([x["stage"] for x in row["events"]],
                         ["locate", "read", "edit", "probe", "correct", "probe"])
        final = self.prompts[-1]
        self.assertEqual(final["schema"]["properties"]["bad_row"]["enum"], ["1"])
        self.assertEqual(final["context"]["candidate"][0]["actual"], "2")
        self.assertNotIn("independent", str(final))
        self.assertNotIn("collection_sha256", str(final))
        self.assertEqual(row["decision"]["status"], "proposed")
        diff = a.replay(SMALL, self.parent, PIN, row, set())
        self.assertIn(b"-    return a - b", diff)
        for field in ("turn", "input", "extra", "tree", "decision"):
            bad = deepcopy(row)
            if field == "turn":
                bad["events"][2]["turn"]["response"] = "{}"
            elif field == "input":
                bad["events"][4]["input_sha256"] = "0"*64
            elif field == "extra":
                bad["events"].append(row["events"][-1])
            elif field == "tree":
                bad["events"][3]["public"]["examples"][0]["actual"] = "5"
            else:
                bad["decision"]["status"] = "invalid"
            with self.subTest(field=field), self.assertRaises(ValueError):
                a.replay(SMALL, self.parent, PIN, bad, set())

    def test_invalid_number_and_stop(self):
        row = self.collect(dict(cause="unsupported", changes=[change(99, "x")]),
                           dict(cause="not enough evidence", changes=[]))
        self.assertFalse(self.prompts[-1]["context"]["previous"]["executed"])
        self.assertNotIn("bad_row", self.prompts[-1]["schema"]["properties"])
        self.assertEqual(row["decision"]["status"], "stopped")
        self.assertFalse(any("public" in e for e in row["events"]))

    def test_duplicate_patch_not_rerun(self):
        fail = answer("return a")
        row = self.collect(fail, dict(fail, bad_row="1"))
        outcomes = row["decision"]["attempts"]
        self.assertEqual(outcomes[1]["reason"], "duplicate_ast")
        self.assertEqual(outcomes[-1]["origin"], "operator")
        self.assertEqual(outcomes[-1]["status"], "proposed")
        self.assertEqual(len([e for e in row["events"] if "public" in e]), 2)

    def test_no_repeat_on_public_pass(self):
        row = self.collect(answer("return a + b"))
        self.assertEqual(len(self.prompts), 2)
        self.assertEqual(row["decision"]["status"], "proposed")

    def test_schema_binds_operator_and_counterexample(self):
        req = a.edit("x", {}, ["2", "3"], self.parent, {"public": self.parent})
        for obj in (dict(answer("return a"), bad_row="2"), dict(answer("return 1"), bad_row=1),
                    dict(answer("return b"), bad_row="1", action="edit"),
                    dict(cause="x", bad_row="1", changes=[change(2, "a")]*5)):
            self.assertEqual(model.verify(req, turn(req, obj)), (None, "invalid_reply"))
        self.assertEqual(model.decode(req, '{"cause":"x","cause":"y"}', "stop")[1], "invalid_reply")
        self.assertEqual(model.decode(req, "{}", "length")[1], "output_truncated")
        correct = dict(answer("return a + b"), bad_row="1")
        t = turn(req, correct)
        self.assertEqual(model.verify(req, t), (correct, None))
        with self.assertRaises(ValueError):
            model.verify(dict(req, system="changed system"), t)

    def test_atomic_multiple_ranges_and_early_returns(self):
        code = (b"def normalize(text):\n    if not text:\n        return text\n"
                b"    try:\n        return text.upper()\n    except ValueError:\n        return text\n")
        cite, = search.search({"src/app.py": code}, digest(code), "normalize text")
        view, _ = editor.context(code, cite)
        self.assertIn([5, "Return", ["2F", "try4"]], view["exits"])
        self.assertIn([7, "Return", ["2F", "except6"]], view["exits"])
        module, _ = editor.render(code, cite, [change(7, "return None"),
                                          change(3, "empty = None\nreturn empty")])
        self.assertIn(b"return empty\n    try:", module)
        self.assertIn(b"except ValueError:\n        return None", module)
        for edits in ([change(7, "return None"), change(7, "return 1")],
                      [change(3, "return None"), change(7, "return missing")],
                      [change(1, "def x(text):")], [change(3, "import sys")],
                      [change(3, "return text.unrecognized()")], [change(3, "return text")],
                      [change(3, "return None"), change(5, "return (")]):
            with self.subTest(edits=edits), self.assertRaises(ValueError):
                editor.render(code, cite, edits)
