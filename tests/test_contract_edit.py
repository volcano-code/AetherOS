"""Synthetic contract transforms. Never run generated Python on the host."""

import ast
import difflib
import unittest

from aetheros.history import contract_edit
from aetheros.history.snapshot import digest


ORDER = """def order(left, right):
    if left < right:
        return -1
    elif right > left:  # keep > in this comment
        return 1
    else:
        return 0
"""
PARSE = """import json

def parse(raw, fallback) -> dict[str, object] | None:
    try:
        return json.loads(raw)  # first
    except ValueError:
        if fallback:
            return json.loads(fallback)
        return None
"""
SCALE = """def resize(dimensions, size):
    width, height = dimensions
    if width < height:
        height = round((height / width) * size)
        width = size
    elif height > width:
        width = round((width / height) * size)
        height = size
    return width, height
"""
EXTRACT = """import json
import re

def parse(raw) -> list[int] | None:
    found = re.search(r'(.*)', raw, flags=re.S | re.I)
    if found:
        return json.loads(found.group(1))
    return None
"""
COMPARE = dict(action="compare", line="4", value="<", failed_assumption="Repeated branch.")
GUARD = dict(action="guard", line="5", value="dict", failed_assumption="Wrong container type.")


def render(source, answer, *, first=None, start=None, end=None, symbol=None, **fields):
    lines = source.splitlines()
    first = first or next(i for i, line in enumerate(lines, 1) if line.strip().startswith("def "))
    start, end = start or first, end or len(lines)
    name = symbol or lines[first-1].split("def ")[1].split("(")[0]
    cite = dict(path="src/fixture.py", symbol=name, revision="1"*40, function_start=first,
                start=start, end=end, sha256=digest("\n".join(lines[start-1:end]).encode()))
    return contract_edit.render(source.encode(), cite | fields, answer)


