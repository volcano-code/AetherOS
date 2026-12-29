"""Independent preview study. No local model, actual submissions or Docker required."""

from contextlib import redirect_stdout
from copy import deepcopy
from io import StringIO
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch

from scripts import aetheros_causal_direct as trial
from scripts import aetheros_causal_contract as contract
from scripts import aetheros_causal_direct_score as score


class Registration(TestCase):
    def test_original_user_format_and_alternating_order(self):
        data, plan = trial.inputs()
        self.assertEqual(set(plan["tasks"]), {f"F{i:02}" for i in range(1, 7)})
        for i, k in enumerate(plan["tasks"]):
            self.assertEqual(plan["order"][k], list(trial.MODES)[:: (-1 if i % 2 else 1)])
            self.assertEqual(data["tickets"][k]["adapter"], "return ENTRY(*x)")
            self.assertTrue(
                all(
                    set(row) == {"args", "actual", "expected"}
                    for row in trial.read(trial.ticket_path(k))["examples"]
                )
            )

    def test_order_of_dictionary_arguments_is_bound(self):
        row = trial.read(trial.ticket_path("F05"))
        ordered = row["examples"][0]["args"][-1]
        self.assertNotEqual(list(ordered), sorted(ordered))
        with TemporaryDirectory() as folder:
            path = Path(folder) / "case.json"
            path.write_text(json.dumps(row, sort_keys=True))
            self.assertEqual(trial.fingerprint(row), trial.fingerprint(trial.read(path)))
            with self.assertRaises(ValueError):
                trial.load_ticket(path, trial.read(trial.EV / "public.json")["tasks"]["F05"])

    def test_registered_output_is_not_permitted_to_be_a_custom_driver(self):
        data = trial.read(trial.ticket_path("F01"))
        data["driver"] = "return ENTRY(*x)"
        with self.assertRaises(ValueError):
            trial.preview.parse(data)


class Lifecycle(TestCase):
    def setUp(self):
        self.folder = Path(self.enterContext(TemporaryDirectory()))
        self.enterContext(redirect_stdout(StringIO()))
        self.run = self.enterContext(
            patch.object(trial.preview, "run", side_effect=RuntimeError("private detail"))
        )

    def test_no_retry_after_failure(self):
        for _ in range(2):
            value = trial.submit(self.folder, "F01", "rules", "test", "registration")
            self.assertEqual(value, dict(key="F01-rules", error="RuntimeError"))
        self.run.assert_called_once()
        self.assertIn("--rules-only", self.run.call_args.args[0])
        self.assertIn("--refine", self.run.call_args.args[0])
        with self.assertRaises(ValueError):
            trial.submit(self.folder, "F01", "rules", "test", "new")

    def test_abandoned_slot_consumes_budget(self):
        trial.prior.resume(self.folder, "F02-adaptive", "pin")
        row = trial.submit(self.folder, "F02", "adaptive", "test", "pin")
        self.assertEqual(row["error"], "Interrupted")
        self.run.assert_not_called()

    def test_error_does_not_skip_remaining_positions(self):
        data, plan = trial.inputs()
        with patch.object(trial, "EV", self.folder):
            trial.generate(
                data, plan, {v["repo"]: Path("test") for v in data["tickets"].values()}, self.folder
            )
        batch = trial.read(self.folder / "frozen.json")
        self.assertEqual(self.run.call_count, 12)
        trial.validate(plan, batch)
        first = batch["records"]["F01"]
        first["arms"] = dict(reversed(first["arms"].items()))
        batch["seal"] = trial.fingerprint(batch["records"])
        with self.assertRaises(ValueError):
            trial.validate(plan, batch)


