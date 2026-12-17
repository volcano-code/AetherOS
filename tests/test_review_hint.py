"""The display annotation never substitutes for consent or a behavioral check."""

from copy import deepcopy
import unittest

from aetheros.evaluation.agent_cases import PUBLIC
from aetheros.workbench.host import _ReviewRouter
from aetheros.workbench.patch import digest
from aetheros.workbench.review import review_hint, same_structure
from aetheros.workspaces.files import MAX_TEXT_BYTES, WorkspaceEdit


class ReviewHintTests(unittest.TestCase):
    @staticmethod
    def details():
        task = PUBLIC["config"]
        replacement = task.before.replace("return ", "return (").rstrip() + ")\n"
        edit = WorkspaceEdit(task.path, digest(task.before), replacement)
        return {"action_arguments": {"edit": edit.to_dict()}, "before_digest": edit.expected_sha256,
                "path": edit.path, "replacement": replacement, "after_digest": digest(replacement)}

    def test_new_examples_not_used_by_the_model_batch(self):
        for before, after in (
            ("def region(): return 'local'", 'def region(): return "local"'),
            ("def depth(x): return x//2", "def depth(x):\n    return (x // 2)  # rounded\n"),
            ("paint = 128", "paint = 0x80\n"),
            ("rate = 10_000", "rate=10000"),
        ):
            with self.subTest(source=before):
                self.assertTrue(same_structure(before, after))

    def test_different_trees_are_not_proof_of_correctness(self):
        for before, after in (("x=1", "x=True"), ("x=1", "x=1.0"),
                              ("x = n <= 1", "x = n < 1"), ("x=1", "x=0+1"),
                              ("name='x'", "name='X'")):
            self.assertFalse(same_structure(before, after))

    def test_inspection_has_no_execution_and_handles_unparseable_text(self):
        self.assertTrue(same_structure("raise RuntimeError()", "raise RuntimeError( )"))
        for text in ("", "x=", "x=1", "x=1\0", "x=1" + " " * MAX_TEXT_BYTES, "("*500 + ")"*500):
            self.assertFalse(same_structure("x=1", text))

    def test_hint_is_bound_to_original_edit(self):
        details = self.details()
        self.assertEqual(review_hint(details), "same_python_ast")
        for key in ("path", "before_digest", "after_digest", "replacement"):
            self.assertIsNone(review_hint(dict(details, **{key: "different"})))
        details["action_arguments"]["edit"]["replacement"] += " "
        self.assertIsNone(review_hint(details))

    def test_projection_never_changes_review_envelope_or_decision(self):
        original = dict(kind="workspace", status="pending", details=self.details(), review_digest="fixed")
        result = _ReviewRouter._public(deepcopy(original))
        self.assertEqual(result.pop("review_hint"), "same_python_ast")
        self.assertEqual(result, original)
        for change in (dict(status="approved"), dict(status="denied"), dict(status="expired"),
                       dict(kind="test"), dict(kind="github")):
            self.assertNotIn("review_hint", _ReviewRouter._public(dict(original, **change)))
