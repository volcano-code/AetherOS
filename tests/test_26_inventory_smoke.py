"""The live check owns its synthetic repository and cannot redirect an approval elsewhere."""

import json
from pathlib import Path
import unittest
from unittest.mock import patch

from aetheros.history.twenty import load


class InventoryCheck(unittest.TestCase):
    def test_only_the_closed_fixture_path_is_accepted(self):
        from scripts import aetheros_inventory_smoke as smoke

        folder = Path(__file__).resolve().parents[1] / "docs/evidence/r4-26/rechecks"
        doc = load(folder / "stock-bundle.json")
        receipt = load(folder / "stock-replay.json")
        actions = ["lexical", "reject", "lexical", "test", "accept", "bundle"]
        events = [(name, 200) for name in actions]

        def verify(sequence, digest=doc["digest"]):
            return smoke.totals(sequence, doc, receipt, digest)

        report = verify(events)
        self.assertEqual((report["participants"], report["model_calls"]), (0, 0))
        self.assertEqual((report["public"], report["independent"]), (1, 2))
        self.assertEqual(report["actions"], actions)
        self.assertNotIn("job", json.dumps(report))
        for bad in [
            events[:1] + events[2:],
            events[::-1],
            events + events[-1:],
            [("deliver", 200)] + events[1:],
            events[:-1] + [("bundle", 409)],
        ]:
            with self.assertRaises(ValueError):
                verify(bad)
        with self.assertRaises(ValueError):
            verify(events, "0" * 64)

    def test_no_user_repository_or_session_arguments(self):
        from scripts import aetheros_inventory_smoke as smoke

        with patch("sys.stderr"), patch.object(smoke, "exercise") as exercise:
            for flag in ["--repository", "--data-dir", "--token", "--model", "--url"]:
                with self.assertRaises(SystemExit):
                    smoke.main(
                        [
                            "--image-id",
                            "a",
                            "--test-image-id",
                            "b",
                            "--hermes-python",
                            "c",
                            flag,
                            "arbitrary",
                        ]
                    )
            exercise.assert_not_called()
