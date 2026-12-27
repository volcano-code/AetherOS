"""A public pass is never sufficient to deliver. Recheck the full chain on every transition."""

import json
import unittest
from copy import deepcopy
from unittest.mock import patch
from uuid import uuid4

from aetheros.history.admit_runner import fingerprint
from aetheros.workbench import native_partition as n
from test_23_partition import store, output, NODES

PUBLIC = [0, 2]
HELD = [1, 3]


def run(plan, sources, keep, failures=(), nodes=NODES):
    summary = n.summarize(output(keep, failures, nodes), keep)
    return n.bind_run(plan, sources, keep, summary, str(uuid4()), 30)


def calibrated(plan, uses=PUBLIC):
    from aetheros.workbench import acceptance as g

    with patch.object(
        n, "run", side_effect=lambda p, s, k: run(p, s, k, [0] if s == p.parent else [])
    ):
        return g.calibrate(plan, uses)


def prepare(case):
    path, specs = store(case)
    plan = n.plan_for(specs[0], specs[1].split("::")[1], "tests/test_units.py", ())
    return path, specs, plan, calibrated(plan)


def proposal(c):
    return dict(
        id=uuid4().hex,
        binding=fingerprint("candidate"),
        contract=c.binding,
        revision=c.plan.description["parent_revision"],
        repo=c.plan.description["repo"],
        attempts=[{}],
        status="review",
    )


