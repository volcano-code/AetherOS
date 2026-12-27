"""A tie needs new evidence, not the order of files in a Git tree."""

import ast
import unittest

from test_21_vectors import snapshot
from aetheros.workbench import auto_jobs, autopilot

DUPLICATES = {
    "a.py": "def parse(x):\n    return x - 1\n",
    "b.py": "def parse(x):\n    return 0 if x == 0 else x - 1\n",
}


def trace(text, driver, inputs):
    # A closed synthetic fixture. Repository code is never imported by the test runner.
    name = ast.parse(text).body[0].name
    if name != "parse":
        return None
    return [
        dict(events=[[2, "line", ""]], value=["value", 0 if "if x" in text and not x else x - 1])
        for (x,) in inputs
    ]


def locate(files, examples, issue="parse drops a unit", *, run=trace):
    from aetheros.workbench import evidence_search as search

    repo = snapshot(files)
    ticket = autopilot.from_json(issue, examples)
    scores = [0] * len(repo.index)
    ranks, edges = search.ranks(repo, issue, scores)
    return search.inspect(repo, ticket, ranks["full"], edges, run)


def chosen(location):
    hit = location["probes"][location["choice"]]
    return hit["sites"]["A"]["path"]


class Retrieval(unittest.TestCase):
    def test_semantic_hit_outside_first_twenty_four_is_not_lost(self):
        from aetheros.workbench import evidence_search as search

        src = "".join(f"def delivery_{n}():\n    return {n}\n" for n in range(50))
        repo = snapshot({"legacy.py": src, "bill.py": "def parcel_fee():\n    return 3\n"})
        routes, _ = search.ranks(repo, "delivery charges", [0] * 50 + [900000000])
        self.assertNotIn(50, routes["lexical"]["order"])
        for name in ("dense", "merged", "full"):
            self.assertIn(50, search.top(routes[name]))
            self.assertLessEqual(len(search.top(routes[name])), 8)
            self.assertEqual(len(set(routes[name]["order"])), len(routes[name]["order"]))

    def test_calls_and_split_identifier_are_independent_routes(self):
        from aetheros.workbench import evidence_search as search

        src = "from cost import due\n\ndef delivery():\n    return due()\n"
        repo = snapshot(
            {
                "driver.py": src,
                "cost.py": "def due():\n    return 0\n",
                "b.py": "def total(x):\n    return unit_count(x) + unit_count(2)\n",
            }
        )
        routes, _ = search.ranks(repo, "delivery", [0, 0, 0])
        self.assertNotIn(1, routes["lexical"]["order"])
        self.assertIn(1, routes["graph"]["order"])
        self.assertIn(1, routes["full"]["order"])
        src = "".join(f"def unit_{i}_count():\n    return {i}\n" for i in range(50))
        repo = snapshot({"x.py": src, "other.py": "def compute(x):\n    return unit_count(x)\n"})
        routes, _ = search.ranks(repo, "unit count", [0] * 51)
        self.assertNotIn(50, routes["merged"]["order"])
        self.assertIn(50, search.top(routes["full"]))

    def test_malformed_encoder_scores_are_rejected_before_ranking(self):
        from aetheros.workbench import evidence_search as search

        for values in ([1], [False, 0], [0, 10**9 + 1], [0.5, 0], [-(10**9) - 1, 0]):
            with self.assertRaises(ValueError):
                search.ranks(snapshot(DUPLICATES), "parse", values)

    def test_eighth_place_tie_is_compared_inside_budget_without_dropping_either_peer(self):
        from aetheros.workbench import evidence_search as search

        noise = "".join(f"def unrelated_{i}():\n    return {i}\n" for i in range(7))
        repo = snapshot({"noise.py": noise, **DUPLICATES})
        routes, _ = search.ranks(repo, "cargo", list(range(20, 11, -1)))
        top = search.top(routes["full"])
        self.assertEqual(len(top), 8)
        self.assertEqual(set(top) & {7, 8}, {7, 8})

    def test_named_call_twice_survives_a_noisy_lexical_and_semantic_head(self):
        from aetheros.workbench import evidence_search as search

        noise = "".join(f"def unit_{i}_count():\n    return {i}\n" for i in range(40))
        repo = snapshot(
            {
                "old.py": noise,
                "bill.py": "def avg(a,b):\n    return unit_count(a) + unit_count(b)\n",
            }
        )
        routes, _ = search.ranks(repo, "unit count", [100] * 40 + [1])
        self.assertIn(40, search.top(routes["full"]))

    def test_structural_ablation_has_no_dense_votes_or_dense_only_candidates(self):
        from aetheros.workbench import evidence_search as search

        src = "".join(f"def charge_{n}():\n    return {n}\n" for n in range(33))
        repo = snapshot({"cost.py": src, "other.py": "def delivery():\n    return 9\n"})
        elapsed = {}
        routes, _ = search.ranks(repo, "charge", [0] * 33 + [1000], elapsed=elapsed)
        reversed_scores, _ = search.ranks(repo, "charge", list(range(34, 0, -1)))
        self.assertEqual(routes["structural"], reversed_scores["structural"])
        self.assertNotIn(33, routes["structural"]["order"])
        self.assertIn(33, search.top(routes["full"]))
        self.assertEqual(set(routes), set(search.ROUTES))
        self.assertEqual(set(elapsed), set(routes))
        self.assertGreaterEqual(elapsed["full"], elapsed["merged"])
        self.assertTrue(all(type(n) is int and n >= 0 for n in elapsed.values()))


