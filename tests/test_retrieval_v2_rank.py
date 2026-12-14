"""Frozen candidate retrieval with local stand-ins for document and query vectors."""

from itertools import permutations
import unittest
from unittest.mock import Mock, call

from aetheros.retrieval.index import Index
from aetheros.retrieval.v2.rank import Ranker, fuse


TARGET = "src/solution.py"
RULE = "@memoize\n@audit('税')\ndef fee():\n    return 7  # fee"
FILES = {
    "src/z.py": "fee_max = 10\n",
    TARGET: "def fee(): return 'target only'",
    "src/a.py": "# header\n" + RULE + "\n\nFEE_MIN = 2\n",
}


class FusionTests(unittest.TestCase):
    def setUp(self):
        path = "src/rules.py"
        index = Index({TARGET: "pass", path: "\n".join(f"{x} = 0" for x in "abcdefg")}, TARGET)
        self.refs = [index.read(path, i, i) for i in range(1, 8)]

    def test_equal_weight_rrf_keeps_the_whole_union_and_breaks_ties_by_span(self):
        a, b, c, d, e, f, g = self.refs
        left, right, third = [a, b, c, d, e], [g, c, b, f, a], [e, d, f, g, c]
        # b and c get 1/62 + 1/63 > a's 1/61 + 1/65. g is first on one route.
        self.assertEqual(fuse(left, right), [b, c, a, g, d, f, e])
        # c alone hits all three. g (1,4) beats b (2,3). a and e tie (1,5).
        for rankings in permutations((left, right, third)):
            self.assertEqual(fuse(*rankings), [c, g, b, a, e, d, f])
        self.assertEqual(fuse([], left, []), left)
        self.assertEqual(fuse([], []), [])

    def test_repeated_conflicting_or_mixed_revision_inputs_fail_closed(self):
        a, b, *_ = self.refs
        for routes in (([a, a], []), ([a], [b, b]), ([a], [dict(a, text="changed")]),
                       ([a], [dict(a, sha256="0" * 64)]), ([a], [dict(b, revision="0" * 64)]),
                       ([a, dict(b, revision="0" * 64)],), ([dict(a, start=True)],),
                       ([dict(a, extra=True)],), ([{}],), (self.refs,)):
            with self.subTest(routes=routes), self.assertRaises(ValueError):
                fuse(*routes)


