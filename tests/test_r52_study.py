"""Accounting tests. Locations, turns, candidates and accepted repairs have different units."""

from copy import deepcopy
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from aetheros.history import reliable_study as study, reliable_score as score
from aetheros.history.admit_runner import fingerprint


class Accounting(unittest.TestCase):
    def test_two_arms_alternate_and_share_inputs_without_scores(self):
        public, _ = study.base.inputs()
        copy = deepcopy(public)
        with self.assertRaises(ValueError):
            study.register(copy, "blind")
        for i, t in enumerate(copy["tickets"].values(), 1):
            t.update(parent=f"{i:040x}", issue="A fresh regression " + str(i))
        copy["commitment"] = "a" * 64
        registration = study.register(copy, "blind")
        self.assertEqual(registration["order"]["F01"], ["baseline", "reliable"])
        self.assertEqual(registration["order"]["F02"], ["reliable", "baseline"])
        self.assertNotIn("controls", registration)
        for field in ("symbol", "fixed", "hidden", "path", "mutant"):
            with self.subTest(field=field), self.assertRaises(ValueError):
                ticket = deepcopy(copy)
                ticket["tickets"]["F01"][field] = "no"
                study.register(ticket, "blind")
        self.assertEqual(
            set(sum(study.register(public, "dev")["order"].values(), [])), {"reliable"}
        )

    def test_started_slot_does_not_silently_retry(self):
        with TemporaryDirectory() as tmp:
            folder = Path(tmp)
            self.assertIsNone(study.resume(folder, "F01", "sample"))
            with self.assertRaises(FileExistsError):
                study.resume(folder, "F01", "sample")
            row = dict(key="F01")
            study.finish(folder, "F01", row)
            self.assertEqual(study.resume(folder, "F01", "sample"), row)
            with self.assertRaises(ValueError):
                study.resume(folder, "F01", "another")
            (folder / "F01.json").write_text('{"key":"F02"}')
            with self.assertRaises(ValueError):
                study.resume(folder, "F01", "sample")

    def test_tamper_evident_trace_includes_inputs_program_and_driver(self):
        probe = study.Witness(lambda *_: [dict(events=[[1, "line", ""]], value=["value", 3])])
        expected = probe("code", "driver", [[1]])
        record = probe.close()
        replay = study.Witness(None, record)
        self.assertEqual(replay("code", "driver", [[1]]), expected)
        self.assertEqual(replay.close(), record)
        with self.assertRaises(ValueError):
            study.Witness(None, record)("different", "driver", [[1]])
        with self.assertRaises(ValueError):
            study.Witness(None, record).close()
        with self.assertRaises(ValueError):
            study.Witness(None, [])("different", "driver", [])
        with self.assertRaises(ValueError):
            study.Witness(lambda *_: None, record)("code", "driver", [[1]])

    def test_all_model_requests_in_denominator_and_at_most_one_execution_each(self):
        turn = dict(
            usage=dict(total_tokens=25, prompt_tokens=20, completion_tokens=5), elapsed_ms=100
        )
        invalid = dict(
            turn=turn, executed=False, error="invalid_reply", candidates=[], status="rejected"
        )
        failed = dict(
            turn=turn,
            executed=True,
            error="wrong_result",
            status="failed",
            selected="fix",
            candidates=[dict(role="fix", error=None), dict(role="revision", error="duplicate_ast")],
            feedback=dict(repaired=[], regressed=[]),
        )
        passed = dict(
            turn=turn,
            executed=True,
            error=None,
            status="public_pass",
            selected="revision",
            candidates=[dict(role="fix", error=None), dict(role="revision", error=None)],
            feedback=dict(repaired=[0], regressed=[]),
        )
        rows = {"new": [invalid, failed, passed], "none": [], "failed": [invalid]}
        result = score.metrics(
            rows, {"new": "hidden_failed", "none": "no_location", "failed": "rejected"}
        )
        for key, value in dict(
            tasks=3,
            requests=4,
            executions=2,
            coverage=1,
            public=1,
            independent=0,
            proposals=4,
            eligible=3,
            executed_after_rejection=1,
            corrected_after_execution=1,
            tokens=100,
            model_ms=400,
            execution_rate=0.5,
        ).items():
            self.assertEqual(result[key], value, key)

    def test_seal_binds_the_whole_batch(self):
        plan = dict(tasks=["F01"])
        records = {"F01": dict(key="F01")}
        batch = dict(registration=fingerprint(plan), records=records, seal=fingerprint(records))
        study.check_seal(plan, batch)
        for bad in (
            dict(batch, seal="0" * 64),
            dict(batch, records={}),
            dict(batch, registration="f" * 64),
        ):
            with self.assertRaises(ValueError):
                study.check_seal(plan, bad)
