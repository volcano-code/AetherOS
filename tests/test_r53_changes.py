"""Published diffs must be the exact edits bound to the sealed public submission."""

from copy import deepcopy
from unittest import TestCase
from scripts import aetheros_causal_patches as parts


class Submitted(TestCase):
    def setUp(self):
        self.parent = {"code.py": b"def f(x):\n    return x-1\n"}
        self.next = {"code.py": b"def f(x):\n    return x+1\n"}
        self.diff = parts._diff(self.parent, self.next)
        self.entry = dict(
            program="s",
            modules=parts.hashes(self.next),
            attempts=[dict(patch=parts.fingerprint(self.diff), status="public_pass")],
        )
        self.outcome = dict(
            public=True, origin="written", status="hidden_failed", upstream="failed"
        )

    def test_display_distinguishes_sources_and_keeps_unsuccessful_submissions(self):
        files = dict(guided=self.next, rules=self.next)
        arms = dict.fromkeys(files, self.entry)
        arms["ordered"] = dict(program=None)
        summary = dict(
            guided=self.outcome, rules=dict(self.outcome, origin="rule"), ordered=dict(public=False)
        )
        shown = parts.change_list(self.parent, arms, files, summary)
        self.assertEqual(len(shown), 1)
        a, b = shown[self.diff]
        self.assertIn("仅公开通过", a)
        self.assertIn("模型编写", a)
        self.assertIn("规则选取", b)
        self.assertIn("未通过", b)
        for changed in (dict(guided=self.next), dict(files, ordered=self.next)):
            with self.assertRaises(ValueError):
                parts.change_list(self.parent, arms, changed, summary)

    def test_reject_changed_content_parent_or_status(self):
        for change in (
            lambda a: a.update(modules={}),
            lambda a: a.update(program=None),
            lambda a: a["attempts"][-1].update(patch="other"),
            lambda a: a["attempts"][-1].update(status="failed"),
        ):
            arm = deepcopy(self.entry)
            change(arm)
            with self.assertRaises(ValueError):
                parts.checked_diff(self.parent, self.next, arm)
        with self.assertRaises(ValueError):
            parts.checked_diff({"code.py": b"def f(x): return x\n"}, self.next, self.entry)
