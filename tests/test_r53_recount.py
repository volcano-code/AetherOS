"""An independent second calculation should reject drift, even in optimized Python."""

from copy import deepcopy
from importlib.util import module_from_spec, spec_from_file_location
from pathlib import Path
from unittest import TestCase

import test_r53_study as fixture

ROOT = Path(__file__).resolve().parents[1]
SPEC = spec_from_file_location("independent_recount", ROOT / "docs/evidence/r5-03/recount.py")
audit = module_from_spec(SPEC)
SPEC.loader.exec_module(audit)


class PortableAudit(TestCase):
    def setUp(self):
        stub = fixture.Accounting()
        stub.setUp()
        self.case = stub.record
        self.ticket = stub.ticket
        self.policy = audit.read(audit.ROOT / "policy.json")

    def count(self, name="causal"):
        calls = iter(self.case["calls"])
        if name == "causal":
            next(calls)
        return audit.trials(name, self.case["arms"][name], self.ticket, self.policy, calls, set())

    def test_order_and_budget(self):
        for name, diagnostics in (("direct", 0), ("causal", 1)):
            m = self.count(name)
            self.assertEqual(
                (m["diagnostics"], m["executions"], m["public"], m["corrected_public"]),
                (diagnostics, 1, 1, 0),
            )
        a = self.case["arms"]["causal"]["attempts"]
        a.append(deepcopy(a[-1]))
        with self.assertRaisesRegex(ValueError, "early stop"):
            self.count()

    def test_held_outcomes_are_typed(self):
        ctrl = dict(after=[["value", 1], ["value", True]], hidden=[1])
        self.assertTrue(audit.held([["value", True]], ctrl))
        self.assertFalse(audit.held([["value", 1]], ctrl))
        with self.assertRaisesRegex(ValueError, "incomplete holdout"):
            audit.held([], ctrl)

    def test_receipt_and_trajectory(self):
        bad = self.case["calls"][1]["observed"]
        bad[0]["events"] = []
        with self.assertRaisesRegex(ValueError, "incomplete trace"):
            self.count()
        self.case["arms"]["causal"]["attempts"][0]["turn"]["elapsed_ms"] += 100
        with self.assertRaisesRegex(ValueError, "model response"):
            self.count()

    def test_native_requires_comparable_failure_then_passes(self):
        sample = dict(
            status="completed",
            suite="A",
            environment="e",
            pytest="p",
            total=2,
            skipped=0,
            failed=0,
            image="i",
            backend="b",
        )
        rows = dict(parent=dict(sample, failed=1), reference=sample.copy(), causal=sample.copy())
        self.assertTrue(audit.upstream({"A": rows}, "causal"))
        self.assertFalse(audit.upstream({}, "causal"))
        for name, delta in (
            ("parent", dict(failed=0)),
            ("causal", dict(failed=1)),
            ("reference", dict(failed=1)),
            ("causal", dict(total=1)),
            ("reference", dict(status="collection_error")),
        ):
            with self.subTest(name=name, delta=delta):
                changed = deepcopy(rows)
                changed[name].update(delta)
                self.assertFalse(audit.upstream({"A": changed}, "causal"))
