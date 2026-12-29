"""An interrupted slot is neither a zero-turn model response nor a third attempt."""

from copy import deepcopy
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from aetheros.history import reliable_dev as dev


class Interruption(unittest.TestCase):
    def test_require_real_prior_claim_and_forbid_any_replacement(self):
        with TemporaryDirectory() as directory:
            path = Path(directory)
            reg = "x" * 64
            loss = dict(interrupted="F12", registration=reg, verified_prefix={})
            with self.assertRaises(FileNotFoundError):
                dev._existing(path, loss)
            (path / "F12.started").write_text(reg)
            self.assertEqual(dev._existing(path, loss), {})
            for ext in [".json", ".sealed"]:
                p = path / ("F12" + ext)
                p.write_text("{}")
                with self.assertRaises(ValueError):
                    dev._existing(path, loss)
                p.unlink()
            with self.assertRaises(FileExistsError):
                dev.study.resume(path, "F12", reg)

    def test_both_extremes_for_unknown_execution_count(self):
        self.assertEqual(dev.bounds(2, 7, 3), [0.2, 0.5])
        for bad in [[-1, 3, 3], [3, 2, 3], [0, 0, 0]]:
            with self.assertRaises(ValueError):
                dev.bounds(*bad)

    def test_only_dev_incident_and_suffix(self):
        _, plan, _, loss = dev.inputs()
        self.assertEqual(plan["scope"], "dev")
        self.assertEqual(loss["remaining"], [f"F{n}" for n in range(13, 25)])
        self.assertEqual(len(loss["verified_prefix"]), 11)
        self.assertEqual(loss["interrupted"], "F12")
        self.assertEqual(loss["request_range"], [2, 3])
        with patch.object(dev, "read", side_effect=[plan, dict(loss, interrupted="F04")]):
            with self.assertRaises(ValueError):
                dev.inputs()

    def test_forged_keys_and_partial_records_fail_even_after_resealing(self):
        batch = dict(incident=dev.INCIDENT, records={"F12": {}})
        batch["seal"] = dev.fingerprint(batch["records"])
        with self.assertRaises(ValueError):
            dev.validate(batch)
        _, plan, _, loss = dev.inputs()
        with self.assertRaises(ValueError):
            dev.study.check_seal(plan, batch)
        forged = deepcopy(batch)
        forged["records"] = {k: {} for k in [*loss["verified_prefix"], *loss["remaining"]]}
        forged["seal"] = dev.fingerprint(forged["records"])
        with self.assertRaises(ValueError):
            dev.validate(forged)
