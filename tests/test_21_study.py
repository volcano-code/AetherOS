"""Development-only ablations. Carry the serving decision all the way to the report."""

from copy import deepcopy
import json
from unittest import TestCase
from unittest.mock import patch

from test_21_location import BAD, GOOD, DUPLICATES, trace
from test_21_vectors import Encoder, snapshot

from aetheros.history.admit_runner import fingerprint
from aetheros.workbench import autopilot, evidence_search, resolution
from aetheros.workbench.vector_index import VectorIndex


class Study(TestCase):
    def setUp(self):
        from aetheros.history import twentyone as study

        self.study = study
        self.repo = snapshot(DUPLICATES)
        self.ticket = autopilot.from_json("parse drops a unit", [BAD])
        self.index = VectorIndex(Encoder())

    def record(self):
        return self.study.measure(self.repo, self.ticket, self.index, trace)

    def test_registration_binds_the_existing_development_cohort_and_new_paths(self):
        plan = self.study.register()
        self.assertEqual(plan["tasks"], [f"E{n:02d}" for n in range(1, 13)])
        self.assertEqual(plan["public"], 33)
        self.assertEqual(plan["max_probes"], 8)
        self.assertEqual(plan["routes"], list(evidence_search.ROUTES))
        self.assertEqual(plan["generation_calls"], 0)
        for key in ("vector_index", "resolution", "evidence_search"):
            self.assertIn("aetheros/workbench/" + key + ".py", plan["sources"])
        self.study.validate(plan)
        plan["max_probes"] = 9
        with self.assertRaises(ValueError):
            self.study.validate(plan)

    def test_only_public_inputs_and_the_production_locator_are_used(self):
        calls = []

        def tracer(text, driver, rows):
            calls.append(fingerprint([text, driver, rows]))
            self.assertEqual(rows, [[2]])
            return trace(text, driver, rows)

        with patch.object(resolution, "locate", wraps=resolution.locate) as locate:
            row = self.study.measure(self.repo, self.ticket, self.index, tracer)
        self.assertEqual(locate.call_count, 1)
        self.assertEqual(len(calls), 2)
        self.assertEqual(calls, [p["key"] for p in row["stream"]])
        self.assertNotIn("target", row)
        self.assertNotIn("return x", json.dumps(row))
        self.assertNotIn("def parse", json.dumps(row))
        self.assertEqual(set(row["arms"]), set(evidence_search.ROUTES))
        for arm in row["arms"].values():
            self.assertEqual(arm["reason"], "ambiguous")
            self.assertIsNone(arm["selected"])
            self.assertEqual(len(arm["probes"]), 2)
            self.assertEqual(len(arm["calls"]), 2)
        point = resolution.locate(self.repo, self.ticket, self.index, trace)
        self.assertEqual(row["serving"], fingerprint(point["probes"]))
        self.assertEqual(self.study.replay_case(self.repo, self.ticket, row), 2)

    def test_replay_rejects_missing_unused_mutated_or_wrongly_bound_receipts(self):
        row = self.record()
        for change in (
            lambda d: d["stream"].pop(),
            lambda d: d["stream"].append(d["stream"][0]),
            lambda d: d["stream"][0].update(key="0" * 64),
            lambda d: d["stream"][0]["result"][0].update(value=["value", 300]),
            lambda d: d["arms"]["full"].update(reason="observed", selected=1),
            lambda d: d["arms"]["full"]["top"].reverse(),
            lambda d: d["index"].update(documents="1" * 64),
            lambda d: d["index"].update(query="2" * 64),
            lambda d: d["index"].update(hits=99),
            lambda d: d["timing"].update(index_ms=-7),
            lambda d: d["arms"].pop("merged"),
        ):
            bad = deepcopy(row)
            change(bad)
            with self.assertRaises(ValueError):
                self.study.replay_case(self.repo, self.ticket, bad)
        with self.assertRaises(ValueError):
            self.study.replay_case(snapshot(DUPLICATES, rev="e"), self.ticket, row)
        with self.assertRaises(ValueError):
            self.study.replay_case(
                self.repo, autopilot.from_json(self.ticket.issue, [BAD, GOOD]), row
            )

    def test_no_trace_cannot_win_and_first_hit_does_not_count_as_disambiguated(self):
        from aetheros.history import twentyone_review as review

        row = self.record()
        arm = row["arms"]["full"]
        first = arm["top"][0]
        result = review.assess(arm, first)
        self.assertTrue(result["first_correct"])
        self.assertFalse(result["correct"])
        self.assertEqual(result["stop"], "ambiguous")
        self.assertEqual(result["probe_rank"], 1)
        missing = self.study.measure(self.repo, self.ticket, self.index, lambda *args: None)
        result = review.assess(missing["arms"]["full"], first)
        self.assertFalse(result["correct"])
        self.assertFalse(result["first_correct"])
        self.assertIsNone(result["observed_rank"])
        self.assertEqual(result["executions"], 2)
        self.assertEqual(result["stop"], "not_located")

    def test_valid_supplement_moves_correct_decision_without_moving_rank(self):
        from aetheros.history import twentyone_review as review

        limited = self.record()
        new = self.study.measure(
            self.repo, autopilot.from_json(self.ticket.issue, [BAD, GOOD]), self.index, trace
        )
        arm = new["arms"]["full"]
        self.assertEqual(arm["top"], limited["arms"]["full"]["top"])
        self.assertEqual(arm["selected"], 1)
        self.assertTrue(review.assess(arm, 1)["correct"])
        self.assertFalse(review.assess(arm, 0)["correct"])
        for field, value in [
            ("top", [0, 0]),
            ("top", [0] * 9),
            ("selected", 0),
            ("selected", True),
            ("reason", "ambiguous"),
        ]:
            with self.assertRaises(ValueError):
                review.assess(dict(arm, **{field: value}), 1)

    def test_incomplete_arm_or_receipt_invalidates_the_batch(self):
        plan = self.study.register()
        with self.assertRaises(ValueError):
            self.study.seal(plan, {"E01": self.record()})

    def test_full_selection_at_position_zero_is_a_hit_not_a_stop(self):
        from aetheros.history import twentyone_review as review

        row = self.record()
        arm = dict(row["arms"]["full"], reason="qualified", selected=0)
        self.assertTrue(review.assess(arm, 0)["correct"])
        fake_target = dict(arm, selected=9)
        with self.assertRaises(ValueError):
            review.assess(fake_target, 9)

    def test_metric_denominators_first_hit_and_latency_are_separate(self):
        from aetheros.history import twentyone_review as review

        arm = self.record()["arms"]["full"]
        observed = review.assess(dict(arm, selected=0, reason="caller"), 0)
        tie = review.assess(arm, 0)
        result = review.aggregate(
            [dict(i, rank_us=40, probe_ms=3, encoder_ms=10) for i in [observed, tie]]
        )
        self.assertEqual(result["tasks"], 2)
        self.assertEqual(result["top8"], 2)
        self.assertEqual(result["correct"], 1)
        self.assertEqual(result["first_correct"], 2)
        self.assertEqual(result["ambiguous"], 1)
        self.assertEqual(result["executions"], 4)
        self.assertEqual(result["probe_ms"], 6)
        self.assertEqual(result["rank_us"], 80)
        self.assertEqual(result["encoder_ms"], 20)

    def test_archived_baseline_is_recounted_without_reading_a_repository(self):
        from aetheros.history import twentyone_review as review

        legacy = review.archived()
        self.assertEqual(len(legacy), 12)
        self.assertEqual(sum(x["correct"] for x in legacy.values()), 10)
        self.assertFalse(legacy["E02"]["correct"])
        self.assertTrue(legacy["E02"]["recalled"])
        self.assertFalse(legacy["E08"]["recalled"])
        self.assertIsNone(legacy["E08"]["probe_ms"])

    def test_corrupt_cache_and_changed_execution_are_not_stable(self):
        row = self.record()
        self.assertEqual(self.study.stable(row), self.study.stable(dict(row, timing={})))
        self.assertNotEqual(self.study.stable(row), self.study.stable(dict(row, stream=[])))
        self.assertNotEqual(self.study.stable(row), self.study.stable(dict(row, index={})))


