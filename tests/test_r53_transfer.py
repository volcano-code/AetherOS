"""Extension invariants exercised on already disclosed evidence, never fresh labels."""

from copy import deepcopy
import unittest

from aetheros.history import causal_transfer as study


def completed():
    record = study.read(study.base.EV / "sequence.json")
    old = study.read(study.base.EV / "frozen.json")["records"]["F08"]
    public = study.read(study.base.EV / "public.json")["tickets"]["F08"]
    old["extra"] = {
        "adaptive_plus": dict(
            prefix=record["baseline"],
            session=None,
            diagnosis=record["diagnosis"],
            row=record["attempt"],
            calls=record["calls"],
            program="1" * 64,
            modules={"module.py": "2" * 64},
        )
    }
    return old, public


class AdditionalSlot(unittest.TestCase):
    def result(self, row, item):
        return study._followed(row, item, "adaptive_plus", set())

    def test_inherit_once_credit_the_correct_author(self):
        entry, item = completed()
        projected = self.result(entry, item)
        self.assertEqual(len(entry["arms"]["adaptive"]["attempts"]), 3)
        self.assertEqual(len(projected["attempts"]), 4)
        metrics = study.score.case(projected, "passed")
        self.assertEqual(metrics["origin"], "rule")
        self.assertEqual(metrics["requests"], 3)
        self.assertFalse(metrics["corrected_hidden"])
        self.assertEqual(metrics["executions"], 1)

    def test_edited_history_invented_receipt_and_double_spend(self):
        entry, item = completed()
        for key in (
            "status",
            "prefix",
            "calls",
            "feedback",
            "observed",
            "program",
            "route",
            "session",
            "repeat",
            "prior_success",
            "miss",
        ):
            row = deepcopy(entry)
            more = row["extra"]["adaptive_plus"]
            if key == "prefix":
                more[key] = "a" * 64
            elif key == "status":
                more["row"][key] = "failed"
            elif key == "calls":
                more[key] *= 2
            elif key == "feedback":
                more["row"][key]["repaired"] = []
            elif key == "observed":
                more["row"][key] = []
            elif key == "program":
                more[key] = None
            elif key == "route":
                more["row"][key] = {}
            elif key == "session":
                more[key] = {"exited": True}
            else:
                arm = row["arms"]["adaptive"]
                if key == "repeat":
                    arm["attempts"][0]["syntax"] = more["row"]["syntax"]
                elif key == "prior_success":
                    arm["program"] = "1" * 64
                else:
                    row["editable"] = False
                more["prefix"] = study.fingerprint(arm)
            with self.subTest(key=key), self.assertRaises(ValueError):
                self.result(row, item)

    def test_no_addition_after_prior_success(self):
        entry, item = completed()
        arm = entry["arms"]["adaptive"]
        arm.update(program="3" * 64, modules={"case.py": "4" * 64})
        zero = dict(
            prefix=study.fingerprint(arm),
            session=None,
            diagnosis=None,
            row=None,
            calls=[],
            program=None,
            modules=None,
        )
        entry["extra"]["adaptive_plus"] = zero
        self.assertEqual(self.result(entry, item), arm)
        zero["diagnosis"] = dict(probes=[])
        with self.assertRaises(ValueError):
            self.result(entry, item)

    def test_pre_freeze_rejected_model_trials_have_no_submission(self):
        records = study.read(study.base.EV / "operands.json")
        self.assertEqual(
            study.fingerprint(records),
            "3deeb0c3383995aee70c62cba8f55320ea9949dc4e98a1ab2e480a721318c3e2",
        )
        old = study.read(study.base.EV / "frozen.json")["records"]
        public = study.read(study.base.EV / "public.json")["tickets"]
        sessions = set()
        for k, extra in records.items():
            record = dict(old[k], extra={"adaptive_plus": extra})
            self.assertIsNone(
                study._followed(record, public[k], "adaptive_plus", sessions)["program"]
            )
        self.assertEqual(len(sessions), 3)

    def test_require_a_new_ticket_set(self):
        data = study.read(study.base.EV / "public.json")
        for replacement in (False, True):
            if replacement:
                data["commitment"] = "4" * 64
            with self.assertRaises(ValueError):
                study.register(data)
