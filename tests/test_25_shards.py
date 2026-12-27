"""A crash can lose a receipt, never grant another model request."""

import json
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase


class Shards(TestCase):
    def setUp(self):
        from aetheros.history import study_ledger

        self.api = study_ledger
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.folder = Path(temp.name) / "run"
        self.plan = dict(
            tasks=[f"F{i:02d}" for i in range(1, 25)],
            arms=["pure", "rules", "agent"],
            models=["agent"],
            shard_size=12,
            requests=4,
        )
        self.ledger = study_ledger.Ledger.create(self.folder, self.plan)

    def restart(self):
        return self.api.Ledger(self.folder, self.plan)

    def test_two_shards_unknown_request_survives_restart_without_retry(self):
        first = self.ledger.claim("F01")
        first.seal({"proof": 1}, [])
        self.assertEqual(self.restart().read("F01"), {"proof": 1})
        with self.assertRaises(ValueError):
            self.restart().claim("F01")
        job = self.ledger.claim("F12")
        pending = job.start("agent", {"question": "receipt lost"})
        with self.assertRaises(ValueError):
            job.start("agent", {})
        with self.assertRaises(ValueError):
            job.seal({}, [])
        ledger = self.restart()
        self.assertTrue(pending.is_file())
        self.assertEqual(ledger.status()["unknown"], ["F12"])
        self.assertEqual(ledger.status()["sealed"], ["F01"])
        self.assertEqual(len(ledger.status()["waiting"]), 22)
        self.assertEqual([ledger.shard(key) for key in ("F01", "F12", "F13", "F24")], [1, 1, 2, 2])
        with self.assertRaises(ValueError):
            ledger.claim("F12")
        ledger.claim("F13").seal({"independent": True}, [])
        self.assertEqual(ledger.status()["sealed"], ["F01", "F13"])
        with self.assertRaises(ValueError):
            ledger.complete()

    def test_claim_interrupted_before_first_request_and_concurrent_reentry(self):
        self.ledger.claim("F21")
        with self.assertRaises(ValueError):
            self.restart().claim("F21")
        self.assertEqual(self.restart().status()["interrupted"], ["F21"])
        with self.assertRaises(ValueError):
            self.restart().claim("../../other")
        with self.assertRaises(ValueError):
            self.api.Ledger(self.folder, dict(self.plan, requests=5))
        with self.assertRaises((ValueError, FileExistsError)):
            self.api.Ledger.create(self.folder, self.plan)

    def test_receipts_order_limits_and_tamper_protection(self):
        slot = self.ledger.claim("F12")
        receipts = []
        for index in range(4):
            slot.start("agent", dict(i=index))
            record = dict(sha256=str(index) * 64)
            slot.received(record)
            receipts.append(record)
            with self.assertRaises(ValueError):
                slot.received(record)
        with self.assertRaises(ValueError):
            slot.start("agent", dict(i=5))
        with self.assertRaises(ValueError):
            slot.seal({}, list(reversed(receipts)))
        slot.seal({"result": 42}, receipts)
        with self.assertRaises(ValueError):
            slot.seal({}, receipts)
        with self.assertRaises(ValueError):
            slot.start("agent", dict(i=5))
        self.assertEqual(self.restart().read("F12"), {"result": 42})
        doc = json.loads(slot.output.read_text())
        doc["result"]["result"] = 43
        slot.output.write_text(json.dumps(doc))
        with self.assertRaises(ValueError):
            self.restart().read("F12")

    def test_session_limit_and_plan_order(self):
        with self.assertRaises(ValueError):
            self.api.Ledger.create(self.folder.parent / "too_large", dict(self.plan, shard_size=17))
        with self.assertRaises(ValueError):
            self.api.Ledger.create(
                self.folder.parent / "duplicate", dict(self.plan, tasks=["T21", "T21"])
            )
        for key in reversed(self.plan["tasks"]):
            self.ledger.claim(key).seal(dict(key=key), [])
        self.assertEqual(list(self.restart().complete()), self.plan["tasks"])