class StudyCommands(TestCase):
    def test_freeze_creates_one_immutable_output_in_a_new_folder(self):
        from pathlib import Path
        from tempfile import TemporaryDirectory
        from scripts import aetheros_twentyone as cli

        with TemporaryDirectory() as tmp:
            folder = Path(tmp) / "fresh"
            args = ["freeze", "--directory", str(folder)]
            result = cli.main(args)
            path = folder / "plan.json"
            self.assertEqual(result["plan"], fingerprint(json.loads(path.read_bytes())))
            self.assertFalse((folder / "frozen.json").exists())
            with self.assertRaises((FileExistsError, ValueError)):
                cli.main(args)

    def test_score_refuses_to_grade_a_missing_batch(self):
        from pathlib import Path
        from tempfile import TemporaryDirectory
        from scripts import aetheros_twentyone as cli

        with TemporaryDirectory() as tmp:
            folder = Path(tmp) / "fresh"
            cli.main(["freeze", "--directory", str(folder)])
            with self.assertRaises(FileNotFoundError):
                cli.main(["score", "--directory", str(folder), "--roots", "a", "b", "c", "d"])
            self.assertFalse((folder / "report.json").exists())


class ReferenceTimings(TestCase):
    def test_only_wall_times_can_change_in_a_repeated_reference_lookup(self):
        from aetheros.workbench import execution_context as old, repair_rules
        from aetheros.history import twentyone as study

        repo = snapshot(DUPLICATES)
        ticket = autopilot.from_json("parse drops a unit", [BAD])
        location = old.locate(repo, ticket, repair_rules.lexical, trace)
        location["search"]["encoder"]["encode_ms"] = 592
        info = study.reference_case(repo, ticket, location, repair_rules.lexical, trace)
        self.assertEqual(info["calls"], 1)
        self.assertGreaterEqual(info["elapsed_ms"], info["probe_ms"] + info["index_ms"])
        self.assertEqual(info["decision"], study.reference_id(location))
        changed = deepcopy(location)
        changed["choice"] = 1
        with self.assertRaises(ValueError):
            study.reference_case(repo, ticket, changed, repair_rules.lexical, trace)

    def test_seal_binds_every_expected_public_input(self):
        from aetheros.history import twentyone as study

        plan = study.register()
        self.assertEqual(set(plan["tickets"]), set(plan["tasks"]))
        self.assertEqual(len(set(plan["tickets"].values())), 12)
        plan["tickets"]["E01"] = plan["tickets"]["E02"]
        with self.assertRaises(ValueError):
            study.validate(plan)


