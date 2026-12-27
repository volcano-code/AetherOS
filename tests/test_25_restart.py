"""Exercise two physical process deaths on synthetic slots only."""

import subprocess
import sys
import tempfile
import unittest
from pathlib import Path


class Restart(unittest.TestCase):
    def test_no_duplicate_after_exit(self):
        from aetheros.history.admit_runner import fingerprint
        from aetheros.history.study_ledger import Ledger
        from scripts.ci.ledger_restart import PLAN, restart

        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "slots"
            ledger = Ledger.create(path, PLAN)

            def crash(reason):
                process = subprocess.run(
                    [sys.executable, "-IB", "scripts/ci/ledger_restart.py", str(path), reason],
                    cwd=Path(__file__).resolve().parents[1],
                    timeout=15,
                )
                self.assertEqual(process.returncode, 75)

            crash("boundary")
            state = ledger.status()
            self.assertEqual(state["sealed"], PLAN["tasks"][:12])
            self.assertEqual(state["waiting"], PLAN["tasks"][12:])
            snapshot = [fingerprint(ledger.envelope(k)) for k in state["sealed"]]
            crash("inflight")
            self.assertEqual(ledger.status()["unknown"], ["S13"])
            self.assertEqual(ledger.status()["waiting"], PLAN["tasks"][13:])
            # The formal batch stops here. Only the synthetic harness exercises
            # the remaining unclaimed slots after a missing acknowledgement.
            self.assertEqual(restart(path), PLAN["tasks"][13:])
            self.assertEqual(restart(path), [])
            self.assertEqual(ledger.status()["unknown"], ["S13"])
            self.assertEqual(snapshot, [fingerprint(ledger.envelope(k)) for k in state["sealed"]])
            self.assertEqual(len(list(path.glob("*/*.request"))), 93)
            self.assertEqual(len(list(path.glob("*/*.receipt"))), 92)
            with self.assertRaises(ValueError):
                ledger.complete()
            for key in PLAN["tasks"]:
                with self.subTest(key=key), self.assertRaises(ValueError):
                    ledger.claim(key)
