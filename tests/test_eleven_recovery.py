"""Abstain when a second ineffective use does not point to a unique alternative."""
import json
import unittest

from aetheros.history.eleven_recovery import select


OTHER = """def get(self, key):
    if key in self.values:
        return self.values[key]
    return None"""
FIRST = dict(reason="no_effect", executed=True, previous=json.dumps([dict(new="x.items = self.items.copy()")]))
FAILED = dict(status="public_failed", reason="no_effect", attempts=[dict(operation=dict(field="items"))])
MENU = [dict(field=f) for f in ("items", "saved", "values_original", "all_values")]


class RecoveryTest(unittest.TestCase):
    def test_unique_sibling(self):
        self.assertEqual(select(FAILED, FIRST, OTHER, MENU), MENU[2])
        self.assertEqual(select(FAILED, FIRST, OTHER, list(reversed(MENU))), MENU[2])
        self.assertIsNone(select(FAILED, FIRST, OTHER, MENU+[dict(field="values_default")]))
        self.assertIsNone(select(FAILED, FIRST, OTHER, MENU[1:]))
        self.assertIsNone(select(FAILED, FIRST, OTHER.replace("self.values", "self.other"), MENU))

    def test_skip_unknown_successful_or_unexecuted_prior(self):
        for change in (dict(executed=False), dict(reason="partial"), dict(previous="["),
                       dict(previous="[]"), dict(previous='[{"new":"x.items = y.items"}]'),
                       dict(previous='[{"new":"x = self.items or self.values_original"}]')):
            self.assertIsNone(select(FAILED, dict(FIRST, **change), OTHER, MENU))
        for change in (dict(status="proposed"), dict(reason="partial"), dict(attempts=[])):
            self.assertIsNone(select(dict(FAILED, **change), FIRST, OTHER, MENU))
