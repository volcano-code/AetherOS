"""Code-completion noise exercises the real selection path. No generated code is run."""

import ast
from collections import Counter
import random
import unittest
import warnings

import test_r52_agent as agents


PHRASES = (
    "return x + y",
    "return x - y",
    "return (x + y)",
    "if x < y: return x",
    "return x * y if x else y",
    "x + y",
    "x - y",
    "A:2 | return x + y",
    "return x+z",
    "return int(y) + x",
    "return x + y + 1",
    "return x",
    "return x or 0",
    "x += y\nreturn x",
    "return x if x is not None else y",
    "return (x, y)[0]",
    "return (x / y) if y else x",
    "if x < y:",
    "return y + 0.5",
    'return f"{x}:{y}"',
)
NOISE = (
    "\n",
    " ",
    "\t",
    "\n    ",
    "# explanation",
    "(",
    ")",
    '"',
    ":",
    "\x60" * 3,
    "→",
    "⊕",
    "＋",
    "，",
    "return ",
    "#",
    "",
    "    ",
)


def vary(i, rng):
    text = PHRASES[i % len(PHRASES)]
    if i % 5 == 0:
        return text
    pos = rng.randrange(len(text) + 1)
    if i % 3 == 0:
        return text[:pos]
    return text[:pos] + rng.choice(NOISE) + text[pos + rng.randrange(3) :]


class NoisyCompletions(unittest.TestCase):
    def test_compile_and_deduplicate_across_three_rounds(self):
        rng = random.Random(151)
        tally = Counter()
        with warnings.catch_warnings():
            warnings.simplefilter("ignore", SyntaxWarning)
            for i in range(1000):
                scenario = agents.Correction()
                scenario.setUp()
                variants = [vary(i + delta, rng) for delta in (0, 5, 7)]
                with self.subTest(case=i):
                    replies = [agents.answer(s, ("x == y", s)) for s in variants]
                    # The dummy runner reports unchanged behavior, so no proposal may pass.
                    rows, submitted = scenario.solve(replies, [scenario.parent] * 3)
                    self.assertIsNone(submitted)
                    self.assertEqual(len(rows), 3)
                    self.assertEqual(len(scenario.programs), sum(r["executed"] for r in rows))
                    trees = set()
                    for text in scenario.programs:
                        compile(text, "selected", "exec")
                        tree = ast.dump(ast.parse(text))
                        self.assertNotIn(tree, trees)
                        trees.add(tree)
                    tally.update(r["error"] for r in rows)
        self.assertEqual(tally.total(), 3000)
        self.assertTrue(
            {
                "ineffective_output",
                "invalid_reply",
                "compile_error",
                "duplicate_rejection",
                "duplicate_ast",
            }
            <= tally.keys()
        )