class PackageChecks(TestCase):
    def test_must_import_a_real_module_and_use_plain_calls(self):
        t = dict(path="src/pkg/tool.py", symbol="test", qualified="test")
        c = dict(driver="return ENTRY(*x)", rows=[["x"]], after=[["value", "y"]])
        harness = contract.harness(t, c)
        self.assertIn(b"pkg.tool", harness)
        self.assertIn(b"package.__file__", harness)
        for file in ("../pkg/tool.py", "/tool.py", "pkg/a-b.py", "bad\nname"):
            with self.assertRaises(ValueError):
                contract.harness(dict(t, path=file), c)
        with self.assertRaises(ValueError):
            contract.harness(t, dict(c, driver="return ENTRY(1)"))
        with self.assertRaises(ValueError):
            contract.harness(dict(t, qualified="Foo.test"), c)

    def test_missing_pinned_legacy_dependency_aborts(self):
        with TemporaryDirectory() as folder, patch.dict("os.environ", AETHEROS_DISTUTILS=folder):
            self.assertEqual(contract.dependencies(b"import os\n"), {})
            with self.assertRaises(ValueError):
                contract.dependencies(b"import distutils.util\n")

    def test_refresh_checks_outcomes_but_not_run_times(self):
        base = dict(
            packages=dict(F01=dict(runs=dict(rules=dict(duration_ms=10, run="a", failed=0))))
        )
        new = deepcopy(base)
        run = new["packages"]["F01"]["runs"]["rules"]
        run.update(duration_ms=11, run="b")
        score.compare_runs(base, new)
        run["failed"] = 1
        with self.assertRaises(ValueError):
            score.compare_runs(base, new)


def submitted(status):
    rows = [
        dict(executed=status == "failed", status=status, origin="written"),
        dict(executed=True, status="public_pass", origin="rule"),
    ]
    return dict(
        evidence=dict(attempts=rows, location=dict(choice=0)),
        patch="change",
        summary=dict(
            origin="rule",
            refinement="boundary",
            interventions=0,
            requests=1,
            tokens=20,
            elapsed_ms=100,
            candidate_executions=sum(r["executed"] for r in rows),
            errors=[],
        ),
    )


class Metrics(TestCase):
    def test_first_public_pass_still_needs_package_evidence(self):
        row = submitted("failed")
        for located, failed, status in (
            (False, None, "wrong_location"),
            (True, [0, 5], "public_mismatch"),
            (True, [5], "held_failure"),
        ):
            result = score.classify(row, located, failed)
            self.assertEqual(result["status"], status)
            self.assertFalse(result["recovered"])
        with self.assertRaises(ValueError):
            score.classify(row, True, None)

    def test_count_recoveries_only_after_a_real_failed_edit(self):
        rows = [score.classify(submitted(first), True, []) for first in ("failed", "rejected")]
        rows.append(score.classify({"error": "Interrupted"}, False, None))
        counts = score.totals(rows)
        self.assertEqual((counts["tasks"], counts["interrupted"], counts["passed"]), (3, 1, 2))
        self.assertEqual((counts["rule"], counts["written"], counts["recovered"]), (2, 0, 1))
        self.assertEqual(counts["measured"]["tokens"], 40)


class DirectView(TestCase):
    def test_payload_and_diff_are_inert(self):
        from scripts import aetheros_causal_tickets as page

        payload = "</pre><script>doSomething()</script>"
        self.assertNotIn("<script>", page.value([payload]))
        self.assertNotIn("<script>", page.diff("+" + payload))
        entry = dict(arms={m: dict(error="Interrupted") for m in page.MODES})
        stats = dict(inputs=1, arms={m: dict(status="interrupted") for m in page.MODES})
        ctrl = dict(
            issue=payload, rows=[[payload]], before=[["value", payload]], after=[["value", "clean"]]
        )
        t = dict(
            path=payload,
            symbol=payload,
            repo="demo/repo",
            lines=[4],
            parent="0" * 40,
            fixed="1" * 40,
        )
        html = page.ticket("F01", t, ctrl, entry, stats, {m: "no_submission" for m in page.MODES})
        self.assertNotIn("<script>", html)
        self.assertIn("&lt;script&gt;", html)
        self.assertIn("中断", html)


