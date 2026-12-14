"""Hand-computed, synthetic controls for the two frozen de-redundancy variants."""

from itertools import permutations
import unittest
from unittest.mock import Mock, call

from aetheros.retrieval.index import Index
from aetheros.retrieval.v2.corpus import words
from aetheros.retrieval.v2.diversify import AblationRanker, _terms, diversify
from aetheros.retrieval.v2.rank import Ranker


TARGET = "src/task.py"
PATH = "src/ref.py"


def citations(*statements):
    index = Index({TARGET: "pass", PATH: "\n".join(statements)}, TARGET)
    return [index.read(PATH, i, i) for i in range(1, len(statements) + 1)]


class DiversifyTests(unittest.TestCase):
    def test_statement_words_match_corpus_normalization(self):
        for text in ("co_op = 'CO co'", "Kelvin_税 = 'Straße ＫＥＬＶＩＮ'", "[]", "i7Name32"):
            self.assertEqual(_terms(text), set(words(text)))

    def test_preserves_first_then_penalizes_against_every_selected_statement(self):
        a, b, c, d = citations("alpha", "beta", "BETA_beta", "gamma")
        # c is unrelated to a but shares all its terms with b.
        self.assertEqual(diversify([a, b, c, d], [], []), [a, b, d, c])
        self.assertEqual(diversify([a, b, c, d], [], [], early_stop=True), [a, b, d, c])

    def test_penalty_uses_jaccard_and_normalized_score(self):
        # 61/62 - 61/63 is between 0.2/16 and 0.2/10. Repetitions do not add weight.
        for count, swap in [(10, True), (16, False)]:
            text = "_".join(["a"] * 8 + [f"b{i}" for i in range(count - 1)])
            a, b, c = citations("a", text, "z")
            self.assertEqual(diversify([a, b, c], [], []), [a, c, b] if swap else [a, b, c])

    def test_stop_keeps_exact_half_even_after_penalty(self):
        a, b, c = citations("a", "a", "a")
        # b = (1/61)/(2/61), c = (1/62)/(2/61).
        self.assertEqual(diversify([a], [a], [b, c], early_stop=True), [a, b])

    def test_stop_ends_at_first_low_score_without_skipping_ahead(self):
        a, b, c = citations("a", "a", "z")
        # c outranks b after the penalty, but only b would meet the cutoff.
        self.assertEqual(diversify([a], [a], [b, c]), [a, c, b])
        self.assertEqual(diversify([a], [a], [b, c], early_stop=True), [a])

    def test_ties_use_span_even_if_route_order_changes(self):
        index = Index({TARGET: "pass", PATH: "[]\n[]", "src/z.py": "[]"}, TARGET)
        a, b = [index.read(PATH, line, line) for line in (1, 2)]
        c = index.read("src/z.py", 1, 1)
        for routes in permutations(([b], [c], [a])):
            self.assertEqual(diversify(*routes), [a, b, c])

    def test_fusion_validation_and_empty_pool(self):
        a, b = citations("a", "b")
        for stop in (False, True):
            self.assertEqual(diversify([], [], [], early_stop=stop), [])
            with self.assertRaises(ValueError):
                diversify([a, a], [b], [], early_stop=stop)
            with self.assertRaises(ValueError):
                diversify([a], [dict(a, text="changed")], [], early_stop=stop)


class AblationRankerTests(unittest.TestCase):
    def test_old_routes_unchanged_and_dense_query_encoded_once_per_variant(self):
        files = {TARGET: "pass", PATH: "fee = 1\na = 2\nb = 3"}
        vectors = [[1, 0], [0, 1], [-1, 0]]
        baseline = Ranker(files, TARGET, lambda texts: vectors[:len(texts)])
        encode = Mock(side_effect=lambda texts: vectors[:len(texts)])
        ranker = AblationRanker(files, TARGET, encode)
        for route in "SLFDH":
            self.assertEqual(ranker.search("fee", route), baseline.search("fee", route))
        routes = [baseline.search("fee", s) for s in "SLD"]
        self.assertEqual(ranker.search("fee", "P"), diversify(*routes))
        self.assertEqual(ranker.search("fee", "E"), diversify(*routes, early_stop=True))
        self.assertEqual(encode.call_args_list, [call(files[PATH].splitlines())] + [call(["fee"])] * 4)

    def test_no_silent_lexical_fallback_and_empty_index_needs_no_vectors(self):
        for route in "PE":
            with self.assertRaises(ValueError):
                AblationRanker({TARGET: "pass", PATH: "fee = 1"}, TARGET).search("fee", route)
            ranker = AblationRanker({TARGET: "pass"}, TARGET, Mock(side_effect=AssertionError))
            self.assertEqual(ranker.search("fee", route), [])
            with self.assertRaises(ValueError):
                ranker.search(" ", route)
