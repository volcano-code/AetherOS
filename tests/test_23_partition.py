"""Independent pytest partitions require identical collection and every selected case."""

import json
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from uuid import uuid4

from aetheros.history.admit_runner import fingerprint
from test_21_native import checkout, commit

NODES = [f"tests/test_units.py::Units::test_count[private-{i}]" for i in range(4)]
SUB = fingerprint("private subtest")


def output(indices=None, broken=(), nodes=NODES):
    ids = list(range(len(nodes))) if indices is None else list(indices)
    calls = [[nodes[i], "failed" if i in broken else "passed"] for i in ids]
    return dict(
        pytest="9.2.0",
        exit=int(bool(set(ids) & set(broken))),
        items=[c[0] for c in calls],
        collection=nodes,
        calls=calls,
        sub=[[nodes[0], SUB, "passed"]] if 0 in ids else [],
        kind="",
        problem="",
        missing="",
        skipped=0,
        deselected=0,
    )


def store(case):
    path = Path(case.enterContext(TemporaryDirectory())) / "review"
    parent = checkout(
        path,
        {
            "calc.py": "def inc(n):\n    return n - 1\n",
            "tests/test_units.py": "class Units:\n    def test_count(self):pass\n",
        },
    )
    (path / "calc.py").write_text("def inc(n):\n    return n + 1\n")
    (path / "tests/test_units.py").write_text(
        "class Units:\n    def test_count(self):pass\n    def test_more(self):pass\n"
    )
    fixed = commit(path, "unit fix")
    return path, [str(path) + "::" + sha for sha in (parent, fixed)]


class Subtests(TestCase):
    def test_parameter_privacy_exact_indices_and_order(self):
        from aetheros.workbench import native_partition as n

        full = n.summarize(output(), None)
        self.assertEqual(full["total"], 4)
        self.assertEqual(full["subtests"], 1)
        self.assertEqual(len(full["nodes"]), 4)
        self.assertEqual(len({v["digest"] for v in full["nodes"]}), 4)
        self.assertNotIn("private", json.dumps(full))
        sel = n.summarize(output([1, 2], broken=[2]), [1, 2])
        self.assertEqual(sel["total"], 2)
        self.assertEqual(sel["failed_indices"], [2])
        self.assertEqual(sel["failures"], ["tests/test_units.py::Units::test_count"])
        self.assertEqual(sel["collection"], full["collection"])
        self.assertEqual(sel["nodes"], full["nodes"][1:3])
        self.assertNotIn("private", json.dumps(sel))

    def test_subtest_failure_even_if_parent_call_succeeds(self):
        from aetheros.workbench import native_partition as n

        report = output()
        report["sub"][0][-1] = "failed"
        report["exit"] = 1
        checked = n.summarize(report, None)
        self.assertEqual(checked["failed_indices"], [0])
        self.assertEqual(checked["failed"], 1)
        self.assertEqual(checked["subtests"], 1)
        self.assertNotEqual(checked["outcomes"], n.summarize(output(), None)["outcomes"])

    def test_missing_duplicate_unknown_skipped_or_deselected_cases_never_pass(self):
        from aetheros.workbench import native_partition as n

        row = output([0, 2])
        for bad in [
            dict(row, calls=row["calls"][1:]),
            dict(row, collection=NODES[::-1]),
            dict(row, items=row["items"][::-1]),
            dict(row, calls=[row["calls"][0]] * 2),
            dict(row, collection=[NODES[0]] * 4),
            dict(row, sub=[[NODES[1], SUB, "passed"]]),
            dict(row, sub=[[NODES[0], SUB, "skipped"]]),
            dict(row, sub=[[NODES[0], "bad", "passed"]]),
            dict(row, exit=1),
            dict(row, skipped=2),
            dict(row, deselected=2),
            dict(row, problem="dependency_missing"),
        ]:
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                n.summarize(bad, [0, 2])
        for indexes in ([0, 0], [2, 0], [False, 2], [-1], [9], []):
            with self.subTest(indexes=indexes), self.assertRaises(ValueError):
                n.summarize(row, indexes)

    def test_full_class_selector_requires_a_real_top_level_class_and_same_history(self):
        from aetheros.workbench import native_partition as n

        path, specs = store(self)
        plan = n.plan_for(specs[0], specs[1].split("::")[1], "tests/test_units.py::Units", ())
        self.assertEqual(plan.description["suite"], "tests/test_units.py::Units")
        self.assertEqual(plan.parent["calc.py"], b"def inc(n):\n    return n - 1\n")
        for selector in (
            "tests/test_units.py::X",
            "tests/test_units.py::Units::test_count[1]",
            "../tests/test_units.py",
            "--help",
            "tests/test_units.py::Units -q",
        ):
            with self.subTest(suite=selector), self.assertRaises(ValueError):
                n.plan_for(specs[0], specs[1].split("::")[1], selector, ())
        with self.assertRaises(ValueError):
            n.plan_for(specs[1], specs[0].split("::")[1], "tests", ())

    def test_real_backend_binding_and_results_must_agree(self):
        from aetheros.workbench import native_partition as n

        _, specs = store(self)
        p = n.plan_for(specs[0], specs[1].split("::")[1], "tests/test_units.py", ())
        row = n.bind_run(p, p.parent, [1, 3], n.summarize(output([1, 3]), [1, 3]), str(uuid4()), 50)
        n.verify_run(p, p.parent, [1, 3], row)
        for key, value in [
            ("source", "0" * 64),
            ("environment", "1" * 64),
            ("image", "unknown"),
            ("cleaned", False),
            ("exited", False),
            ("duration_ms", -1),
            ("run", "x"),
            ("skipped", 1),
            ("total", 0),
            ("failed", 1),
            ("status", "unknown"),
        ]:
            with self.subTest(key=key), self.assertRaises(ValueError):
                n.verify_run(p, p.parent, [1, 3], dict(row, **{key: value}))
        with self.assertRaises(ValueError):
            n.verify_run(p, p.reference, [1, 3], row)
        with self.assertRaises(ValueError):
            n.verify_run(p, p.parent, [0, 2], row)