class Contracts(unittest.TestCase):
    def setUp(self):
        from aetheros.workbench import acceptance

        self.g = acceptance
        self.path, self.specs, self.p, self.c = prepare(self)
        self.job = proposal(self.c)
        self.src = {"calc.py": b"def inc(n):\n    return n + 1\n"}
        self.calls = []

    def execute(self, stage, failed=()):
        def invoke(plan, sources, ids):
            self.calls.append(ids)
            return run(plan, sources, ids, [0] if sources == plan.parent else failed)

        self.g.approve(self.c, self.job, self.src, stage)
        with patch.object(n, "run", side_effect=invoke):
            self.g.perform(self.c, self.job, self.src, stage, lambda: None)

    def test_digest_and_adjacent_source_are_pinned_across_processes(self):
        g = self.g
        target = self.path.parent / "test.aetheros-check.json"
        pin = g.write(self.c, target)
        contracts = g.registry({self.job["repo"]: self.specs[0]}, [pin], ())
        loaded = contracts[self.job["repo"]]
        self.assertEqual(loaded.binding, self.c.binding)
        self.assertNotIn("private", target.read_text())
        self.assertNotIn(str(self.path), target.read_text())
        for spec in (pin + "x", str(target)):
            with self.assertRaises(ValueError):
                g.registry({self.job["repo"]: self.specs[0]}, [spec], ())
        with self.assertRaises(ValueError):
            g.registry({self.job["repo"]: self.specs[0]}, [pin, pin], ())
        with self.assertRaises(ValueError):
            g.registry({self.job["repo"]: self.specs[1]}, [pin], ())
        with self.assertRaises(FileExistsError):
            g.write(self.c, target)
        target.write_bytes(target.read_bytes() + b" ")
        with self.assertRaises(ValueError):
            g.registry({self.job["repo"]: self.specs[0]}, [pin], ())

    def test_malformed_overlapping_or_unreproduced_partition_not_admitted(self):
        for ids in ([], [0, 1, 2, 3], [1, 3], [0, 0], [True], [4]):
            with self.subTest(keep=ids), self.assertRaises(ValueError):
                calibrated(self.p, ids)
        bad = deepcopy(self.c.record)
        bad["reference"]["failed"] = 1
        with self.assertRaises(ValueError):
            self.g.Contract(self.p, bad)

    def test_public_pass_stops_until_an_independent_approval_then_four_distinct_runs(self):
        g = self.g
        with self.assertRaises(ValueError):
            g.approve(self.c, self.job, self.src, "independent")
        self.execute("public")
        self.assertEqual(self.job["status"], "passed")
        self.assertEqual(self.calls, [PUBLIC, PUBLIC])
        with self.assertRaises(ValueError):
            g.verified(self.c, self.job, self.src)
        self.execute("independent")
        self.assertEqual(self.calls, [PUBLIC, PUBLIC, HELD, HELD])
        self.assertEqual(self.job["status"], "verified")
        seal = g.verified(self.c, self.job, self.src)
        self.assertEqual(len(seal), 64)
        with self.assertRaises(ValueError):
            g.approve(self.c, self.job, self.src, "independent")
        for field in ("binding", "contract", "id", "revision"):
            with self.assertRaises(ValueError):
                g.verified(self.c, dict(self.job, **{field: "a" * 64}), self.src)
        with self.assertRaises(ValueError):
            g.verified(self.c, self.job, {"calc.py": b"pass"})
        for section in ("public", "independent"):
            job = deepcopy(self.job)
            del job["checks"][section]["approval"]
            with self.assertRaises((ValueError, KeyError)):
                g.verified(self.c, job, self.src)

    def test_a_near_miss_like_e07_is_blocked_after_a_public_pass(self):
        self.execute("public")
        self.execute("independent", [3])
        self.assertEqual(self.job["status"], "independent_failed")
        self.assertEqual(self.job["checks"]["independent"]["after"]["failed_indices"], [3])
        with self.assertRaises(ValueError):
            self.g.verified(self.c, self.job, self.src)
        with self.assertRaises(ValueError):
            self.g.approve(self.c, self.job, self.src, "public")

    def test_drift_skip_replayed_or_missing_run_cannot_reach_verified(self):
        self.execute("public")
        for kind in ("shift", "lost_subtest", "skip", "missing", "reused", "changed", "revoked"):
            job = deepcopy(self.job)
            self.g.approve(self.c, job, self.src, "independent")
            first = run(self.p, self.p.parent, HELD)
            candidate = run(
                self.p,
                self.p.parent | self.src,
                HELD,
                nodes=NODES[::-1] if kind == "shift" else NODES,
            )
            if kind == "skip":
                candidate["skipped"] = 1
            if kind == "lost_subtest":
                candidate["nodes"][0]["sub"] = [fingerprint("drift")]
            if kind == "missing":
                del candidate["nodes"]
            if kind == "reused":
                candidate["run"] = job["checks"]["public"]["before"]["run"]
            if kind == "changed":
                candidate["source"] = "0" * 64
            if kind == "revoked":
                job["checks"]["independent"]["approval"] = "stale"
            with (
                self.subTest(kind=kind),
                patch.object(n, "run", side_effect=[first, candidate]),
                self.assertRaises((ValueError, KeyError)),
            ):
                self.g.perform(self.c, job, self.src, "independent", lambda: None)
            self.assertNotEqual(job["status"], "verified")

    def test_public_failure_only_provides_the_reviewed_test_evidence(self):
        self.execute("public", [0])
        self.assertEqual(self.job["status"], "failed")
        info = self.g.inspect(self.c, self.job, self.src, "public")
        self.assertEqual(info["after"]["failed_indices"], [0])
        self.assertNotIn("private", json.dumps(info))
        with self.assertRaises(ValueError):
            self.g.approve(self.c, self.job, self.src, "independent")

    def test_first_failing_item_can_be_reserved_without_disclosing_other_cases(self):
        import io
        from contextlib import redirect_stdout
        from scripts import aetheros_delivery as cli

        target = self.path.parent / "trial.aetheros-check.json"
        args = [
            "prepare",
            "--repository",
            self.specs[0],
            "--test-revision",
            self.p.description["revision"],
            "--suite",
            "tests/test_units.py",
            "--output",
            str(target),
        ]
        with patch.object(
            n, "run", side_effect=lambda p, s, k: run(p, s, k, [0, 3] if s == p.parent else [])
        ) as worker:
            with redirect_stdout(io.StringIO()) as out:
                self.assertEqual(cli.main(args), 0)
            response = json.loads(out.getvalue())
            self.assertEqual(response["public"], 1)
            self.assertEqual(response["independent"], 3)
            self.assertEqual(response["independent_failures"], 1)
            self.assertEqual(json.loads(target.read_text())["public"], [0])
            self.assertNotIn("private", out.getvalue())
            with redirect_stdout(io.StringIO()):
                self.assertNotEqual(cli.main(args), 0)
            self.assertEqual(worker.call_count, 2)