class ContractEditTests(unittest.TestCase):
    def test_swapped_or_direct_redundancy_both_directions(self):
        for first, second, value in (("left < right", "right > left", "<"),
                                     ("left > right", "right < left", ">"),
                                     ("left < right", "left < right", ">"),
                                     ("left > right", "left > right", "<")):
            with self.subTest(first=first, second=second):
                source = ORDER.replace("if left < right:", f"if {first}:").replace(
                    "elif right > left:", f"elif {second}:")
                old = second.split()[1]
                expected = source.replace("elif " + second, "elif " + second.replace(old, value))
                module, patch = render(source, COMPARE | dict(value=value))
                self.assertEqual(module.decode(), expected)
                self.assertEqual(patch.decode(), "".join(difflib.unified_diff(
                    source.splitlines(True), expected.splitlines(True),
                    "a/src/fixture.py", "b/src/fixture.py")))
                self.assertIn("else:\n        return 0", module.decode())

    def test_direct_parent_in_longer_chain_with_utf8_columns(self):
        source = ORDER.replace("left", "左").replace("right", "右").replace(
            "    if 左", "    if 左 is None:\n        return 0\n    elif 左")
        candidate, _ = render(source, COMPARE | dict(line="6"))
        self.assertEqual(candidate.decode(), source.replace("右 > 左", "右 < 左"))

    def test_reject_wrong_direction_nonredundant_and_ambiguous_comparisons(self):
        for value in (">", "<=", "==", " < ", "1", "< other()"):
            with self.subTest(value=value), self.assertRaises(ValueError):
                render(ORDER, COMPARE | dict(value=value))
        for condition in ("right < left", "left > right", "left <= right", "right > third",
                          "left < right < third", "left.x < right", "f(left) < right",
                          "left < right and check()", "(x := left) < right", "left < left"):
            with self.subTest(condition=condition), self.assertRaises(ValueError):
                render(ORDER.replace("right > left", condition), COMPARE | dict(value=">"))
        with self.assertRaises(ValueError):
            render(ORDER.replace("elif right", "if right"), COMPARE)
        nested = ORDER.split("    elif")[0] + "    else:\n        if right > left:\n            return 1\n"
        with self.assertRaises(ValueError):
            render(nested, COMPARE | dict(line="5"))

    def test_reject_writes_calls_or_extra_statements_in_affected_branch(self):
        for branch in ("x = 1", "return act()", "return (x := 1)", "write()\n        return 1",
                       "return 1; save()", "obj.x += 1", "return obj.value"):
            with self.subTest(branch=branch), self.assertRaises(ValueError):
                render(ORDER.replace("return 1", branch), COMPARE)

    def test_scaled_pair_changes_one_token_and_preserves_writes(self):
        case = COMPARE | dict(line="6")
        candidate, diff = render(SCALE, case)
        self.assertEqual(candidate.decode(), SCALE.replace("height > width", "height < width"))
        self.assertEqual([line for line in diff.splitlines() if line.startswith(b"+ ")],
                         [b"+    elif height < width:"])
        reversed_pair = SCALE.replace("width < height", "height > width")
        result, _ = render(reversed_pair, case)
        self.assertEqual(result.decode(), reversed_pair.replace("elif height >", "elif height <"))
        inline = ("def fit(a, b, target):\n"
                  "    if a < b: b = round(b/a * target); a = target\n"
                  "    elif b > a: a = round(a/b * target); b = target\n"
                  "    return a, b\n")
        self.assertEqual(render(inline, COMPARE | dict(line="3"))[0].decode(),
                         inline.replace("elif b >", "elif b <"))

    def test_reject_asymmetric_or_ambiguous_assignments(self):
        for old, new in (("height = size", "height = 1"), ("height = size", "obj.height = size"),
                         ("height = size", "height = size; log()"),
                         ("width / height", "height / width"), (" * size)", " * other)"),
                         ("width = round", "height = round"), ("width = round", "width = cast"),
                         ("dimensions, size", "dimensions, size, round"),
                         ("width, height = dimensions", "width = dimensions"),
                         ("width, height = dimensions", "width, height = dimensions; size = 7"),
                         ("dimensions, size", "dimensions, other")):
            with self.subTest(new=new), self.assertRaises(ValueError):
                render(SCALE.replace(old, new), COMPARE | dict(line="6"))
        with self.assertRaises(ValueError):
            render("round = custom\n" + SCALE, COMPARE | dict(line="7"))

    def test_guard_preserves_unique_regex_result_and_single_evaluation(self):
        for group in ("0", "1"):
            source = EXTRACT.replace("group(1)", f"group({group})")
            result, _ = render(source, GUARD | dict(line="7", value="list"))
            self.assertEqual(result.count(b"re.search("), 1)
            self.assertEqual(result.count(b".group("), 1)
            self.assertEqual(result.count(b"json.loads("), 1)
            self.assertIn(f"_parsed_json = json.loads(found.group({group}))".encode(), result)
            self.assertIn(b"return _parsed_json if isinstance(_parsed_json, list) else None", result)

    def test_top_level_search_pairs_can_reuse_the_match_name(self):
        source = EXTRACT.replace("    return None", """    found = re.search('next', raw)
    if found:
        try:
            return json.loads(found.group(0))
        except ValueError:
            pass
    return None""")
        answer = GUARD | dict(line="7", value="list")
        result = render(source, answer)[0].decode()
        self.assertEqual(result.count("found = re.search"), 2)
        self.assertEqual(result.count("json.loads(found.group("), 2)
        self.assertEqual(result.count("isinstance(_parsed_json, list)"), 2)
        for old, new in (("re.search('next'", "other.search('next'"),
                         ("    if found:\n        try:", "    if raw:\n        try:"),
                         ("    if found:\n        try:", "    pass\n    if found:\n        try:"),
                         ("        try:", "        found = raw\n        try:"),
                         ("        try:", "        found = re.search('x', raw)\n        try:"),
                         ("    return None", "    return json.loads(found.group(0))"),
                         ("found.group(0)", "found.group(2)"),
                         ("    found = re.search('next'", "    if raw:\n        found = re.search('next'")):
            with self.subTest(new=new), self.assertRaises(ValueError):
                render(source.replace(old, new), answer)

    def test_reject_group_from_nonstandard_or_ambiguous_match(self):
        for old, new in (("import re", "import fake as re"), ("import re", "import re as re"),
                         ("re.search", "re.match"), ("re.search", "helper.search"),
                         ("raw, flags", "read(), flags"), ("re.S | re.I", "get_flags()"),
                         ("parse(raw)", "parse(raw, found)"), ("parse(raw)", "parse(raw, re)"),
                         ("found.group(1)", "found.group(True)"), ("group(1)", "group(2)"),
                         ("group(1)", "group(key)"), ("group(1)", "group(1).strip()"),
                         ("found.group", "other.group"), ("found.group", "fake().group"),
                         ("if found:", "found = other\n    if found:"),
                         ("if found:", "found.group = fake\n    if found:"),
                         ("found = re.search", "if raw:\n        found = re.search"),
                         ("import re", "import re\nre.search = fake")):
            source = EXTRACT.replace(old, new)
            line = next(i for i, row in enumerate(source.splitlines(), 1) if "return json.loads" in row)
            with self.subTest(new=new), self.assertRaises(ValueError):
                render(source, GUARD | dict(line=str(line), value="list"))

    def test_guard_all_direct_returns_once_and_preserve_exception_handler(self):
        expected = PARSE
        for arg, indent in (("raw", 8), ("fallback", 12)):
            expected = expected.replace(f"return json.loads({arg})", f"_parsed_json = json.loads({arg})")
            suffix = "  # first" if arg == "raw" else ""
            anchor = f"_parsed_json = json.loads({arg})" + suffix
            expected = expected.replace(anchor, anchor + "\n" + " "*indent
                                        + "return _parsed_json if isinstance(_parsed_json, dict) else None")
        for line in ("5", "8"):
            module, diff = render(PARSE, GUARD | dict(line=line))
            self.assertEqual(module.decode(), expected)
            self.assertEqual(module.count(b"json.loads("), 2)
            self.assertEqual(diff.count(b"+        "), 4)

    def test_list_contract_reuses_no_existing_names(self):
        source = PARSE.replace("dict[str, object]", "list[dict[str, object]]").replace(
            "raw, fallback", "raw, fallback, _parsed_json") + "\n_parsed_json_ = 5\n"
        module, _ = render(source, GUARD | dict(value="list"), end=9)
        stores = [n.id for n in ast.walk(ast.parse(module).body[1])
                  if isinstance(n, ast.Name) and isinstance(n.ctx, ast.Store)]
        self.assertEqual(len(stores), 2)
        self.assertFalse(set(stores) & {"_parsed_json", "_parsed_json_"})
        self.assertEqual(module.count(b", list) else None"), 2)
        self.assertTrue(module.endswith(b"_parsed_json_ = 5\n"))

    def test_direct_slice_or_literal_preserved_without_repeated_evaluation(self):
        for expr in ("raw[1:-1]", "raw[start:end + 1]", "'{}'"):
            with self.subTest(expr=expr):
                source = PARSE.replace("json.loads(raw)", f"json.loads({expr})").replace(
                    "raw, fallback", "raw, fallback, start, end")
                result = render(source, GUARD)[0].decode()
                self.assertEqual(result.count(f"json.loads({expr})"), 1)
        for expr in ("raw[start():]", "raw[:end.attr]", "data.read()"):
            with self.subTest(expr=expr), self.assertRaises(ValueError):
                render(PARSE.replace("json.loads(raw)", f"json.loads({expr})"), GUARD)

    def test_guard_limit_is_atomic(self):
        def many(n):
            return ("import json\ndef decode(raw) -> list[int] | None:\n"
                    + "    if raw:\n        return json.loads(raw)\n"*n + "    return None\n")
        answer = GUARD | dict(value="list", line="4")
        self.assertEqual(render(many(4), answer)[0].count(b"isinstance("), 4)
        with self.assertRaises(ValueError):
            render(many(5), answer)
        for kwargs in (dict(end=7), dict(start=7)):
            with self.subTest(kwargs=kwargs), self.assertRaises(ValueError):
                render(PARSE, GUARD | dict(line="8" if "start" in kwargs else "5"), **kwargs)

    def test_guard_rejects_nonstandard_or_ambiguous_import(self):
        for declaration in ("", "import json as json", "import fastjson as json",
                            "from . import json", "from json import loads",
                            "import json\nfrom other import *", "if ready:\n    import json",
                            "import json\nimport json", "import json\njson = other",
                            "import json\njson.loads = custom", "import json\ndict = other",
                            "import json\nfrom other import isinstance"):
            source = PARSE.replace("import json", declaration)
            line = source.splitlines().index("        return json.loads(raw)  # first") + 1
            with self.subTest(declaration=declaration), self.assertRaises(ValueError):
                render(source, GUARD | dict(line=str(line)))

    def test_guard_rejects_shadowing_closures_and_side_effects(self):
        for name in ("json", "isinstance", "dict"):
            with self.subTest(name=name), self.assertRaises(ValueError):
                render(PARSE.replace("raw, fallback", f"raw, fallback, {name}"), GUARD)
        for prefix in ("def inner(): return raw", "fn = lambda: raw", "global json",
                       "isinstance = check", "json = other", "data = locals()", "yield raw"):
            with self.subTest(prefix=prefix), self.assertRaises(ValueError):
                render(PARSE.replace("    try:", "    " + prefix + "\n    try:"), GUARD | dict(line="6"))
        for expr in ("json.loads(read())", "json.loads(raw, strict=False)", "json.loads(*raw)",
                     "json.loads(raw); send()", "wrap(json.loads(raw))", "codec.loads(raw)"):
            with self.subTest(expr=expr), self.assertRaises(ValueError):
                render(PARSE.replace("json.loads(raw)", expr), GUARD)
        with self.assertRaises(ValueError):
            render(PARSE.replace("json.loads(fallback)", "json.loads(read())"), GUARD)

    def test_guard_requires_matching_container_annotation(self):
        for annotation in ("dict", "dict[str, int]", "list[int] | None", "dict[str] | None",
                           "dict[str, int] | bool", "Mapping[str, int] | None",
                           "dict[str, factory()] | None", "object | None"):
            with self.subTest(annotation=annotation), self.assertRaises(ValueError):
                render(PARSE.replace("dict[str, object] | None", annotation), GUARD)
        for value in ("list", "object", "dict)", "isinstance"):
            with self.assertRaises(ValueError):
                render(PARSE, GUARD | dict(value=value))

    def test_reject_untrusted_schema_citation_and_outside_function(self):
        for change in (dict(action="raw"), dict(line=4), dict(line="04"), dict(line="2"),
                       dict(line="12"), dict(failed_assumption="  "), dict(value=None),
                       dict(extra="ignored")):
            with self.subTest(change=change), self.assertRaises(ValueError):
                render(ORDER, COMPARE | change)
        for fields in (dict(start=5), dict(symbol="unknown"), dict(path="../other.py"),
                       dict(sha256="0"*64), dict(revision="unversioned")):
            with self.subTest(fields=fields), self.assertRaises(ValueError):
                render(ORDER, COMPARE, **fields)
        with self.assertRaises(ValueError):
            render(ORDER + "print('outside')\n", COMPARE)
