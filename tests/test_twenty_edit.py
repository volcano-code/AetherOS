"""Positive edits must retain all other source bytes. Negative edits must not reach a runner."""

from copy import deepcopy
from dataclasses import replace
from unittest import TestCase

from test_sixteen import snapshot

from aetheros.workbench import expression_edit as edit


def fixture(source, name="repair"):
    repo = snapshot({"item.py": source.encode()})
    (cite,) = [c for c, *_ in repo.index if c["symbol"] == name]
    return repo, {"A": cite}


def select(catalog, role, old, label="A"):
    keys = [
        k for k, v in catalog.items() if k.startswith(label) and v.role == role and v.raw == old
    ]
    if len(keys) != 1:
        raise AssertionError((role, old, [(s.role, s.raw[:70]) for s in catalog.values()]))
    return keys[0]


def bind(table, *choices):
    return edit.bind(
        table, [dict(at=select(table, role, old), new=new) for role, old, new in choices]
    )


def patch(source, *changes):
    repo, sites = fixture(source)
    plan = bind(edit.catalog(repo, sites), *changes)
    updated, modules, diff = edit.apply(repo, sites, plan)
    assert updated["A"] in modules["item.py"].decode()
    assert diff.startswith("--- a/item.py")
    return modules["item.py"].decode()


GUARD = "def repair(version):\n    if version and version < (16,):  # 保留注释\n        return True\n    else:\n        return False\n"
LOOKUP = 'def repair(judge):\n    return {\n        "a": 1,\n        "text": judge.get("why", "default"),  # keep this\n        "b": 2,\n    }\n'
FORWARD = "def invoke(value, *, low=None, high=None):\n    return low, high\n\ndef repair(value, low, high):\n    upper = None if low else high\n    return invoke(value)\n"
NESTED = """def repair(stored, metadata):
    class Inner:
        def __init__(self, requested, options):
            if metadata is not None:
                options["meta"] = metadata
            if requested is None:
                requested = stored
            self.result = requested
    return Inner
"""
FILE = """def repair(path):
    with path.open() as stream:
        row = parse(stream)
    return row.get("members", [])
"""


