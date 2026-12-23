"""A failed probe can justify changing location, never changing the main score."""
from types import SimpleNamespace
import unittest

from aetheros.history import eleven_revisit as dev


ORIGINAL = """    def copy(self):
        x = Store(self.count)
        x.primary = self.primary.copy()
        x.secondary = self.secondary
        x._private = self._private
        return x"""
OTHER = """    def resolve(self, name):
        if name in self.primary:
            return self.primary[name]
        else:
            return None"""
TEXT = "class Store:\n" + ORIGINAL + "\n" + OTHER + "\n"
FILE = "src/example.py"
FIRST = dict(symbol="Store.copy", start=2, end=7, function_start=2, path=FILE,
             revision="1"*40, sha256=dev.digest(ORIGINAL.encode()))
NEXT = dict(FIRST, symbol="Store.resolve", start=8, end=12, function_start=8,
            sha256=dev.digest(OTHER.encode()))


def sample():
    return dict(arm="q8", case="synthetic", trace=dict(paths=[[(FILE, "resolve", 8, 9, "line")]]),
                decision=dict(selected=FIRST, candidates=[FIRST, NEXT], status="public_failed",
                              used_trace=True, feedback=dict(executed=True),
                              attempts=[dict(origin="edit", reason="no_effect"),
                                        dict(origin="correct", reason="duplicate_ast")]))


class RevisitTest(unittest.TestCase):
    def test_only_repeated_effectless_edits_qualify(self):
        parent = dict(examples=[dict(passed=False)])
        self.assertEqual(dev.alternate(sample(), parent), NEXT)
        self.assertIsNone(dev.alternate(sample(), dict(examples=[dict(passed=True)])))
        for change in (dict(used_trace=False), dict(status="proposed"), dict(feedback=dict(executed=False)),
                       dict(attempts=[]), dict(candidates=[FIRST, dict(NEXT, symbol="Other.resolve")]),
                       dict(candidates=[FIRST, dict(NEXT, revision="0"*40)])):
            row = sample()
            row["decision"].update(change)
            self.assertIsNone(dev.alternate(row, parent))

    def test_retain_precedence_and_fallback(self):
        entry, = dev.choices(ORIGINAL, OTHER, NEXT)
        self.assertEqual(entry["field"], "secondary")
        module, diff = dev.render(SimpleNamespace(files={FILE: TEXT.encode()}), NEXT, entry)
        new = module.decode()
        self.assertEqual(new, TEXT.replace("        else:", "        elif name in self.secondary:\n"
                                                              "            return self.secondary[name]\n        else:"))
        self.assertIn(b"+        elif name in self.secondary:", diff)
        self.assertFalse(dev.choices(ORIGINAL, OTHER.replace(" in ", " not in "), NEXT))
        self.assertFalse(dev.choices(ORIGINAL, OTHER.replace("return self.primary[name]", "return 1"), NEXT))
        self.assertFalse(dev.choices(ORIGINAL.replace("self.primary", "self.different"), OTHER, NEXT))

    def test_reject_unexpected_effect_or_lost_return(self):
        entry, = dev.choices(ORIGINAL, OTHER, NEXT)
        for bad in (entry["new"].replace("return self.secondary[name]", "return self.clear()"),
                    entry["new"].replace("else:", "else:\n    return 7")):
            with self.assertRaises(ValueError):
                dev.render(SimpleNamespace(files={FILE: TEXT.encode()}), NEXT, dict(entry, new=bad))

    def test_refuse_model_code_in_place_of_menu_number(self):
        spec = dev.ten_model.obj(choice=dict(type="string", enum=["0", "1"]))
        for choice in ("2", "-1", "01", "x()", 1, False):
            with self.assertRaises(ValueError):
                dev.ten_model.validate(spec, dict(choice=choice))
        dev.ten_model.validate(spec, dict(choice="0"))

    def test_abstention_cannot_acquire_a_grade(self):
        case = SimpleNamespace(key="synthetic")
        row = dict(arm="q8", case=case.key, decision=dict(status="abstain"))
        jobs = [(case, row, None, None)]
        report = dev.judge(None, jobs, "b"*64)
        self.assertEqual(report["grades"]["q8-synthetic"], dict(grade=None, status="abstain"))
        with self.assertRaisesRegex(ValueError, "different development grades"):
            dev.judge(None, jobs, "a"*64, report)
