import unittest

from aetheros.workbench import causal_link as link


PARSER = r'''
import re

class Code:
    token = re.compile(
        r"""
        ^
        [0-9]+
        (?P<suffix>
            (?P<stage>(red|blue))
            (?P<level>[0-9]+)  # rank
        )?
        $
        """,
        re.VERBOSE,
    )

    def __init__(self, text):
        result = self.token.search(text)
        if not result:
            raise ValueError(text)
        self.code = parse(result.group("stage"), result.group("level"))


def parse(tag, rank):
    if tag and rank:
        return tag, int(rank)
'''


def fix(src):
    return src.replace("if tag and rank:", "if tag:").replace(
        "int(rank)", "int(0 if rank is None else rank)"
    )


class CallerTest(unittest.TestCase):
    def test_related_arguments_and_minimal_literal_change(self):
        result = link.follow(PARSER, fix(PARSER))
        self.assertEqual(result.group, "level")
        self.assertEqual(result.helper, "parse")
        self.assertEqual(result.caller, "Code.__init__")
        self.assertEqual(result.caller_only, PARSER.replace("[0-9]+)  #", "[0-9]+)?  #"))
        self.assertEqual(result.both, fix(result.caller_only))
        self.assertEqual(
            result.both.splitlines()[result.line - 1].strip(), "(?P<level>[0-9]+)?  # rank"
        )

    def test_other_fields_read_from_same_match(self):
        value = PARSER.replace("[0-9]+\n", "(?P<seq>[0-9]+)\n").replace(
            "self.code =", 'self.seq = result.group("seq")\n        self.code ='
        )
        self.assertEqual(link.follow(value, fix(value)).group, "level")

    def test_refuse_ambiguous_or_indirect_callers(self):
        for old, new in [
            ("self.token.search", "other.token.search"),
            ('result.group("stage")', 'result.group("level")'),
            ('result.group("level")', 'result.group("other")'),
            ("parse(result", "factory.parse(result"),
            ("if not result:", "if text:"),
            ("raise ValueError(text)", "pass"),
            ("self.code = parse", "result = other\n        self.code = parse"),
            ("self.code = parse", 'self.code = result.group("level") or parse'),
            ("import re", "import re as other"),
            ("class Code:", "class Code:\n    token = 1"),
            ("self.code = parse", "self.cached = self.token\n        self.code = parse"),
            ("self.code = parse", "parse = different\n        self.code = parse"),
            ("def parse(tag, rank):", "another = parse\n\ndef parse(tag, rank):"),
        ]:
            with self.subTest(old=old, new=new), self.assertRaises(ValueError):
                value = PARSER.replace(old, new)
                link.follow(value, fix(value))

    def test_only_a_required_decimal_immediately_after_a_label(self):
        for old, new in [
            ("[0-9]+)  #", "[0-9]*)  #"),
            ("[0-9]+)  #", "[0-9]+)?  #"),
            ("[0-9]+)  #", "[0-9]+)X  #"),
            ("(?P<level>", "# (?P<level>"),
            ("(?P<level>", "sep\n            (?P<level>"),
            ("red|blue", "red|"),
            ("red|blue", "red|[0-9]"),
            ("re.VERBOSE", "re.I"),
            ("        $", "        tail"),
            ("import re", 'import re\nother="(?P<level>[0-9]+)"'),
        ]:
            with self.subTest(old=old, new=new), self.assertRaises(ValueError):
                value = PARSER.replace(old, new)
                link.follow(value, fix(value))

    def test_pair_is_bound_to_the_five_tested_modules(self):
        from copy import deepcopy
        from scripts import aetheros_causal_link as study

        data = study.compat.panel.read(study.TARGET)
        self.assertEqual(study.SEAL, study.fingerprint(data))
        scores = study.summary(data)
        self.assertEqual(scores["trace"], [0, 0, 3, 3, 3])
        self.assertEqual(scores["public"], [0, 0, 0, 3, 3])
        self.assertEqual(scores["helper"], [7, 12, 7, 12, 12])
        self.assertEqual(scores["controls"], [14] * 5)
        for field, value in (("source", "a" * 64), ("skipped", 1), ("suite", "a" * 64)):
            changed = deepcopy(data)
            changed["checks"]["public"]["both"][field] = value
            with self.assertRaises(ValueError):
                study.summary(changed)

    def test_no_unrelated_edits(self):
        for text in (
            PARSER,
            fix(PARSER) + "x=1\n",
            fix(PARSER).replace("0 if", "1 if"),
            fix(PARSER).replace("if tag:", "if True:"),
            fix(PARSER).replace("rank is None", "not rank"),
            fix(PARSER).replace("# rank", "# changed"),
        ):
            with self.subTest(text=text), self.assertRaises(ValueError):
                link.follow(PARSER, text)
