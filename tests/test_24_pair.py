"""Exercise the comparison machinery with local fixtures. Never credit a simulated Coder run."""

import asyncio
from copy import deepcopy
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase, mock

import test_22_study as fixtures
from aetheros.history import fourteen_model as models, study_ledger
from aetheros.history.admit_runner import fingerprint


class Comparison(TestCase):
    def setUp(self):
        from aetheros.history import model_pair

        self.p = model_pair

    def test_missing_or_relabelled_coder_cannot_start_generation(self):
        for bad in (None, self.p.Q8, models.Profile("coder", "qwen2.5-coder:14b", self.p.Q8.pin)):
            with self.assertRaises(ValueError):
                self.p.profiles(self.p.Q8, bad)

    def test_same_location_and_controls_required_before_opening_independent_inputs(self):
        repo, ticket, record, *_ = fixtures.example()
        self.p.same_conditions(record, deepcopy(record))
        for edit in (
            lambda r: r["index"].update(query="other"),
            lambda r: r["audit"]["location"].update(reason="other"),
            lambda r: r["audit"]["pure_location"].update(choice=None),
            lambda r: r["audit"]["arms"]["rules"]["decision"].update(origin="other"),
        ):
            right = deepcopy(record)
            edit(right)
            with self.assertRaises(ValueError):
                self.p.same_conditions(record, right)
        with mock.patch.object(self.p, "grade") as hidden:
            with self.assertRaises(ValueError):
                asyncio.run(
                    self.p.score(
                        {}, dict(tasks=["E01"], models=["q8", "coder"]), {}, dict(records={})
                    )
                )
            self.assertFalse(hidden.called)

    def test_both_arms_replay_only_with_their_verified_turns(self):
        repo, ticket, record, expected, *_ = fixtures.example()
        with mock.patch.object(self.p, "verify_read", return_value=[]):
            got = asyncio.run(self.p.replay(repo, ticket, record, self.p.Q8, set()))
            self.assertEqual(got, expected)
            bad = deepcopy(record)
            bad["audit"]["arms"]["agent"]["turns"][0]["model"] = "0" * 64
            with self.assertRaises(ValueError):
                asyncio.run(self.p.replay(repo, ticket, bad, self.p.Q8, set()))

    def test_single_use_ledger_covers_every_requested_turn(self):
        v = self.p
        repo, ticket, _, expected, *_ = fixtures.example()
        root = Path(self.enterContext(TemporaryDirectory())) / "paired"
        db = study_ledger.Ledger.create(
            root,
            dict(
                tasks=["E01"],
                arms=["q8", "coder"],
                models=["q8", "coder"],
                shard_size=12,
                requests=4,
            ),
        )
        claim = db.claim("E01")
        with (
            fixtures.prior.offline([fixtures.prior.DIAG, fixtures.BAD, fixtures.GOOD]),
            mock.patch.object(v, "VERSION", "1.2.3"),
        ):
            rec = asyncio.run(
                v.generate(
                    repo,
                    ticket,
                    fixtures.vector_index.VectorIndex(fixtures.vectors.Encoder()),
                    v.Q8,
                    None,
                    claim,
                )
            )
        turns = rec["audit"]["arms"]["agent"]["turns"]
        claim.seal(rec, turns)
        self.assertEqual(fingerprint(db.read("E01")), fingerprint(rec))
        self.assertEqual(len(turns), 3)
        with self.assertRaises(ValueError):
            db.claim("E01")

    def test_paired_summary_preserves_all_four_outcomes(self):
        data = {
            k: {"q8": dict(independent=a), "coder": dict(independent=b)}
            for k, (a, b) in zip(
                ("A", "B", "C", "D"), [(True, True), (True, False), (False, True), (False, False)]
            )
        }
        self.assertEqual(
            self.p.compare(data),
            dict(both=["A"], q8_only=["B"], coder_only=["C"], neither=["D"], net=0),
        )