class RankerTests(unittest.TestCase):
    def test_symbol_and_lexical_exactly_match_v1_routes_including_depth(self):
        files = {TARGET: "pass", "src/rates.py": "\n".join(
            f"fee_{i} = {i}" for i in range(7)
        ) + "\nlookup = 'fee fee fee fee'\n"}
        index = Index(files, TARGET)
        ranker = Ranker(files, TARGET)
        symbol = index.search("fee", "symbol", 5)
        lexical = index.search("fee", "lexical", 5)
        self.assertEqual((len(symbol), len(lexical)), (5, 5))
        self.assertEqual(ranker.search("fee", "S"), symbol)
        self.assertEqual(ranker.search("fee", "L"), lexical)
        self.assertEqual(ranker.search("fee", "F"), fuse(symbol, lexical))
        self.assertGreater(len(ranker.search("fee", "F")), 5)
        self.assertEqual(ranker.search("absent", "F"), [])

    def test_hybrid_keeps_all_fifteen_candidates_from_disjoint_routes(self):
        statements = ([f"fee_{i} = {i}" for i in range(5)]
                      + [f"label_{i} = 'fee fee fee fee'" for i in range(5)]
                      + [f"other_{i} = {i}" for i in range(5)])
        files = {TARGET: "pass", "src/a.py": "\n".join(statements)}
        embed = Mock(side_effect=[[[1, 0]] * 10 + [[0, 1]] * 5, [[0, 1]]])
        hits = Ranker(files, TARGET, embed).search("fee", "H")
        # Equal ranks across all three routes tie, so the earliest span comes first.
        self.assertEqual([hit["start"] for hit in hits],
                         [1, 6, 11, 2, 7, 12, 3, 8, 13, 4, 9, 14, 5, 10, 15])

    def test_encodes_only_sorted_statement_text_once_then_each_raw_dense_query(self):
        query = "  费率 fee?\n"
        documents = [RULE, "FEE_MIN = 2", "fee_max = 10"]
        embed = Mock(side_effect=[[[1, 0], [0, 1], [-1, 0]], [[1, 0]], [[-1, 0]], [[0, 1]]])
        files = FILES.copy()
        ranker = Ranker(files, TARGET, embed)
        files.clear()
        index = Index(FILES, TARGET)
        a = index.read("src/a.py", 2, 5)
        b = index.read("src/a.py", 7, 7)
        c = index.read("src/z.py", 1, 1)
        symbol = ranker.search(query, "S")
        lexical = ranker.search(query, "L")
        self.assertEqual(ranker.search(query, "F"), fuse(symbol, lexical))
        embed.assert_called_once_with(documents)
        first = ranker.search(query, "D")
        self.assertEqual(first, [a, b, c])
        first[0]["text"] = "changed by caller"
        self.assertEqual(ranker.search(query, "D"), [c, b, a])
        self.assertEqual(ranker.search(query, "H"), fuse(symbol, lexical, [b, a, c]))
        self.assertEqual(embed.call_args_list, [call(documents)] + [call([query])] * 3)

    def test_cosine_is_exhaustive_normalized_and_includes_nonpositive_scores(self):
        files = {TARGET: "pass", "src/z.py": "z = 0",
                 "src/a.py": "a = 0\nb = 0\nc = 0\nd = 0\ne = 0"}
        # In path/line order, cosines are 0, 0.6, -1, 0, -0.6 and 1.
        docs = [[0, 3], [30, 40], [-1, 0], [0, -2], [-3, 4], [1, 0]]
        embed = Mock(side_effect=[docs, [[2, 0]]])
        results = Ranker(files, TARGET, embed).search("unknown", "D")
        self.assertEqual([r["text"][0] for r in results], list("zbade"))

    def test_ties_survive_large_and_small_finite_magnitudes(self):
        embed = Mock(side_effect=[[[1e308, 1e308], [1e-320, 1e-320], [1, 1]], [[3, 4]]])
        results = Ranker(FILES, TARGET, embed).search("unknown", "D")
        self.assertEqual([r["text"] for r in results], [RULE, "FEE_MIN = 2", "fee_max = 10"])

    def test_invalid_document_and_query_vectors_are_rejected(self):
        files = {TARGET: "pass", "src/a.py": "a = 1"}
        valid = [[1, 0]]
        for invalid in (None, [], valid * 2, [None], [[]], [[0, 0]], [[True, 1]], [["1", 0]],
                        [[10**400, 0]],
                        [[float("nan"), 0]], [[float("inf"), 1]], [[0, -float("inf")]]):
            with self.subTest(batch=invalid):
                with self.assertRaises(ValueError):
                    Ranker(files, TARGET, Mock(return_value=invalid))
                ranker = Ranker(files, TARGET, Mock(side_effect=[valid, invalid]))
                with self.assertRaises(ValueError):
                    ranker.search("fee", "D")
        with self.assertRaises(ValueError):
            Ranker(FILES, TARGET, Mock(return_value=[[1], [1, 0], [0, 1]]))
        ranker = Ranker(files, TARGET, Mock(side_effect=[valid, [[1]]]))
        with self.assertRaises(ValueError):
            ranker.search("fee", "H")

    def test_invalid_inputs_do_not_reach_encoder_or_fall_back_to_other_routes(self):
        embed = Mock(return_value=[[1], [2], [3]])
        with self.assertRaises(ValueError):
            Ranker({**FILES, "src/bad.py": "x=1; y=2"}, TARGET, embed)
        embed.assert_not_called()
        ranker = Ranker(FILES, TARGET, embed)
        for strategy in ("S", "L", "D", "F", "H"):
            for query in (None, "", " ", "é" * 257, "\x00", "\ud800"):
                with self.subTest(query=query, strategy=strategy), self.assertRaises(ValueError):
                    ranker.search(query, strategy)
        for strategy in ("", "symbol", "H′", "A", [], None):
            with self.subTest(strategy=strategy), self.assertRaises(ValueError):
                ranker.search("fee", strategy)
        self.assertEqual(embed.call_count, 1)
        for strategy in ("D", "H"):
            with self.assertRaises(ValueError):
                Ranker(FILES, TARGET).search("fee", strategy)

    def test_empty_index_needs_no_embedding(self):
        embed = Mock(side_effect=AssertionError)
        ranker = Ranker({TARGET: "pass", "src/empty.py": "# empty"}, TARGET, embed)
        for strategy in ("S", "L", "F", "D", "H"):
            self.assertEqual(ranker.search("fee", strategy), [])
        embed.assert_not_called()
