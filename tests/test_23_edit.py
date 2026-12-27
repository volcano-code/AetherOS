"""Native contracts use parent-relative, complete statements and a limited predicate edit."""

import unittest
from copy import deepcopy

from aetheros.workbench.local_repository import functions, Repository

SOURCE = """def lookup(path, name):
    key = name
    with open(path) as stream:
        values = read(stream)
    value = values.get(key)
    if value:
        publish(value)
    else:
        fail()
"""


def fixture(source=SOURCE):
    rev = "a" * 40
    code = source.encode()
    index = list(functions("service.py", code, rev))
    repo = Repository("services", rev, {"service.py": code}, index, [])
    return repo, index[0][0]


def change(at, new, op="replace"):
    return dict(at=str(at), op=op, new=new)


class BodyEdit(unittest.TestCase):
    def setUp(self):
        from aetheros.workbench import delivery_edit

        self.edit = delivery_edit.render
        self.repo, self.site = fixture()

    def test_none_check_does_not_move_or_duplicate_effectful_setup(self):
        code, modules, diff = self.edit(self.repo, self.site, [change(6, "if value is not None:")])
        self.assertEqual(
            modules["service.py"].decode(), SOURCE.replace("if value:", "if value is not None:")
        )
        self.assertEqual(code["A"] + "\n", modules["service.py"].decode())
        self.assertIn("+    if value is not None:", diff)
        self.assertIn("--- a/service.py", diff)

    def test_guard_prepends_without_replacing_any_sibling(self):
        repo, site = fixture(
            "def first(items):\n    if len(items) == 1:\n        return items[0]\n    return items[-1]\n"
        )
        _, modules, _ = self.edit(repo, site, [change(2, 'if not items:\n    return ""', "before")])
        self.assertEqual(
            modules["service.py"].decode().splitlines()[1:3],
            ["    if not items:", '        return ""'],
        )
        self.assertTrue(modules["service.py"].endswith(repo.files["service.py"].split(b"\n", 1)[1]))

    def test_narrow_fallback_refuses_new_reads_and_moved_effects(self):
        for raw in (
            [change(6, "if other is not None:")],
            [change(6, "if value() is not None:")],
            [change(6, "if value is not None:"), change(7, "publish(key)")],
            [change(6, "if value is not None:"), change(4, "values = leak(stream)")],
            [change(6, "if value is not None:"), change(6, "return False")],
            [change(6, "if value is not None:\n    send(value)")],
            [change(6, "if value is not None: # hidden\n    return", "before")],
            [change(1, "return None")],
            [change(6, "if value is not None:", "guess")],
            [dict(change(6, "if value is not None:"), path="tests/test_app.py")],
            [change(6, "if value:")],
            [],
        ):
            with self.subTest(raw=raw), self.assertRaises((SyntaxError, ValueError)):
                self.edit(self.repo, self.site, raw)

    def test_ignore_fake_coordinates_even_for_equal_code(self):
        for bad in (
            dict(self.site, symbol="bogus"),
            dict(self.site, end=7),
            dict(self.site, revision="f" * 40),
        ):
            with self.assertRaises(ValueError):
                self.edit(self.repo, deepcopy(bad), [change(6, "if value is not None:")])