BAD = dict(args=[2], actual=1, expected=2)
GOOD = dict(args=[0], actual=0, expected=0)


class Resolution(unittest.TestCase):
    def test_exact_observation_does_not_stop_at_the_first_definition(self):
        for files in (DUPLICATES, dict(reversed(list(DUPLICATES.items())))):
            point = locate(files, [BAD])
            self.assertTrue(point["ambiguous"])
            self.assertIsNone(point["choice"])
            self.assertEqual(len(point["matches"]), 2)
            self.assertEqual(point["reason"], "ambiguous")
            self.assertEqual(chosen(locate(files, [BAD, GOOD])), "b.py")

    def test_out_of_scope_duplicate_is_not_silently_excluded(self):
        files = {f"p{i}.py": DUPLICATES["a.py"] for i in range(12)}
        point = locate(files, [BAD])
        self.assertLessEqual(len(point["probes"]), 8)
        self.assertIsNone(point["choice"])
        self.assertTrue(point["ambiguous"])
        self.assertGreater(point["unseen_peers"], 0)

    def test_unobserved_peer_is_not_evidence_against_that_peer(self):
        def incomplete(text, driver, rows):
            return None if "if x" in text else trace(text, driver, rows)

        point = locate(DUPLICATES, [BAD], run=incomplete)
        self.assertIsNone(point["choice"])
        self.assertTrue(point["ambiguous"])

    def test_explicit_unambiguous_imported_caller_can_break_a_tie(self):
        files = {
            **DUPLICATES,
            "entry.py": "from b import parse as read\n\ndef import_order(x):\n    return read(x)\n",
        }
        point = locate(files, [BAD], "import_order calls parse and returns too little")
        self.assertEqual(chosen(point), "b.py")
        self.assertEqual(point["reason"], "caller")
        other = "from a import parse as read\n\ndef import_order(x):\n    return read(x)\n"
        self.assertTrue(
            locate({**files, "also.py": other}, [BAD], "import_order parse")["ambiguous"]
        )

    def test_no_examples_stays_static_and_tied_names_stop(self):
        never = lambda *_: self.fail("static input must not execute source")  # noqa: E731
        point = locate({"a.py": DUPLICATES["a.py"]}, [], run=never)
        self.assertEqual(point["reason"], "static_only")
        self.assertTrue(locate(DUPLICATES, [], run=never)["ambiguous"])

    def test_expected_only_does_not_turn_incompatible_call_into_a_match(self):
        files = {"a.py": "def parse(x, y):\n    return x - y\n"}
        point = locate(files, [dict(args=[1], expected=7)])
        self.assertIsNone(point["choice"])
        self.assertEqual(point["probes"][0]["skip"], "signature")

    def test_bools_do_not_equal_numbers_and_incomplete_receipts_cannot_match(self):
        files = {"a.py": DUPLICATES["a.py"]}
        for result in (
            [dict(events=[[2, "line", ""]], value=["value", True])],
            [],
            [{"value": ["value", 1]}] * 2,
        ):
            point = locate(files, [BAD], run=lambda *_: result)
            self.assertIsNone(point["choice"])

    def test_only_the_static_method_has_a_supported_plain_argument_entry(self):
        files = {
            "methods.py": "class M:\n    @staticmethod\n    def parse(x):\n        return x - 1\n\n    def read(self, x):\n        return self.table[x]\n"
        }
        point = locate(files, [BAD])
        self.assertEqual(chosen(point), "methods.py")
        self.assertEqual(point["probes"][point["choice"]]["sites"]["A"]["symbol"], "M.parse")
        self.assertIn("receiver", [r.get("skip") for r in point["probes"]])

    def test_error_requires_a_target_frame_and_a_reported_error(self):
        from aetheros.workbench import evidence_search as search

        repo = snapshot({"a.py": DUPLICATES["a.py"]})
        route, links = search.ranks(repo, "parse", [500])
        ticket = auto_jobs.ticket(
            "parse", '[{"args":[1],"expected":0,"actual_error":"ValueError"}]'
        )
        for frames in ([], [[2, {}]]):
            result = [
                dict(
                    events=[[2, "exception", "ValueError"]],
                    value=["error", "ValueError"],
                    frames=frames,
                )
            ]
            point = search.inspect(repo, ticket, route["full"], links, lambda *_: result)
            self.assertEqual(point["choice"], 0 if frames else None)
