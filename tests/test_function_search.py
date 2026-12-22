"""Function retrieval on synthetic authorized parents. No model or repository needed."""

import json
import unittest

from aetheros.history.function_search import search
from aetheros.history.pair_agent import View, excerpt
from aetheros.history.pair_edit import render

REV = "b" * 40
PATH = "src/lib/transport.py"
FILES = {
    PATH: b"""class Device:
    def refresh(self):
        return 10

class Printer(Device):
    def refresh(self):
        return super().refresh() + 7
""",
    "src/lib/monitor.py": b"""def log():
    return 'refresh refresh refresh refresh'

async def status():
    return 'active'
""",
}


class FunctionSearch(unittest.TestCase):
    def test_override_is_readable_and_editable(self):
        task = View(FILES, REV, "Printer.refresh", PATH)
        result = search(FILES, REV, task.issue)
        first = result[0]
        self.assertEqual(first["symbol"], "Printer.refresh")
        self.assertEqual(first["function_start"], 6)
        self.assertIn("def refresh", excerpt(task, first))
        output, _ = render(FILES[PATH], first, json.dumps(
            {"action": "edit", "before": "+ 7", "replacement": "+ 8"}))
        self.assertIn(b" + 8", output)
        self.assertEqual(result, search(dict(reversed(FILES.items())), REV, task.issue))
        self.assertEqual(result[:1], search(FILES, REV, task.issue, k=1))

    def test_body_after_long_doc_and_async_definition(self):
        source = 'def explode(n):\n    """' + 'α' * 1800 + '"""\n    return n // 17\n'
        files = {PATH: source.encode()}
        hit, = search(files, REV, "explode number")
        code = excerpt(View(files, REV, "", PATH), hit)
        self.assertLessEqual(len(code.encode()), 1024)
        self.assertIn("return n", code)
        self.assertEqual(search(FILES, REV, "active status")[0]["symbol"], "status")

    def test_typo_and_no_overlap(self):
        self.assertFalse(search(FILES, REV, "refrehs", hybrid=False))
        self.assertIn("refresh", search(FILES, REV, "refrehs")[0]["symbol"])
        self.assertFalse(search(FILES, REV, "zxqwzzz"))
        self.assertFalse(search({PATH: b"x = 3\n"}, REV, "assignment"))

    def test_dense_is_optional_and_invalid_embeddings_do_not_fall_back(self):
        def local(texts):
            return [[1, 0] if "status" in s or s == "phantom" else [0, 1] for s in texts]

        self.assertEqual(search(FILES, REV, "phantom", embed=local)[0]["symbol"], "status")
        for vec in ([], [0, 0], [True, False], [float("nan")]):
            with self.assertRaises(ValueError):
                search(FILES, REV, "refresh", embed=lambda texts: [vec] * len(texts))

    def test_outside_snapshot_and_invalid_requests(self):
        for name in ("src/tests/check.py", "src/foo/../oops.py", "src/secret.py", "/foo.py"):
            with self.assertRaises(ValueError):
                search({name: FILES[PATH]}, REV, "device")
        for query, count in (("", 3), ("test", False), ("abc", 0), ("a" * 4097, 3)):
            with self.assertRaises(ValueError):
                search(FILES, REV, query, k=count)
        with self.assertRaises(ValueError):
            search(FILES, "broken", "refresh")

    def test_overloads_are_skipped_and_calls_are_not_executed(self):
        raw = (b'raise RuntimeError("module side effect")\n'
               b'@typing.overload\ndef normalize(x): ...\n'
               b'def normalize(x):\n    return str(x)\n')
        hit, = search({PATH: raw}, REV, "normalize")
        self.assertEqual(hit["function_start"], 4)

    def test_match_in_middle_of_long_function_keeps_exact_lines(self):
        line = "    offset += 1\n"
        source = "def measure(offset):\n" + 100 * line + "    repair_signal = offset\n" + 100 * line
        files = {PATH: source.encode()}
        hit, = search(files, REV, "repair signal")
        text = excerpt(View(files, REV, "", PATH), hit)
        self.assertIn("repair_signal", text)
        self.assertLessEqual(len(text.encode()), 1024)
        self.assertEqual(hit.keys(), {"start", "end", "sha256", "symbol", "function_start",
                                     "revision", "path"})

    def test_optional_dense_query_rejects_dimension_drift(self):
        def wrong_shape(texts):
            return [[1, 0] if t == "device" else [1] for t in texts]

        with self.assertRaises(ValueError):
            search(FILES, REV, "device", embed=wrong_shape)
        with self.assertRaises(ValueError):
            search(FILES, REV, "device", hybrid=False, embed=wrong_shape)