class StructuredCorrection(unittest.TestCase):
    def test_retry_for_a_malformed_branch_inserts_one_guard(self):
        from aetheros.workbench import delivery_agent as agent

        text = "def peek(records):\n    if len(records) == 1:\n        return records[0]\n    return records[-1]\n"
        failures = [
            dict(error="compile_error", edits=[change(2, "if invalid :"), change(3, "return")])
        ]
        prompt = agent._prompt("peek fails on an empty sequence", text, None, failures)
        self.assertEqual(set(prompt["schema"]["properties"]), {"condition", "result"})
        self.assertIn("compile_error", prompt["context"])
        answer = {"condition": "not records", "result": "None"}
        raw = agent.decode(prompt, answer, text)
        self.assertEqual(raw, [change(2, "if not records:\n    return None", "before")])
        repo, site = fixture(text)
        from aetheros.workbench.delivery_edit import render

        self.assertIn(b"if not records", render(repo, site, raw)[1]["service.py"])
        for code in ("flag:\n    bad()", "value; other()", "x #", "(x:=3)", "lambda: x"):
            with self.assertRaises(ValueError):
                agent.decode(prompt, dict(answer, condition=code), text)

    def test_statement_retry_cannot_turn_a_new_call_into_an_approved_repair(self):
        from aetheros.workbench import delivery_agent as agent

        text = "def price(data):\n    return data[0]\n"
        errors = [dict(error="compile_error", edits=[change(2, "return")])]
        prompt = agent._prompt("price", text, None, errors)
        self.assertEqual(prompt["schema"]["properties"]["edits"]["maxItems"], 1)
        raw = [change("2", "return fetch()")]
        from aetheros.workbench.delivery_edit import render

        repo, site = fixture(text)
        with self.assertRaises(ValueError):
            render(repo, site, agent.decode(prompt, {"edits": raw}, text))


class Selection(unittest.TestCase):
    def test_diagnosis_has_local_predicates_not_test_or_full_body(self):
        from aetheros.workbench import delivery_agent as agent

        repo, site = fixture(SOURCE)
        prompt = agent._choose(repo, "Lookup fails for empty values", {"1": site})
        self.assertIn("if value", prompt["context"])
        self.assertIn("publish", prompt["context"])
        self.assertNotIn("publish(value)", prompt["context"])
        self.assertLess(len(prompt["context"].encode()), 5300)
        self.assertEqual(prompt["schema"]["properties"]["read_function"]["enum"], ["1"])


class BranchAttribution(unittest.TestCase):
    def test_retry_changes_only_the_condition_controlling_the_rejected_effect(self):
        from aetheros.workbench import delivery_agent as agent
        from aetheros.workbench.delivery_edit import render

        errors = [
            dict(error="protected_effect", edits=[change(7, "publish(other)"), change(9, "return")])
        ]
        prompt = agent._prompt("publish also empty values", SOURCE, None, errors)
        self.assertEqual(set(prompt["schema"]["properties"]), {"at", "condition"})
        self.assertEqual(prompt["schema"]["properties"]["at"]["enum"], ["6"])
        self.assertIn("Keep both branches unchanged", prompt["system"])
        answer = {"at": "6", "condition": "value is not None"}
        raw = agent.decode(prompt, answer, SOURCE)
        self.assertEqual(raw, [change(6, "if value is not None:")])
        repo, site = fixture()
        code, _, _ = render(repo, site, raw)
        self.assertIn("publish(value)", code["A"])
        for bad in ("other is not None", "value is not None or attempt()", "if True:\n    leak()"):
            with self.assertRaises(ValueError):
                render(repo, site, agent.decode(prompt, dict(answer, condition=bad), SOURCE))

    def test_rejected_effect_outside_any_conditional_is_not_relocated(self):
        from aetheros.workbench import delivery_agent as agent

        errors = [dict(error="protected_effect", edits=[change(2, "return")])]
        prompt = agent._prompt("read", SOURCE, None, errors)
        self.assertIn("edits", prompt["schema"]["properties"])

    def test_known_name_retry_can_only_choose_a_null_test_or_decline(self):
        from aetheros.workbench import delivery_agent as agent

        errors = [dict(error="unbound_local", edits=[change(6, "if value or value == '':")])]
        prompt = agent._prompt("Preserve all supplied values", SOURCE, None, errors)
        fields = prompt["schema"]["properties"]
        self.assertEqual(fields["condition"]["enum"], ["value is not None", "keep original"])
        raw = agent.decode(prompt, dict(at="6", condition="value is not None"), SOURCE)
        self.assertEqual(raw, [change(6, "if value is not None:")])
        # Every choice other than decline must pass the exact renderer that caused the retry.
        from aetheros.workbench.delivery_edit import render

        repo, site = fixture()
        for option in fields["condition"]["enum"][:-1]:
            render(repo, site, agent.decode(prompt, dict(at="6", condition=option), SOURCE))
        with self.assertRaises(ValueError):
            agent.decode(prompt, dict(at="6", condition="keep original"), SOURCE)
