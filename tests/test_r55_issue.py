"""R5-05 development regression: offline, no model or upstream checkout needed."""

import json
from pathlib import Path
import unittest
from unittest.mock import patch
from aetheros.workbench.local_repository import Repository, functions
from scripts import aetheros_issue as lab
from scripts import aetheros_issue_study as study


def fixture():
    files = {
        "pkg/api.py": b"from .core import f as helper\n\ndef update(x, step=1):\n    return helper(x,step)\n",
        "pkg/core.py": b"def f(a,b):\n    return a-b\n",
        "tests/test_api.py": b"import pytest\n@pytest.fixture\ndef amount():\n    return 4\ndef test_case(amount):\n    assert update(amount,step=2)==6\n",
    }
    index = [
        item for p, s in files.items() if p.startswith("pkg/") for item in functions(p, s, "a" * 40)
    ]
    return Repository("toy", "a" * 40, files, index, ["tests/test_api.py"])


class IssueTests(unittest.TestCase):
    def setUp(self):
        self.repo = fixture()

    def test_frames(self):
        self.assertEqual(
            lab.frames(self.repo, 'File "/tmp/pkg/api.py", line 4, in update\npkg/core.py:2: in f'),
            [(0, 4), (1, 2)],
        )
        self.assertFalse(lab.frames(self.repo, "pkg/core.py:800: in f\npkg/api.py:4: in wrong"))

    def test_chain(self):
        edges = lab.search.call_search.graph(self.repo)
        for i in [0, 1]:
            (row,) = lab.chain(self.repo, edges, i)
            self.assertEqual(row["line"], 4)
            self.assertEqual(row["callee"], ["pkg/core.py", "f", 1])

    def test_sentence(self):
        for issue in (
            "调用 update(4, step=2) 实际返回 2，预期返回 6。",
            "update(4,2) returns 2 instead of 6.",
        ):
            _, t = lab.intake(self.repo, dict(issue=issue))
            self.assertEqual(t.inputs, [[4, 2]])
            self.assertEqual(t.expected, [["value", 6]])
            self.assertEqual(t.actual, [["value", 2]])

    def test_partial(self):
        info, t = lab.intake(
            self.repo,
            dict(issue="库存数量出错", traceback="pkg/api.py:4: in update\nValueError: private"),
        )
        self.assertIsNone(t)
        self.assertTrue(info["chain"])
        self.assertNotIn("private", str(info))
        self.assertEqual(info["exception"], "ValueError")

    def test_fields(self):
        _, t = lab.intake(
            self.repo, dict(issue="计算失败\n参数：[4,2]\n预期：6", traceback="ValueError: private")
        )
        self.assertEqual(t.actual, [["error", "ValueError"]])

    def test_same_behavior(self):
        report, t = lab.intake(self.repo, dict(issue="update(4) returns 3 instead of 3"))
        self.assertEqual(report["status"], "not_reproduced")
        self.assertIsNone(t)

    def test_fixture(self):
        with patch.object(
            lab.execution_context,
            "spectrum",
            return_value=[{"value": ["value", 2], "events": [[2, "line", ""]]}],
        ):
            _, t = lab.intake(
                self.repo, dict(issue="increase quantity", pytest="tests/test_api.py::test_case")
            )
            self.assertEqual(t.inputs, [[4, 2]])

    def test_do_not_execute(self):
        for text in [
            'assert update(open("x")) == 9',
            "assert update(**unknown) == 3",
            "assert update(2) == other()",
        ]:
            self.assertEqual(lab.assertion(text, self.repo), (None, []))
        with self.assertRaises(ValueError):
            lab.intake(self.repo, dict(issue="fail", adapter="return 42"))

    def test_unstable(self):
        probe = dict(sites={"A": self.repo.index[0][0]}, observations=[{"value": ["value", 2]}])
        with (
            patch.object(lab, "rank", return_value=([0], {}, [], {})),
            patch.object(
                lab.search, "inspect", return_value=dict(probes=[probe], choice=0, ambiguous=False)
            ),
            patch.object(lab.search, "_probe", return_value=dict(matched=True, observations=[])),
        ):
            self.assertEqual(lab.locate(self.repo, None, None)["status"], "unstable")

    def test_regression(self):
        path = Path(__file__).resolve().parents[1] / "docs/evidence/r5-05/study.json"
        rows = json.loads(path.read_bytes())
        self.assertEqual(len({(r["group"], r["key"]) for r in rows}), 36)
        self.assertEqual(rows, study.score(json.loads(path.read_bytes())))
        self.assertTrue(all(len(r["top"]) == len(r["probes"]) <= 8 for r in rows))
        self.assertEqual(sum(r["hit"] for r in rows if r["group"] == "direct"), 6)

    def test_report_bounds(self):
        root = Path(__file__).resolve().parents[1] / "docs/evidence/r5-05"
        rows = json.loads((root / "study.json").read_bytes())
        self.assertEqual(sum(x["hit"] for x in rows), 30)
        self.assertEqual(sum(x["recalled"] for x in rows), 33)
        for row in rows:
            if row["status"] == "located":
                self.assertIn(row["confirmed"], row["top"])
                self.assertRegex(row["observations"], r"^[0-9a-f]{64}$")
                self.assertTrue(row["executed"])
            else:
                self.assertIsNone(row["confirmed"])
        demo = json.loads((root / "integration.json").read_bytes())
        caller, callee = demo["cross_file"]["executed"]
        self.assertNotEqual(caller["path"], callee["path"])
        self.assertEqual(set(demo["known_issue"]["checks"]), {"public", "independent"})

    def test_ask_before_inference(self):
        from scripts import aetheros_unified as app
        from tempfile import TemporaryDirectory

        with TemporaryDirectory() as folder:
            file = Path(folder) / "config"
            ticket = Path(folder) / "issue"
            ticket.write_text(
                json.dumps({"issue": "Missing input", "traceback": "pkg/api.py:4: in update"})
            )
            file.write_text(
                json.dumps(dict(source="toy::" + "a" * 40, ticket=str(ticket), diagnose=True))
            )
            with (
                patch.object(lab.engine.Repository, "open", return_value=self.repo),
                patch.object(lab.vector_index, "VectorIndex") as vec,
                patch.object(app, "propose") as propose,
            ):
                job = app.Session(file)
                job.step("propose")
                self.assertEqual(job.state, "needs_input")
                propose.assert_not_called()
                vec.assert_not_called()
                with self.assertRaises(ValueError):
                    job.step("public")
