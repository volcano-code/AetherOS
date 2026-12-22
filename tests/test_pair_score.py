"""Synthetic R4-05 outcomes. The registered five-case run is never dispatched."""

import unittest

from aetheros.history.pair_score import schedule, summarize


def row(slot, status):
    graded = status in {"passed", "native_failed", "independent_failed", "recheck_failed"}
    known = status not in {"unknown", "missing"}
    return dict(slot, status=status, located=graded, applied=graded,
                calls=2 if known else None, tokens=750 if known else None,
                elapsed_ms=100 if known else None)


def example():
    # H1 both, H2 B only (BA), D1 A only (BA), D2 B only, C1 neither.
    statuses = ["passed", "passed", "passed", "independent_failed",
                "native_failed", "passed", "stopped", "passed", "missing", "unknown"]
    return [row(slot, status) for slot, status in zip(schedule(), statuses, strict=True)]


class PairScoreTests(unittest.TestCase):
    def test_fresh_schedule_and_pilot_separation(self):
        self.assertEqual([s["id"] for s in schedule()], [
            "H1-A", "H1-B", "H2-B", "H2-A", "D1-B", "D1-A", "D2-A", "D2-B", "C1-A", "C1-B",
        ])
        schedule()[0]["case"] = "C2"
        self.assertEqual(schedule()[0]["case"], "H1")
        pilot = [row(slot, "passed") for slot in schedule(True)]
        self.assertEqual([s["id"] for s in pilot], ["P0-A", "P0-B"])
        pilot[1]["status"] = "recheck_failed"
        self.assertEqual(summarize(pilot, pilot=True)["percentage_points"], -100)
        self.assertEqual(summarize(pilot, pilot=True)["valid_pairs"], 1)
        with self.assertRaises(ValueError):
            summarize(pilot)
        with self.assertRaises(ValueError):
            summarize(example(), pilot=True)
        with self.assertRaises(ValueError):
            schedule(1)

    def test_fixed_denominator_and_ba_orientation(self):
        result = summarize(example())
        self.assertEqual(result["denominator"], 5)
        self.assertEqual(result["fixed_grid"], dict(both=1, only_A=1, only_B=2, neither=1))
        self.assertEqual(result["valid_grid"], dict(both=1, only_A=1, only_B=1, neither=0))
        self.assertEqual((result["valid_pairs"], result["gain"], result["percentage_points"]),
                         (3, 1, 20))
        self.assertEqual(result["arms"]["A"]["passed"], 2)
        self.assertEqual(result["arms"]["B"]["passed"], 3)
        self.assertEqual(result["arms"]["B"]["located"], 4)
        self.assertEqual(result["arms"]["A"]["applied"], 3)
        repositories = result["by_repo"]
        self.assertEqual(repositories["python-humanize/humanize"]["percentage_points"], 50)
        self.assertEqual(repositories["theskumar/python-dotenv"]["gain"], 0)
        self.assertEqual(repositories["pallets/click"]["valid_pairs"], 0)
        self.assertEqual(repositories["pallets/click"]["denominator"], 1)

    def test_unknown_counters_are_never_counted_as_free(self):
        rows = example()
        rows[-1].update(calls=1, elapsed_ms=60)
        result = summarize(rows)
        a, b = (result["arms"][arm] for arm in "AB")
        for name in ("calls", "tokens", "elapsed_ms"):
            self.assertIsNone(a[name])
            self.assertEqual(a["missing"][name], ["C1-A"])
        self.assertEqual(a["observed"], dict(calls=8, tokens=3000, elapsed_ms=400))
        self.assertIsNone(b["tokens"])
        self.assertEqual((b["calls"], b["elapsed_ms"]), (9, 460))
        self.assertIsNone(result["by_repo"]["pallets/click"]["arms"]["A"]["observed"]["calls"])

    def test_incomplete_ledger_or_all_unstarted_cannot_be_scored(self):
        rows = example()
        for bad in ([], rows[:-1], rows + rows[:1], [rows[0]] + rows[:-1],
                    list(reversed(rows)), [row(slot, "missing") for slot in schedule()]):
            with self.subTest(count=len(bad)), self.assertRaises(ValueError):
                summarize(bad)

    def test_status_and_counter_contradictions_rejected(self):
        for patch in (dict(case="C2"), dict(arm="B"), dict(id="other"), dict(extra=1),
                      dict(status="pending"), dict(status=[]), dict(calls=True), dict(tokens=0),
                      dict(elapsed_ms=-1), dict(located=1), dict(applied=0), dict(calls=1.0),
                      dict(located=False), dict(applied=False), dict(status="stopped"),
                      dict(status="off_scope"), dict(status="invalid"), dict(calls=0),
                      dict(status="missing", applied=False, located=False)):
            rows = example()
            rows[0].update(patch)
            with self.subTest(patch=patch), self.assertRaises(ValueError):
                summarize(rows)
        for key in ("calls", "tokens", "elapsed_ms"):
            rows = example()
            rows[-1][key] = 0
            with self.subTest(key=key), self.assertRaises(ValueError):
                summarize(rows)
            del rows[-1][key]
            with self.assertRaises(ValueError):
                summarize(rows)

    def test_confirmed_no_call_and_incomplete_execution(self):
        rows = example()
        rows[6].update(calls=0, tokens=0)
        rows[7].update(status="timeout", applied=False, tokens=None)
        rows[8].update(status="error", located=True, applied=True)
        rows[9].update(status="invalid", located=True, calls=2, tokens=10, elapsed_ms=1)
        result = summarize(rows)
        self.assertEqual(result["arms"]["A"]["located"], 4)
        self.assertEqual(result["arms"]["B"]["applied"], 3)
        self.assertEqual(result["valid_pairs"], 3)
        self.assertEqual(result["fixed_grid"]["neither"], 2)

    def test_stop_before_and_after_location_but_always_before_apply(self):
        rows = example()
        rows[0].update(status="stopped", applied=False)
        rows[1].update(status="off_scope", located=False, applied=False)
        result = summarize(rows)
        self.assertEqual(result["arms"]["A"]["located"], 3)
        self.assertEqual(result["arms"]["B"]["located"], 3)
        self.assertEqual(result["valid_pairs"], 2)
        for patch in (dict(status="off_scope"), dict(applied=True),
                      dict(status="invalid", applied=True), dict(calls=0, tokens=0)):
            with self.subTest(patch=patch), self.assertRaises(ValueError):
                summarize([dict(rows[0], **patch), *rows[1:]])

    def test_aggregate_counters_respect_turn_and_context_limits(self):
        rows = example()
        rows[0].update(calls=4, tokens=4 * 8192)
        self.assertEqual(summarize(rows)["arms"]["A"]["passed"], 2)
        for calls, tokens in ((5, 1000), (4, 32769), (1, 8193), (None, 32769), (5, None)):
            with self.subTest(calls=calls, tokens=tokens), self.assertRaises(ValueError):
                summarize([dict(rows[0], calls=calls, tokens=tokens), *rows[1:]])
