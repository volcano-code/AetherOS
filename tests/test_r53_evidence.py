import unittest
from aetheros.workbench.causal_evidence import Profile


def events(*lines, outcome=0, exc=None):
    rows = [[i, "line", ""] if type(i) is int else [i[0], "exception", i[1]] for i in lines]
    return dict(events=rows, value=["error", exc] if exc else ["value", outcome])


class Impact(unittest.TestCase):
    def test_slice_tracks_the_last_executed_definition_not_a_future_write(self):
        prog = "def f(x):\n    z=x\n    z=x+1\n    y=z*2\n    z=0\n    return y"
        p = Profile({"A": prog}, [events(2, 3, 4, 5, 6)], [["value", 4]], "wrong result")
        self.assertEqual(p.dependencies["A:6"], {"A:4"})
        self.assertEqual(p.dependencies["A:4"], {"A:3"})
        self.assertNotIn("A:2", p.relevant)
        self.assertNotIn("A:5", p.relevant)

    def test_retains_explaining_predicate_on_both_paths(self):
        p = Profile(
            {"A": "def f(x):\n    if not x:\n        return 0\n    return x"},
            [events(2, 3), events(2, 4, outcome=3)],
            [["value", False], ["value", 3]],
            "handle zero",
        )
        self.assertEqual(p.failed, [0])
        self.assertEqual(p.stable, [1])
        info = p.inspect("A:2", "branch")
        self.assertEqual(info["failed"], [0])
        self.assertEqual(info["stable"], [1])
        self.assertEqual(info["edges"], {"true": [0], "false": [1]})
        self.assertNotIn("A:4", p.ranked)
        self.assertIn("A:2", p.relevant)

    def test_caught_exception_is_not_directly_blameable(self):
        src = "def f(x):\n    try:\n        a=x()\n    except TypeError:\n        a=4\n    if (a and\n        other):\n        return a\n    return 0"
        p = Profile(
            {"A": src},
            [events(2, 3, (3, "TypeError"), 4, 5, 6, 7, (7, "NameError"), exc="NameError")],
            [["value", 4]],
            "bad name",
        )
        self.assertEqual(p.origins, {"A:6": {0}})
        self.assertEqual(p.ranked[0], "A:6")
        self.assertEqual(p.inspect("A:6", "exception")["exception"], ["NameError"])
        self.assertNotIn("A:8", p.ranked)
        self.assertIn("A:5", p.dependencies["A:6"])

    def test_dynamic_alias_across_loop_and_order(self):
        src = "def f(xs):\n    result=[]\n    pending=result\n    for x in xs:\n        pending.append(x)\n    return result"
        p = Profile({"A": src}, [events(2, 3, 4, 5, 4, 5, 4, 6)], [["value", [1]]], "wrong order")
        self.assertIn("A:5", p.dependencies["A:6"])
        self.assertIn("A:4", p.relevant)
        self.assertIn("A:5", p.repeated)
        self.assertEqual(p.inspect("A:4", "branch")["edges"], {"body": [0], "exhausted": [0]})

    def test_helper_relative_frame_and_explicit_default(self):
        p = Profile(
            dict(
                A="def outer(x):\n    return nested(x)", B="def nested(x=None):\n    return x or 0"
            ),
            [events(2, 4)],
            [["value", []]],
            "empty is a valid value",
        )
        self.assertIn("B:2", p.relevant)
        self.assertIn("default_none", p.inspect("B:2", "contract")["signals"])
        self.assertEqual(p.inspect("B:2", "data")["reads"], ["x"])
        self.assertEqual(p.inspect("A:2", "data")["calls"], ["B:2"])
        self.assertEqual(p.relationship("A:2", "B:2"), "callee")
        self.assertNotIn("A:4", p.ranked)

    def test_alias_call_needs_an_observed_helper_entry(self):
        src = dict(
            A="def get(x):\n    return lib.compute(x)", B="def run(x):\n    a=x\n    return a"
        )
        p = Profile(src, [events(2, 4, 5)], [["value", 9]], "forward", aliases={"B": "lib.compute"})
        self.assertEqual(p.inspect("A:2", "data")["calls"], ["B:2"])
        self.assertEqual(p.relationship("B:3", "A:2"), "caller")
        for rows, names in [(events(2, 5), {"B": "lib.compute"}), (events(2, 4, 5), {})]:
            p = Profile(src, [rows], [["value", 9]], "forward", aliases=names)
            self.assertNotIn("calls", p.inspect("A:2", "data"))

    def test_first_path_difference_and_the_unexecuted_branch(self):
        src = "def f(x):\n    if x<=1:\n        if x==0:\n            return False\n        return True\n    return None"
        p = Profile(
            {"A": src},
            [events(2, 3, 5, outcome=True), events(2, 3, 4, outcome=False)],
            [["value", False], ["value", False]],
            "zero and one agree",
        )
        self.assertEqual(
            p.contrast, [dict(at="A:3", failed=0, stable=1, taken="false", otherwise="true")]
        )
        self.assertEqual(p.inspect("A:2", "branch")["unseen"], ["false"])
        self.assertNotIn("A:6", p.ranked)

    def test_recursion_and_partial_parameter_forwarding(self):
        src = "def walk(node, root=True, *, visible=False):\n    if node:\n        return walk(node[0], visible=visible)\n    return root"
        p = Profile({"A": src}, [events(2, 3, 2, 4, outcome=True)], [["value", False]], "depth")
        self.assertEqual(p.inspect("A:3", "contract")["recursive_defaults"], ["root"])
        self.assertIn("recursive", p.signals["A:3"])

    def test_no_dynamic_claim_from_two_indistinguishable_errors(self):
        src = "def f(x):\n    try:\n        x[0]\n    except TypeError:\n        return x[1]"
        a = events(2, 3, (3, "TypeError"), 4, 5, (5, "TypeError"), exc="TypeError")
        p = Profile({"A": src}, [a], [["value", 42]], "error")
        self.assertEqual(p.origins, {})
        a["frames"] = [[5, {"x": "NoneType"}]]
        p = Profile({"A": src}, [a], [["value", 42]], "error")
        self.assertEqual(p.origins, {"A:5": {0}})
        self.assertEqual(p.inspect("A:5", "exception")["controls"], [["A:2", "handler"]])

    def test_reached_elif_and_ordering_contract(self):
        src = "def f(x):\n    if x==0:\n        return x\n    elif not x > 2:\n        return x\n    return None"
        p = Profile({"A": src}, [events(2, 4, 5, outcome=2)], [["value", None]], "ties")
        self.assertIn("A:4", p.ranked)
        self.assertIn("inclusive", p.signals["A:4"])

    def test_explicit_raise_vs_condition_and_string_evidence(self):
        src = "def f(x):\n    if x < 0:\n        raise ValueError\n    return x"
        p = Profile(
            {"A": src},
            [events(2, 3, (3, "ValueError"), exc="ValueError")],
            [["value", 1]],
            "negative",
        )
        self.assertEqual(p.focus(), ["A:2"])
        src = "def f(x):\n    if x:\n        yield f'#{x}'\n    yield '.'"
        p = Profile({"A": src}, [events(2, 3, 4, outcome="#ab.")], [["value", " #ab."]], "spacing")
        self.assertEqual(p.focus(), ["A:3"])

    def test_output_cardinality_distinguishes_zero_items_from_one_empty_item(self):
        p = Profile(
            {
                "A": "def f(xs):\n    if not xs:\n        yield tuple(xs)\n    else:\n        yield from xs"
            },
            [events(2, 3, outcome=[[]]), events(2, 5, outcome=[3])],
            [["value", []], ["value", [3]]],
            "empty case",
        )
        self.assertEqual(p.focus(), ["A:3"])
        self.assertEqual(p.surplus, {"A:3"})
        self.assertEqual(p.relationship("A:3", "A:2"), "control")
        self.assertEqual(p.relationship("A:2", "A:3"), "body")

    def test_text_boundary_does_not_blame_the_preceding_delimiter(self):
        src = "def f(x):\n    yield f'[{x}]'\n    yield '#b'"
        p = Profile({"A": src}, [events(2, 3, outcome="[x]#b")], [["value", "[x] #b"]], "spacing")
        self.assertEqual(p.focus(), ["A:3"])

    def test_missing_site_and_unreached_lines_not_offered(self):
        p = Profile(
            {"A": "def f(x):\n    return 1\n    return x"},
            [events(2)],
            [["value", 2]],
            "irrelevant",
        )
        self.assertEqual(p.ranked, ["A:2"])
        self.assertEqual(p.inspect("A:2", "branch")["edges"], {})
        with self.assertRaises(ValueError):
            p.inspect("A:3", "data")
        with self.assertRaises(ValueError):
            p.inspect("A:2", "untrusted")