class Reconstruct(TestCase):
    def test_identical_cli_and_replay_do_not_invoke_the_model(self):
        from test_21_vectors import Encoder, snapshot
        from test_r53_agent import out

        local = trial.preview
        repo = snapshot({"pkg/orders.py": "def add(x, y):\n    return x - y\n"})
        folder = Path(self.enterContext(TemporaryDirectory()))
        (folder / "tickets").mkdir()
        raw = dict(
            issue="add the order quantities, including returns",
            examples=[
                dict(args=[x, y], actual=x - y, expected=x + y)
                for x, y in ((1, 1), (2, 2), (1, -1), (1, 0))
            ],
        )
        path = folder / "tickets/F01.json"
        path.write_text(json.dumps(raw))
        item = trial.load_ticket(
            path, dict(repo=repo.name, parent=repo.revision, sha256=trial.digest(path.read_bytes()))
        )
        vectors = trial.prior.vector_index.VectorIndex(encode=Encoder())
        self.enterContext(redirect_stdout(StringIO()))
        self.enterContext(patch.object(trial, "EV", folder))
        self.enterContext(patch.object(local.Repository, "open", return_value=repo))
        self.enterContext(
            patch.object(trial.prior.vector_index, "VectorIndex", return_value=vectors)
        )
        model = self.enterContext(
            patch.object(trial.prior.long_agent, "transport", side_effect=AssertionError)
        )

        def observe(program, driver, inputs):
            self.assertEqual(inputs, item["inputs"])
            return out(*[x + y if "x + y" in program else x - y for x, y in inputs])

        trace = self.enterContext(
            patch.object(local.execution_context, "spectrum", side_effect=observe)
        )
        project = folder / "project"
        project.mkdir()
        slot = trial.submit(folder, "F01", "rules", trial.source(project, item), "sealed")
        self.assertNotIn("error", slot)
        self.assertEqual(slot["summary"]["status"], "review")
        score.check_slot("F01", "rules", item, slot)
        data = dict(tickets={"F01": item})
        batch = dict(records={"F01": dict(arms={"rules": slot})})
        trace.reset_mock()
        delta = score.reconstruct(data, batch, {repo.name: project}, False, None)
        trace.assert_not_called()
        model.assert_not_called()
        self.assertIn(b"x + y", delta["F01", "rules"]["pkg/orders.py"])
        slot["summary"]["tokens"] = 900
        with self.assertRaises(ValueError):
            score.check_slot("F01", "rules", item, slot)


class SealedEvidence(TestCase):
    @classmethod
    def setUpClass(cls):
        cls.data, cls.plan, cls.batch = score.sealed()
        cls.answer = trial.read(score.EV / "controls.json")
        cls.raw = trial.read(score.EV / "receipts.json")

    def test_committed_inputs_separate_success_and_native_coverage(self):
        results = score.report(self.data, self.plan, self.batch, self.answer, self.raw)
        self.assertEqual(results, trial.read(score.EV / "report.json"))
        self.assertEqual(results["adaptive_only"], ["F01"])
        self.assertEqual(results["totals"]["adaptive"]["recovered"], 0)
        self.assertEqual(results["upstream"]["tasks"]["F01"]["adaptive"], "dependency_missing")
        self.assertEqual(results["totals"]["rules"]["measured"]["requests"], 0)

    def test_discarding_a_failure_or_admitting_the_parent_as_a_patch_fails(self):
        for field in ("parent", "adaptive"):
            raw = deepcopy(self.raw)
            bundle = raw["packages"]["F01"]
            if field == "parent":
                parent = bundle["runs"]["parent"]
                parent["failed_indices"].pop()
                parent["failed"] -= 1
            else:
                bundle["sources"]["adaptive"] = bundle["sources"]["parent"]
                bundle["runs"]["adaptive"]["source"] = bundle["sources"]["parent"]
            with self.assertRaises(ValueError):
                score.report(self.data, self.plan, self.batch, self.answer, raw)

    def test_unseen_rows_are_bound_to_the_registered_answer_set(self):
        tampered = deepcopy(self.answer)
        tampered["controls"]["F02"]["rows"][-1] = ["ZZ", "example"]
        with self.assertRaises(ValueError):
            score.labels(self.data, self.plan, tampered)

    def test_cannot_claim_a_public_pass_after_modifying_the_patch(self):
        batch = deepcopy(self.batch)
        item = batch["records"]["F01"]["arms"]["adaptive"]
        item["patch"] += "\n"
        batch["seal"] = trial.fingerprint(batch["records"])
        with self.assertRaises(ValueError):
            trial.validate(self.plan, batch)

    def test_supplement_never_overwrites_the_original_outcome(self):
        from scripts import aetheros_causal_tag_tests as extra

        record = trial.read(extra.FILE)
        self.assertEqual(extra.check(record), "passed")
        group = next(iter(record["groups"].values()))
        group["adaptive"]["source"] = "0" * 64
        with self.assertRaises(ValueError):
            extra.check(record)