class Anchors(TestCase):
    def test_e01_list_element_accepts_only_valid_scoped_expressions(self):
        source = 'def repair(items, vocab):\n    return [vocab.encode(x + "!") for x in items]\n'
        old = 'vocab.encode(x + "!")'
        new = '[vocab["start"]] + vocab.encode(x) + [vocab["end"]]'
        self.assertEqual(patch(source, ("element", old, new)), source.replace(old, new))
        with self.assertRaisesRegex(ValueError, "compile_error"):
            patch(source, ("element", old, 'vocab.encode(x + "'))
        with self.assertRaisesRegex(ValueError, "unknown_name"):
            patch(source, ("element", old, "vocab.encode(other)"))

    def test_e04_edit_only_the_fallback_across_multiline_branch(self):
        old = 'def repair(x):\n    if (\n        x\n    ):\n        return x.upper()\n    return "default"  # untouched\n'
        self.assertEqual(
            patch(old, ("return", '"default"', "None")), old.replace('"default"', "None")
        )
        with self.assertRaisesRegex(ValueError, "compile_error"):
            patch(old, ("return", '"default"', "None\n    return x"))
        with self.assertRaisesRegex(ValueError, "protected_effect"):
            patch(old, ("return", '"default"', "(other := x)"))

    def test_e05_default_argument_and_utf8_on_same_line(self):
        old = 'def repair(opts):\n    return {"级别": opts.get("priority", "low"), "rest": 4}\n'
        self.assertEqual(
            patch(old, ("argument", '"low"', '"warn"')), old.replace('"low"', '"warn"')
        )
        with self.assertRaisesRegex(ValueError, "compile_error"):
            patch(old, ("argument", '"low"', '"warning", malicious=1'))
        with self.assertRaisesRegex(ValueError, "unknown_name"):
            patch(old, ("argument", '"low"', "missing"))

    def test_e07_condition_retains_else_comment_and_suite(self):
        before = "version and version < (16,)"
        new = "version is not None and version >= (14, 5)"
        self.assertEqual(patch(GUARD, ("condition", before, new)), GUARD.replace(before, new))
        with self.assertRaisesRegex(ValueError, "compile_error"):
            patch(GUARD, ("condition", before, "if version:"))
        with self.assertRaisesRegex(ValueError, "unchanged"):
            patch(GUARD, ("condition", before, "(" + before + ")"))

    def test_e10_add_keywords_without_changing_positional_arguments(self):
        change = ("keywords", "invoke(value)", "low=low, high=upper")
        self.assertEqual(
            patch(FORWARD, change),
            FORWARD.replace("invoke(value)", "invoke(value, low=low, high=upper)"),
        )
        for replacement, reason in (
            ("low=low, low=upper", "duplicate_keyword"),
            ("value=low", "signature_mismatch"),
            ("absent=upper", "signature_mismatch"),
            ("low=missing", "unknown_name"),
            ("high=invoke(value)", "new_call"),
            ("**value", "signature_mismatch"),
        ):
            with self.subTest(replacement=replacement), self.assertRaisesRegex(ValueError, reason):
                patch(FORWARD, ("keywords", "invoke(value)", replacement))

    def test_e10_real_parent_signature_beats_a_permissive_test_double(self):
        parent = FORWARD.replace(", *, low=None, high=None", "")
        with self.assertRaisesRegex(ValueError, "signature_mismatch"):
            patch(parent, ("keywords", "invoke(value)", "low=low, high=upper"))
        code = FORWARD.replace("invoke(value)", "invoke(value, high=high)")
        self.assertEqual(
            patch(code, ("keyword", "high", "upper")), code.replace("high=high", "high=upper")
        )
        with self.assertRaisesRegex(ValueError, "duplicate_keyword"):
            patch(code, ("keywords", "invoke(value, high=high)", "high=upper"))

    def test_e03_large_dict_values_do_not_unlock_keys_or_other_calls(self):
        new = 'judge.get("why") or "default"'
        old = 'judge.get("why", "default")'
        self.assertEqual(patch(LOOKUP, ("dict_value", old, new)), LOOKUP.replace(old, new))
        with self.assertRaisesRegex(ValueError, "unsafe_lookup"):
            patch(LOOKUP, ("dict_value", old, '{"x": 2, "y": 3}'))
        with self.assertRaisesRegex(ValueError, "protected_effect"):
            patch(LOOKUP, ("dict_value", old, 'open("dummy")'))

    def test_e12_nested_method_requires_existing_closure_and_single_edit(self):
        old = "requested is None"
        new = "stored is not None"
        repo, sites = fixture(NESTED)
        slots = edit.catalog(repo, sites)
        slot = slots[select(slots, "condition", old)]
        self.assertIn("repair.<locals>.Inner.__init__", slot.proof["scope"])
        self.assertEqual(patch(NESTED, ("condition", old, new)), NESTED.replace(old, new))
        with self.assertRaisesRegex(ValueError, "unknown_name"):
            patch(NESTED, ("condition", old, "unseen is not None"))
        with self.assertRaisesRegex(ValueError, "nested_scope"):
            patch(NESTED, ("condition", old, new), ("value", "stored", "requested"))
        bad = NESTED.replace("class Inner:", "stored = fallback()\n    class Inner:")
        repo, sites = fixture(bad)
        self.assertFalse(
            any(".Inner." in s.proof["scope"] for s in edit.catalog(repo, sites).values())
        )

    def test_d02_preserve_read_block_and_only_guard_existing_lookup(self):
        old = 'row.get("members", [])'
        change = ("return", old, '(row or {}).get("members", [])')
        self.assertEqual(patch(FILE, change), FILE.replace(old, change[-1]))
        repo, sites = fixture(FILE)
        self.assertFalse(any(s.line in (2, 3) for s in edit.catalog(repo, sites).values()))
        with self.assertRaisesRegex(ValueError, "protected_effect"):
            patch(FILE, ("return", old, "path.read()"))

    def test_d06_only_wrap_the_original_numeric_expression(self):
        old = "os.path.getmtime(path)"
        code = (
            'def repair(path):\n    return {"size": size(path), "modified": '
            + old
            + ', "created": now(path)}\n'
        )
        change = ("dict_value", old, "int(OLD * 1000)")
        self.assertEqual(patch(code, change), code.replace(old, "int((" + old + ") * 1000)"))
        with self.assertRaisesRegex(ValueError, "protected_effect"):
            patch(code, ("dict_value", old, "1234"))

    def test_index_change_preserves_subscript_container_and_assignment_target(self):
        source = "def repair(items, i):\n    return items[i - 1]\n"
        self.assertEqual(patch(source, ("index", "i - 1", "i")), source.replace("i - 1", "i"))
        with self.assertRaisesRegex(ValueError, "unknown_name"):
            patch(source, ("index", "i - 1", "j"))
        code = "def repair(items, i):\n    items[i] = 1\n    return True\n"
        repo, sites = fixture(code)
        self.assertFalse(any(s.line == 2 for s in edit.catalog(repo, sites).values()))

    def test_visibility_checks_local_store_comprehension_and_branch_only_binding(self):
        code = "def repair(rows, flag):\n    if flag:\n        early = rows[0]\n    values = [row for row in rows]\n    result = 0\n    return result\n"
        self.assertIn("return values", patch(code, ("return", "result", "values")))
        for role, old, new, reason in [
            ("return", "result", "early", "unbound_local"),
            ("return", "result", "row", "unknown_name"),
            ("value", "0", "result + 1", "unbound_local"),
            ("return", "result", "values.__class__", "protected_effect"),
            ("return", "result", "unknown(result)", "new_call"),
        ]:
            with self.subTest(new=new), self.assertRaisesRegex(ValueError, reason):
                patch(code, (role, old, new))

    def test_duplicate_crossing_stale_and_rebound_anchors_fail_closed(self):
        repo, sites = fixture(LOOKUP)
        catalog = edit.catalog(repo, sites)
        outer = ("dict_value", 'judge.get("why", "default")', 'judge.get("why", "x")')
        inner = ("argument", '"default"', '"x"')
        p = bind(catalog, outer)
        for pair, reason in [
            ([outer, outer], "duplicate_anchor"),
            ([outer, inner], "overlapping_edits"),
        ]:
            with self.subTest(pair=pair), self.assertRaisesRegex(ValueError, reason):
                edit.apply(repo, sites, bind(catalog, *pair))
        for key in ("path", "revision", "file", "scope", "role", "kind", "position", "original"):
            bad = deepcopy(p)
            bad[0]["proof"][key] = None
            with self.subTest(key=key), self.assertRaisesRegex(ValueError, "stale_anchor"):
                edit.apply(repo, sites, bad)
        for rev in (repo.revision, "b" * 40):
            changed = replace(
                repo,
                revision=rev,
                files={"item.py": repo.files["item.py"] + b"# unrelated change\n"},
            )
            with self.assertRaisesRegex(ValueError, "stale"):
                edit.apply(changed, sites, p)

    def test_multiline_expression_cannot_swallow_comment_or_adjacent_code(self):
        source = "def repair(i):\n    return (i +  # important\n            2)\n"
        repo, sites = fixture(source)
        self.assertFalse(any("# important" in x.raw for x in edit.catalog(repo, sites).values()))
        other = "def repair(i):\n    if i: return i; tag = 5\n    return 1\n"
        self.assertIn("return 2; tag = 5", patch(other, ("return", "i", "2")))

    def test_method_utf8_columns_and_whitespace_are_not_reformatted(self):
        code = "class C:\n    def f(self, x):\n        if x:  # 保留\n            return x\n    \n        return 0\n"
        repo, sites = fixture(code, "C.f")
        _, modules, _ = edit.apply(
            repo, sites, bind(edit.catalog(repo, sites), ("return", "0", "1"))
        )
        self.assertEqual(modules["item.py"], code.replace("return 0", "return 1").encode())


