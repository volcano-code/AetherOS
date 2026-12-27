"""No reference source, input or action is injected into a frozen task or the interview sample."""

from copy import deepcopy
from unittest import TestCase
from unittest.mock import patch

from aetheros.history import closeout
from scripts.aetheros_candidate import replay


class Postmortem(TestCase):
    def test_diagnostics_only_appear_in_the_post_disclosure_release_view(self):
        original = closeout.results()
        self.assertNotIn("reference", original["blind"]["rows"][0])
        with patch.object(closeout, "development_times", return_value={}):
            data = closeout.collect()
        self.assertNotIn("reference", data["development"]["rows"][0])
        blind = data["blind"]
        self.assertEqual(
            replay.reference_counts(blind),
            {"outside_search": 18, "validator_refused": 4, "accepted": 2},
        )
        refs = {r["id"]: r["reference"] for r in blind["rows"]}
        self.assertEqual(refs["F11"]["errors"], ["signature_mismatch"])
        self.assertEqual(refs["F06"], dict(result="accepted", errors=[]))
        for field, bad in [
            ("result", "accepted"),
            ("errors", ["unknown"]),
            ("errors", []),
            ("hidden", "unexpected private value"),
        ]:
            changed = deepcopy(blind)
            changed["rows"][10]["reference"][field] = bad
            with self.subTest(field=field), self.assertRaises(ValueError):
                replay.reference_counts(changed)
        changed = deepcopy(blind)
        changed["diagnosis"]["accepted"] += 1
        with self.assertRaises(ValueError):
            replay.reference_counts(changed)
