import unittest

from aetheros.workbench import causal_edit as edits
from aetheros.workbench.edit_policy import EditError
from test_r5_edit import fixture


class Statement(unittest.TestCase):
    def apply(self, source, python, op="replace"):
        repo, sites = fixture({"budget.py": source + "\n"})
        return edits.build(
            repo, {"A": sites["quota"]}, {"A": source}, {"at": "A:2", "python": python, "op": op}
        )["code"]["A"]

    def test_multiline_boolean_replacement_keeps_body_and_full_else(self):
        src = "def quota(x, y):\n    if (x and\n            y):  # 注释\n        return x\n    else:\n        return y"
        result = self.apply(src, "if x or y:")
        self.assertEqual(result, src.replace("x and\n            y", "x or y"))

    def test_colon_and_comment_on_a_loop(self):
        src = "def quota(xs):\n    while len(xs) > 1:  # size\n        xs.pop()\n    return xs"
        self.assertEqual(self.apply(src, "while len(xs) > 2:"), src.replace("> 1", "> 2"))

    def test_predicate_edit_rejects_block_injection_wrong_header_and_constants(self):
        src = "def quota(x):\n    if x: # comment\n        return 0\n    return 1"
        for text in (
            "if x: return 3",
            "if True:",
            "while x:",
            "if x: pass\nif x:",
            "if foo(x):",
            "if x:",
        ):
            with self.subTest(text=text), self.assertRaises(EditError):
                self.apply(src, text)

    def test_early_exit_in_a_generator_is_allowed_only_without_a_value(self):
        src = "def quota(x):\n    yield x"
        self.assertIn("if not x:", self.apply(src, "if not x: return", "before"))
        with self.assertRaises(EditError):
            self.apply(src, "if not x: return 42", "before")

    def test_guarded_raise_insertion_and_rejection(self):
        src = "def quota(x):\n    return x"
        self.assertIn("if x < 0:", self.apply(src, "if x < 0: raise ValueError", "before"))
        for text in (
            "return 0",
            "if True: return x",
            "if x: x += 1",
            "if x: return x\nx=0",
            "if x: return x",
        ):
            with self.subTest(text=text), self.assertRaises(EditError):
                self.apply(src, text, "before")

    def test_loop_can_only_tighten_one_boundary_without_touching_effects(self):
        src = "def quota(xs):\n    while xs and not xs[-1] > 2:\n        xs.pop()\n    return xs"
        self.assertIn("xs and xs[-1] < 2", self.apply(src, "while xs and xs[-1] < 2:"))
        for condition in [
            "xs[-1] < 2",
            "xs and xs[-1] <= 5",
            "xs and xs[0] < 2",
            "xs and xs.pop() < 2",
            "xs and xs[-1] > 2",
            "xs or xs[-1] < 2",
        ]:
            with self.subTest(cond=condition), self.assertRaises(EditError):
                self.apply(src, "while " + condition + ":")
        repo, refs = fixture({"budget.py": src + "\n"})
        with self.assertRaises(EditError):
            edits.render(
                repo,
                {"A": refs["quota"]},
                [dict(at="A:2", op="replace", new="while xs and xs[-1] < 2:\n    xs.clear()")],
            )

    def test_extra_tie_check_must_be_conjunctive_and_reuse_the_same_operands(self):
        src = "def quota(xs):\n    while xs and not xs[-1] > 2:\n        xs.pop()\n    return xs"
        tight = "while xs and not xs[-1] > 2 and xs[-1] != 2:"
        self.assertIn("!= 2", self.apply(src, tight))
        for bad in (
            tight.replace("and xs[", "or xs["),
            tight.replace("!= 2", "!= 3"),
            tight.replace("!= 2", "!= f()"),
        ):
            with self.assertRaises(EditError):
                self.apply(src, bad)

    def test_none_fallback_keeps_existing_provider(self):
        src = "def quota(items=None):\n    return list(items or get_default())"
        with self.assertRaisesRegex(EditError, "lost_default_provider"):
            self.apply(src, "return list(items or [])")
        self.assertIn(
            "is None", self.apply(src, "return list(get_default() if items is None else items)")
        )

    def test_model_omits_operation_while_retaining_original_suite(self):
        source = "def quota(x):\n    if x > 0:\n        return x\n    return 0"
        patch, _ = edits.normalize({"A": source}, dict(at="A:2", python="if x >= 0: return x"))
        self.assertEqual(patch["new"], "if x >= 0:\n    return x")
        patch, _ = edits.normalize(
            {"A": source}, dict(at="A:4", python="if x == 0: raise ValueError")
        )
        self.assertEqual(patch["op"], "before")
        with self.assertRaises(EditError):
            edits.normalize({"A": source}, dict(at="A:2", python="if x >= 0: return 42"))

    def test_elif_chain_preserves_neighbours_comments_and_else(self):
        source = "def quota(x):\n    if x < 0:\n        return -1\n    elif (x ==\n          3):  # keep\n        return 1\n    elif x > 3:\n        return 2\n    else:\n        return 0"
        repo, sites = fixture({"budget.py": source + "\n"})
        candidate = edits.build(
            repo, {"A": sites["quota"]}, {"A": source}, dict(at="A:4", python="elif x <= 3:")
        )
        self.assertEqual(candidate["code"]["A"], source.replace("x ==\n          3", "x <= 3"))
        self.assertEqual(candidate["edits"][0]["at"], "A:2")
        for py in ("else:", "elif x: return 2", "elif True:", "if x: pass\nif x:"):
            with self.subTest(text=py), self.assertRaises(EditError):
                edits.build(repo, {"A": sites["quota"]}, {"A": source}, dict(at="A:7", python=py))

    def test_only_fallthrough_paths_contribute_to_name_availability(self):
        src = "def quota(x):\n    try:\n        amount = int(x)\n    except ValueError:\n        return -1\n    if amount < 1:\n        return 0\n    return amount"
        repo, sites = fixture({"budget.py": src + "\n"})
        reply = dict(at="A:6", python="if amount < 0:")
        result = edits.build(repo, {"A": sites["quota"]}, {"A": src}, reply)
        self.assertEqual(result["code"]["A"], src.replace("amount < 1", "amount < 0"))
        self.assertIn("normal_exit", result["repairs"])
        self.assertEqual(
            edits.render(repo, {"A": sites["quota"]}, result["edits"])[2], result["diff"]
        )
        for code in ("if missing < 0:", "if amount < 0: return x", "if True:", "if other(amount):"):
            with self.assertRaises(EditError):
                edits.build(repo, {"A": sites["quota"]}, {"A": src}, dict(reply, python=code))
        for old in [
            src.replace("return -1", "pass"),
            src.replace("return -1", "fallback = 0"),
            src.replace("amount = int(x)", "if x: amount = int(x)"),
        ]:
            repo, sites = fixture({"budget.py": old + "\n"})
            with self.assertRaises(EditError):
                edits.build(repo, {"A": sites["quota"]}, {"A": old}, reply)

    def test_utf8_offset_roundtrip(self):
        src = "def quota(数):\n    if 数 > 3: # 二\n        return 1\n    return 2"
        self.assertEqual(self.apply(src, "if 数 >= 3:"), src.replace("数 >", "数 >="))