class PublishedStudy(TestCase):
    def test_registration_seal_and_derived_report_are_checked_separately(self):
        from aetheros.history import twentyone as study, twentyone_review as review

        plan = study.load(study.EV / "plan.json")
        batch = study.load(study.EV / "frozen.json")
        report = study.load(study.EV / "report.json")
        study.validate(plan)
        study.validate_seal(plan, batch)
        with self.assertRaisesRegex(ValueError, "registration drift"):
            study.validate(dict(plan, tasks=plan["tasks"][::-1]))
        with self.assertRaisesRegex(ValueError, "reordered"):
            study.validate_seal(plan, dict(batch, records=dict(reversed(batch["records"].items()))))
        switched = deepcopy(batch)
        switched["records"]["E02"]["arms"]["full"]["reason"] = "qualified"
        with self.assertRaisesRegex(ValueError, "seal changed"):
            study.validate_seal(plan, switched)
        guessed = deepcopy(report)
        guessed["metrics"]["full"]["correct"] += 1
        with self.assertRaisesRegex(ValueError, "reported metrics changed"):
            review.check(plan, batch, guessed)
        self.assertEqual(review.check(plan, batch, report)["batch"], fingerprint(batch))

    def test_retimed_baseline_must_represent_the_same_decision_and_number_of_calls(self):
        from aetheros.history import twentyone as study

        plan = study.load(study.EV / "plan.json")
        reference = study.load(study.EV / "reference.json")
        expected = study.check_reference(plan, reference)
        self.assertEqual(expected["calls"], sum(r["calls"] for r in reference["rows"].values()))
        for key in ("decision", "calls", "elapsed_ms"):
            with self.subTest(key=key):
                bad = deepcopy(reference)
                bad["rows"]["E08"][key] = -1
                with self.assertRaisesRegex(ValueError, "reference timing"):
                    study.check_reference(plan, bad)
