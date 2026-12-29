"""Line-level evidence must survive continuations, early exits, handlers and loops."""

from textwrap import dedent
import unittest
from aetheros.workbench.causal_flow import Flow


def graph(text):
    return Flow({"A": dedent(text).strip()})


class Control(unittest.TestCase):
    def test_loop_else_and_early_exits(self):
        flow = graph("""
        def sample(xs):
            n = 0
            for x in xs:
                if x == 0:
                    continue
                if x < 0:
                    break
                n += x
            else:
                return n
            return -1
        """)
        for site, verb, target in [
            (3, "body", 4),
            (3, "exhausted", 10),
            (4, "false", 6),
            (5, "continue", 3),
            (7, "break", 11),
            (8, "next", 3),
        ]:
            self.assertIn((verb, f"A:{target}"), flow.links[f"A:{site}"])
        self.assertNotIn(("next", "A:10"), flow.links["A:7"])
        self.assertEqual(flow.points["A:8"].reads, ("n", "x"))
        self.assertEqual(flow.points["A:10"].controls, (("A:3", "exhausted"),))
        self.assertEqual(flow.points["A:8"].writes, ("n",))

    def test_exception_before_else_finally_and_abrupt_exits(self):
        flow = graph("""
        def run(source):
            try:
                result = source()
            except ValueError as problem:
                return str(problem)
            else:
                result += 1
            finally:
                close()
            return result
        """)
        self.assertIn(("error", "A:4"), flow.links["A:3"])
        self.assertIn(("next", "A:7"), flow.links["A:3"])
        self.assertIn(("return", "A:9"), flow.links["A:5"])
        self.assertNotIn(("next", "A:7"), flow.links["A:5"])
        self.assertNotIn(("error", "A:4"), flow.links["A:7"])
        self.assertIn(("next", "A:10"), flow.links["A:9"])
        self.assertEqual(flow.points["A:4"].writes, ("problem",))
        self.assertIn(("A:2", "finally"), flow.points["A:9"].controls)

    def test_match_guard_falls_through_and_bindings(self):
        flow = graph("""
        def pick(x):
            match x:
                case [a] if a > 0:
                    return a
                case _:
                    return 0
        """)
        self.assertIn(("case", "A:3"), flow.links["A:2"])
        self.assertIn(("miss", "A:5"), flow.links["A:3"])
        self.assertIn(("match", "A:4"), flow.links["A:3"])
        self.assertEqual(flow.points["A:3"].writes, ("a",))
        self.assertNotIn("A:3", flow.editable)

    def test_join_offsets_scopes_and_parallel_bindings(self):
        source = "def f(x):\n    a, b = x\n    if (a and\n            b):\n        return child(a)\n    return b"
        helper = "def child(n):\n    def inner(y):\n        return y + n\n    return inner(n)"
        flow = Flow(dict(B=helper, A=source))
        self.assertEqual(flow.site(4), "A:3")
        self.assertEqual(flow.site(8), "B:2")
        self.assertIsNone(flow.site(9))
        self.assertIsNone(flow.site(11))
        self.assertEqual(flow.points["A:2"].writes, ("a", "b"))
        self.assertEqual(flow.points["A:3"].reads, ("a", "b"))
        self.assertNotIn("B:3", flow.editable)
        self.assertIn("short_circuit", flow.points["A:3"].signals)
        self.assertNotIn("y", flow.points["B:2"].reads)

    def test_mutation_and_lazy_generator(self):
        flow = graph("""
        def emit(items):
            out = []
            for x in items:
                out.append(x)
                yield out[-1]
        """)
        self.assertEqual(flow.points["A:4"].writes, ("out",))
        self.assertIn("mutation", flow.points["A:4"].signals)
        self.assertIn("yield", flow.points["A:5"].signals)
        self.assertIn(("next", "A:3"), flow.links["A:5"])

    def test_same_line_is_not_a_unique_edit_site(self):
        flow = graph("""
        def paired(row):
            x = row[0]; y = row[1]
            return x + y
        """)
        self.assertIsNone(flow.site(2))
        self.assertNotIn("A:2", flow.editable)