class Isolation(TestCase):
    def test_fresh_proof_required_for_public_fields_and_literals(self):
        src = "from vocab import Vocabulary as V\nbook = V()\ndef repair(words):\n    return [book.encode(w) for w in words]\n"
        vocab = 'class Vocabulary:\n    def __init__(self):\n        self.codes = {"<zero>": 0, "<one>": 1}\n'
        repo, sites = fixture(src)
        repo = replace(repo, files={**repo.files, "vocab.py": vocab.encode()})
        table = edit.catalog(repo, sites)
        old = "book.encode(w)"
        new = "[book.codes[K0]] + book.encode(w) + [book.codes[K1]]"
        p = bind(table, ("element", old, new))
        changes, modules, _ = edit.apply(repo, sites, p)
        self.assertIn("book.codes['<one>']", changes["A"])
        self.assertNotIn("vocab.py", modules)
        stale = replace(repo, files={**repo.files, "vocab.py": vocab.replace("1", "8").encode()})
        with self.assertRaisesRegex(ValueError, "stale_anchor"):
            edit.apply(stale, sites, p)

    def test_no_new_branch_around_opaque_call_or_duplicate_or_reordered_effect(self):
        for new in ["OLD if path else None", "(OLD, OLD)", "read_time(path)", "other() + OLD"]:
            with self.subTest(new=new), self.assertRaisesRegex(ValueError, "protected_effect"):
                patch("def repair(path):\n    return stamp(path)\n", ("return", "stamp(path)", new))
        with self.assertRaisesRegex(ValueError, "protected_effect"):
            patch(FORWARD, ("return", "invoke(value)", "invoke(value, fake=low)"))

    def test_locally_shadowed_builtins_do_not_authorize_a_call(self):
        for src in (
            "def repair(x, int):\n    return x\n",
            "int = converter\ndef repair(x):\n    return x\n",
        ):
            with self.assertRaisesRegex(ValueError, "new_call"):
                patch(src, ("return", "x", "int(x)"))

    def test_signature_is_static_and_never_uses_missing_or_shadowed_callable(self):
        for src in [
            FORWARD.replace("def repair(value,", "def repair(invoke, value,"),
            FORWARD.replace("def invoke", "@wrap\ndef invoke"),
            FORWARD.replace("def repair", "invoke = factory()\ndef repair"),
        ]:
            repo, sites = fixture(src)
            self.assertFalse(any(s.role == "keywords" for s in edit.catalog(repo, sites).values()))
        variadic = FORWARD.replace("*, low=None, high=None", "/, **options")
        with self.assertRaisesRegex(ValueError, "signature_mismatch"):
            patch(variadic, ("keywords", "invoke(value)", "low=low"))

    def test_keyword_value_injection_walrus_or_unknown_parameter(self):
        for new in ["low=(v := low)", "low=value.__class__", "low=open(value)"]:
            with self.assertRaisesRegex(ValueError, "protected_effect"):
                patch(FORWARD, ("keywords", "invoke(value)", new))

    def test_nested_scope_rejects_ambiguous_class_or_method_and_store_in_outer_scope(self):
        for src in [
            NESTED.replace("class Inner:", "class Inner:\n        pass\n    class Inner:"),
            NESTED.replace("class Inner:", "class Inner:\n        def __init__(self): pass"),
            NESTED.replace("return Inner", "stored = requested\n    return Inner"),
            NESTED.replace("class Inner:", "@factory\n    class Inner:"),
        ]:
            repo, sites = fixture(src)
            self.assertFalse(any(s.ctx.nested for s in edit.catalog(repo, sites).values()))

    def test_edit_never_changes_writes_or_conditional_side_effects(self):
        for body in [
            "options['key'] = value",
            "send(value)",
            "obj.prop = value",
            "log.append(value)",
        ]:
            src = (
                "def repair(flag, options, value):\n    if flag:\n        "
                + body
                + "\n    return flag\n"
            )
            repo, sites = fixture(src)
            self.assertFalse(any(s.line in (2, 3) for s in edit.catalog(repo, sites).values()))
        src = "def emit(x, *, to=None):\n    stream.write(x)\n    return x\ndef repair(x):\n    return emit(x)\n"
        repo, sites = fixture(src)
        self.assertEqual([s.role for s in edit.catalog(repo, sites).values()], ["return"])

    def test_protects_effects_and_does_not_trust_alias_to_impure_object(self):
        src = "def repair(x):\n    return sink.write(x)\n"
        with self.assertRaisesRegex(ValueError, "protected_effect"):
            patch(src, ("return", "sink.write(x)", "x"))
        with self.assertRaisesRegex(ValueError, "protected_effect"):
            patch(GUARD, ("return", "False", "version.append(0)"))

    def test_cross_file_atomic_application_and_same_module_splices(self):
        left = "def repair(x):\n    return x - cost(x)\n"
        right = "def fee(x):\n    return x*2\n"
        for files in [
            {"item.py": left.encode(), "other.py": right.encode()},
            {"item.py": (left + right).encode()},
        ]:
            repo = snapshot(files)
            sites = {"A" if c["symbol"] == "repair" else "B": c for c, *_ in repo.index}
            table = edit.catalog(repo, sites)
            p = edit.bind(
                table,
                [
                    dict(at=select(table, "return", "x - cost(x)"), new="x + cost(x)"),
                    dict(at=select(table, "return", "x*2", "B"), new="x*3"),
                ],
            )
            changes, modules, diff = edit.apply(repo, sites, p)
            self.assertEqual(set(modules), set(files))
            self.assertEqual(
                changes,
                dict(A=left.strip().replace(" - ", " + "), B=right.strip().replace("2", "3")),
            )
            self.assertIn("x + cost(x)", diff)
            p[1]["new"] = "absent"
            with self.assertRaisesRegex(ValueError, "unknown_name"):
                edit.apply(repo, sites, p)
            self.assertEqual(repo.files, files)

    def test_expression_cannot_escape_or_change_precedence_and_multiline_edit_uses_original_offsets(
        self,
    ):
        source = "def repair(x):\n    value = x + (\n        1\n    )\n    return value\n"
        goal = "def repair(x):\n    value = x + 2\n    return value * 3\n"
        self.assertEqual(
            patch(
                source,
                ("value", "x + (\n        1\n    )", "x + 2"),
                ("return", "value", "value * 3"),
            ),
            goal,
        )
        raw = "def repair(a,b):\n    return (a, b)\n"
        with self.assertRaisesRegex(ValueError, "compile_error"):
            patch(raw, ("return", "(a, b)", "a if b else a, b"))

    def test_only_approve_bound_source_macros_and_keep_quoted_literals(self):
        source = 'def repair(tag):\n    return "bad"\n'
        self.assertIn('return "OLD"', patch(source, ("return", '"bad"', '"OLD"')))
        with self.assertRaisesRegex(ValueError, "compile_error"):
            patch(source, ("return", '"bad"', '"ok" # hide'))
        scoped = "def repair(OLD):\n    return 0\n"
        self.assertIn("return OLD", patch(scoped, ("return", "0", "OLD")))

    def test_branch_visibility_after_both_assignments_and_comprehension_shadowing(self):
        code = "def repair(x, active):\n    if active:\n        out = x\n    else:\n        out = None\n    return x\n"
        self.assertIn("return out", patch(code, ("return", "x", "out")))
        raw = "def repair(rows):\n    return [x for x in rows]\n"
        with self.assertRaisesRegex(ValueError, "unknown_name"):
            patch(raw, ("element", "x", "bad"))

    def test_deduplicate_keeps_original_calls_and_order(self):
        original = "collect(pos) + collect(neg)"
        src = (
            "def repair(pos,neg):\n    nets = "
            + original
            + "\n    out = []\n    for x in nets:\n        out += x.values()\n    return out\n"
        )
        self.assertIn(
            "list(dict.fromkeys((", patch(src, ("value", original, "list(dict.fromkeys(OLD))"))
        )
        self.assertIn(
            "for x in dict.fromkeys(nets)", patch(src, ("iterable", "nets", "dict.fromkeys(nets)"))
        )
        for role, old, new in [
            ("value", original, "collect(neg) + collect(pos)"),
            ("iterable", "nets", "[]"),
        ]:
            with self.assertRaisesRegex(ValueError, "protected_effect"):
                patch(src, (role, old, new))


