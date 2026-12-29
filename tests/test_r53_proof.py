"""A normal exit must imply a real assignment on both sides of an edit."""

from unittest import TestCase

from aetheros.workbench import atomic_edit as atom, causal_fragments as fragments
from aetheros.workbench import causal_proof as proof
from aetheros.workbench.causal_evidence import Profile
from aetheros.workbench.edit_policy import EditError
from test_r5_edit import fixture


PARENT = """def parse(raw):
    try:
        parsed = int(raw)  # 解析
    except ValueError:
        return raw
    return [str(i) for i in range(parsed)]
"""
RIGHT = "int(raw) if isinstance(raw, str) else raw"


def build(text=PARENT, value=RIGHT, *, standard=False):
    repo, refs = fixture({"numbers.py": text})
    sites = {"A": refs["parse"]}
    src = atom.sources(repo, sites)
    info = Profile(
        src,
        [
            {
                "events": [[2, "line", ""], [3, "line", ""], [3, "exception", "TypeError"]],
                "value": ["error", "TypeError"],
            }
        ],
        [["value", []]],
        "support parsed objects",
    )
    if standard:
        return fragments.compile_change(repo, sites, src, info, "A:3", value)
    return fragments.compile_change(repo, sites, src, info, "A:3", value, render=proof.build)


class GuardedAssignment(TestCase):
    def test_conversion_can_be_conditional_after_proof(self):
        for closing in ("return raw", "raise"):
            out = build(PARENT.replace("return raw", closing))
            self.assertEqual(
                out["modules"]["numbers.py"].decode(),
                PARENT.replace("return raw", closing).replace("int(raw)", RIGHT),
            )
            self.assertIn("normal_assignment", out["repairs"])
            self.assertIn("-        parsed = int(raw)  # 解析", out["diff"])

    def test_handler_can_fall_through_only_with_a_binding(self):
        assigned = PARENT.replace("return raw", "parsed = 0")
        build(assigned, standard=True)
        with self.assertRaisesRegex(EditError, "unexpected_scope_fallback"):
            build(assigned)
        for tail in (
            "pass",
            "if raw:\n            return raw",
            "if raw:\n            parsed = 0",
            "return parsed",
        ):
            with self.subTest(tail=tail), self.assertRaises(EditError):
                build(PARENT.replace("return raw", tail))

    def test_unknown_scope_and_observable_changes_are_not_reopened(self):
        for text in (
            PARENT.replace("ValueError:", "ValueError as exc:"),
            PARENT.replace("    return [", "    finally:\n        pass\n    return ["),
            PARENT.replace("parse(raw)", "parse(raw, isinstance)"),
            PARENT + "\nstr = int\n",
        ):
            with self.subTest(text=text), self.assertRaises(EditError):
                build(text)

    def test_only_the_original_conversion_or_its_argument_may_be_returned(self):
        for text in (
            "int(raw) if isinstance(raw, str) else 0",
            "int(raw) if isinstance(raw, str) else parsed",
            "int(str(raw)) if isinstance(raw, str) else raw",
            "int(raw) if isinstance(raw, str) else raw.attr",
            "int(raw) if unknown(raw, str) else raw",
            "int(raw) if not raw else raw",
            "raw = int(raw) if isinstance(raw, str) else raw",
        ):
            with self.subTest(text=text), self.assertRaises(EditError):
                build(value=text)

    def test_proof_cannot_authorize_another_statement_or_a_stale_target(self):
        repo, refs = fixture({"numbers.py": PARENT})
        site = refs["parse"]
        allowed = {"op": "replace", "at": "A:3", "new": "parsed = " + RIGHT}
        for edits in (
            [allowed, dict(at="A:6", op="replace", new="return raw")],
            [dict(allowed, new=allowed["new"] + "\nreturn raw")],
            [dict(allowed, op="before")],
            [dict(allowed, new="other = " + RIGHT)],
        ):
            with self.subTest(edits=edits), self.assertRaises(EditError):
                proof.render(repo, {"A": site}, edits)
        with self.assertRaises((ValueError, EditError)):
            proof.render(repo, {"A": dict(site, sha256="0" * 64)}, [allowed])
