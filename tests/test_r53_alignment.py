"""Post-seal diagnosis scoring is descriptive. It cannot choose or regrade a patch."""

from unittest import TestCase
from aetheros.history import causal_alignment as audit


class UpstreamOverlap(TestCase):
    def test_only_changed_body_line_not_header_or_comment(self):
        a = 'def f(value):\n    """Old docs."""\n    if value is None:\n        return 1\n    return value'
        b = "def f(value):\n    if value is None:\n        return 2\n    return (value)  # comment"
        self.assertEqual(audit.diff(a, b, "A"), (["A:4"], 0))
        self.assertEqual(audit.diff(a, a.replace("is None", "is not None"), "B"), (["B:3"], 0))

    def test_pure_insertion_does_not_award_an_adjacent_hit(self):
        original = "def f(items):\n    return items[0]"
        fixed = "def f(items):\n    if not items:\n        return None\n    return items[0]"
        self.assertEqual(audit.diff(original, fixed, "A"), ([], 2))
        self.assertEqual(audit.diff(fixed, original, "A"), (["A:2", "A:3"], 0))

    def test_ambiguous_statements_cannot_be_an_exact_match(self):
        old = "def f(x):\n    y=x; y+=2\n    return y"
        self.assertEqual(audit.diff(old, old.replace("+=2", "+=3"), "A"), ([], 0))

    def test_only_unique_same_qualified_symbol(self):
        body = "class A:\n    def f(self):\n        return 1\n"
        self.assertIsNone(audit.find(body, "f"))
        self.assertIsNone(audit.find(body + body, "A.f"))
        self.assertEqual(audit.find(body, "A.f"), "def f(self):\n    return 1")

    def test_fallback_is_never_a_model_localization(self):
        cue = dict(choices=["A:2", "A:3"], changed=["A:2"], kind="changed")
        trial = dict(focus=[None, "A:2"], runs={"causal": ["A:2"], "direct": []})
        counts = audit.overlap(cue, trial)
        self.assertEqual((counts["first"], counts["last"], counts["moved_in"]), (0, 1, 0))
        trial.update(focus=["A:3", "A:2"])
        counts = audit.overlap(cue, trial)
        self.assertEqual(
            (counts["choice"], counts["ranked"], counts["first"], counts["last"]), (1, 1, 0, 1)
        )
        self.assertEqual(
            (counts["moved_in"], counts["moved_out"], counts["causal"], counts["direct"]),
            (1, 0, 1, 0),
        )

    def test_only_a_real_prior_failure_qualifies_as_recovery(self):
        edits = [
            dict(stage="edit", status="rejected", executed=False),
            dict(stage="correct", status="public_pass", executed=True, at="A:2"),
        ]
        result = audit.rounds(edits, True)
        self.assertEqual(
            (result["cumulative"], result["after_rejection"], result["after_failure"]),
            ([0, 1, 1], 1, 0),
        )
        edits[0].update(status="failed", executed=True, at="A:4")
        result = audit.rounds(edits, True)
        self.assertEqual((result["after_rejection"], result["after_failure"]), (0, 1))
        self.assertEqual(audit.rounds(edits, False)["cumulative"], [0, 0, 0])