class Records(TestCase):
    def test_argument_in_a_direct_frozen_record_constructor_is_bound_to_both_modules(self):
        origin = "from shapes import Card\ndef repair(x):\n    return Card(name=x, label=x)\n"
        cls = "from dataclasses import dataclass\n@dataclass(frozen=True)\nclass Card:\n    name: str\n    label: str\n"
        repo, sites = fixture(origin)
        repo = replace(repo, files={**repo.files, "shapes.py": cls.encode()})
        table = edit.catalog(repo, sites)
        (key,) = [k for k, s in table.items() if s.role == "keyword" and s.note == "Card.label"]
        plan = edit.bind(table, [dict(at=key, new="x.strip()")])
        self.assertIn("name=x, label=x.strip()", edit.apply(repo, sites, plan)[0]["A"])
        for other in [
            cls + "# changed\n",
            cls.replace("True", "False"),
            cls + "    def __post_init__(self):\n        track(self)\n",
        ]:
            stale = replace(repo, files={**repo.files, "shapes.py": other.encode()})
            with self.assertRaisesRegex(ValueError, "stale_anchor"):
                edit.apply(stale, sites, plan)

    def test_opaque_constructor_does_not_authorize_arguments(self):
        src = "def repair(x):\n    return Writer(destination=x)\n"
        repo, sites = fixture(src)
        self.assertFalse(any(s.role == "keyword" for s in edit.catalog(repo, sites).values()))
