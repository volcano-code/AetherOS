"""Versioned, original Python development fixtures for the offline repair exercise.

These public tasks are never holdouts. The host alone selects the inputs and
reference outcomes for an independent run, after the candidates are frozen.
"""

from __future__ import annotations

from dataclasses import dataclass
import hashlib
from types import MappingProxyType

from aetheros.integrations.hermes.completion import ProposalBudget
from aetheros.ledger.models import canonical_json
from aetheros.testing.backend import COMMAND_ID


def _sha(text: str) -> str:
    return hashlib.sha256(text.encode()).hexdigest()


@dataclass(frozen=True, slots=True)
class Examples:
    """Store canonical immutable values. Never rely on False == 0 in Python."""

    inputs: str
    outcomes: tuple[str, ...]

    @classmethod
    def of(cls, *pairs):
        if not pairs:
            raise ValueError("an empty suite cannot be scored")
        args, outcomes = zip(*pairs, strict=True)
        return cls(canonical_json(args), tuple(canonical_json(value) for value in outcomes))


@dataclass(frozen=True, slots=True, repr=False)
class Task:
    slug: str
    issue: str
    function: str
    before: str
    first: str
    reference: str
    equivalent: str
    development: Examples
    development_codes: tuple[str, ...]
    independent: Examples
    path = "solution.py"

    def __post_init__(self):
        if len(self.development_codes) != len(self.development.outcomes):
            raise ValueError("each developer check requires one reviewed feedback code")

    @property
    def dev_tests(self) -> str:
        return driver(self, "development")

    def manifest(self) -> dict:
        """Identify the synthetic source revision by content, not a fabricated Git SHA."""
        return {
            "version": 1, "task": self.slug, "split": "development",
            "repository": "fixture/issue-export", "origin": "AetherOS original", "license": "MIT",
            "issue": self.issue, "source_sha256": _sha(self.before),
            "revision_sha256": _sha(canonical_json({
                self.path: _sha(self.before), "tests/__init__.py": _sha(""),
                "tests/test_contract.py": _sha(self.dev_tests),
            })),
            "writable": [self.path], "model_readable": [self.path],
            "read_only_tests": ["tests/__init__.py", "tests/test_contract.py"],
            "dev_sha256": _sha(self.dev_tests), "oracle_version": 1,
            "feedback_codes": list(self.development_codes),
            "oracle_sha256": _sha(canonical_json({
                "driver": driver(self, "independent"), "expected": self.independent.outcomes,
            })),
            "command": COMMAND_ID, "per_round": ProposalBudget().descriptor(), "max_rounds": 2,
        }


# Fixed unittest command, executed only in the Docker snapshot. The imported
# candidate lives in a child interpreter, separate from the unittest driver.
# Stderr is diagnostic only. Stdout must contain exactly one typed batch.
_WORKER = r"""
import json
import sys

results = open(int(sys.argv.pop()), "w", encoding="utf-8")
sys.path.insert(0, "/workspace")
import solution

values = []
for args in json.loads(sys.argv[2]):
    try:
        value = getattr(solution, sys.argv[1])(*args)
    except ValueError:
        if sys.argv[1] != "ordered":
            raise
        value = {"error": "ValueError"}
    else:
        if sys.argv[1] == "ordered" and type(value) is not list:
            raise TypeError("expected list of ids")
    values.append(value)
with results:
    json.dump(values, results, ensure_ascii=False, allow_nan=False, sort_keys=True, separators=(",", ":"))
"""

_DRIVER = r"""
import json
import subprocess
import sys
import tempfile
import unittest


def encode(value):
    return json.dumps(value, ensure_ascii=False, allow_nan=False, sort_keys=True, separators=(",", ":"))


class Contract(unittest.TestCase):
    def test_observations(self):
        # Only the driver emits the result record. Printing a precomputed
        # array and exiting zero before any call cannot substitute for it.
        with tempfile.TemporaryFile() as output:
            fd = output.fileno()
            command = [sys.executable, "-I", "-B", "-c", WORKER, FUNCTION, INPUTS, str(fd)]
            with subprocess.Popen(command, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                                  pass_fds=(fd,)) as child:
                if child.stdout.read(1):
                    child.kill()
                    self.fail("unexpected candidate output")
                self.assertEqual(child.wait(), 0)
            output.seek(0)
            raw = output.read(16385)
            self.assertLessEqual(len(raw), 16384)
        values = json.loads(raw.decode("utf-8"))
        self.assertIs(type(values), list)
        self.assertGreater(len(values), 0)
        self.assertEqual(len(values), len(json.loads(INPUTS)))
        self.assertEqual(raw, encode(values).encode())
        print(encode({"case": CASE, "values": values}), flush=True)
        if EXPECTED is not None:
            self.assertEqual(encode(values), EXPECTED)
"""


def driver(task: Task, suite: str) -> str:
    examples = task.development if suite == "development" else task.independent
    expected = "[" + ",".join(examples.outcomes) + "]" if suite == "development" else None
    return (
        f"WORKER = {_WORKER!r}\nFUNCTION = {task.function!r}\nINPUTS = {examples.inputs!r}\n"
        f"CASE = '{task.slug}:{suite}:1'\nEXPECTED = {expected!r}\n" + _DRIVER
    )


_PAGE = "def page(items, offset, size):\n    end = offset + size\n"
_CONFIG = "def resolve(default, env, explicit):\n"
_SORT = "def ordered(events):\n"
_DATE = "from datetime import datetime, timezone\n\n"


_CSV = "def csv_field(text):\n"
_LABELS = "def labels(names):\n"
_LABEL_MAP = """    unique = {{}}
    for raw in names:
        name = raw.strip()
        if name:
            unique.setdefault(name.{fold}(), name)
    return list(unique.values())
"""
_CENTS = "def cents(amount):\n"
_DECIMAL = "from decimal import Decimal, ROUND_HALF_UP\n\n"
_REOPEN = "def reopens(events):\n"
_QUERY = "def query(pairs):\n"
_ALLOC = "def allocate(minutes, owners):\n    share, extra = divmod(minutes, len(owners))\n"
_BLOCKERS = "def blockers(graph, start):\n"


TASKS = MappingProxyType({task.slug: task for task in (
    Task(
        slug="pagination",
        issue="page(items, offset, size) must return [slice, next_offset] with no gaps. "
              "Offsets are zero-based, size is positive. Use None when no items remain.",
        function="page",
        before=_PAGE + "    return [items[offset:end], end + 1 if end < len(items) else None]\n",
        first=_PAGE + "    return [items[offset:end], end if end <= len(items) else None]\n",
        reference=_PAGE + "    return [items[offset:end], end if end < len(items) else None]\n",
        equivalent=_PAGE + "    cursor = None if len(items) <= end else end\n"
                           "    return [items[offset:end], cursor]\n",
        development=Examples.of(
            (([1, 2, 3, 4], 0, 2), [[1, 2], 2]),
            (([1, 2, 3, 4], 2, 2), [[3, 4], None]),
        ),
        development_codes=("pagination_next_offset", "pagination_end_cursor"),
        independent=Examples.of(
            (([], 0, 4), [[], None]),
            (([1], 5, 2), [[], None]),
            ((["a", "a", "b", "z", "c"], 0, 2), [["a", "a"], 2]),
            ((["a", "a", "b", "z", "c"], 2, 2), [["b", "z"], 4]),
            ((["a", "a", "b", "z", "c"], 4, 2), [["c"], None]),
            (([0, 1], 1, 1), [[1], None]),
        ),
    ),
    Task(
        slug="config",
        issue="resolve(default, env, explicit) must return the first non-None value "
              "in priority order explicit, env, default. Preserve the exact JSON type.",
        function="resolve",
        before=_CONFIG + "    return explicit or env or default\n",
        first=_CONFIG + "    return (env or default) if explicit is None else explicit\n",
        reference=_CONFIG + "    if explicit is not None:\n        return explicit\n"
                            "    return default if env is None else env\n",
        equivalent=_CONFIG + "    return next((x for x in (explicit, env) if x is not None), default)\n",
        development=Examples.of(
            ((True, True, False), False),
            ((9, 0, None), 0),
            (("default", None, None), "default"),
        ),
        development_codes=("config_explicit_false", "config_preserve_zero", "config_default_fallback"),
        independent=Examples.of(
            (("on", False, None), False),
            ((1, 8, 0), 0),
            (("x", "y", ""), ""),
            ((False, 3, 42), 42),
            ((None, None, None), None),
        ),
    ),
    Task(
        slug="timezone",
        issue="ordered(events) receives pairs [string id, ISO 8601 timestamp with offset]. "
              "Return ids in ascending instant order, ties by ascending id. "
              "Raise ValueError on malformed or timezone-naive timestamps.",
        function="ordered",
        before=_SORT + "    return [key for key, ts in sorted(events, key=lambda x: x[1])]\n",
        first=_SORT + "    return [key for key, ts in sorted(events, key=lambda x: (x[1][:19], x[0]))]\n",
        reference=_DATE + _SORT +
                  "    pairs = []\n    for key, raw in events:\n"
                  "        stamp = datetime.fromisoformat(raw)\n"
                  "        if stamp.tzinfo is None:\n            raise ValueError\n"
                  "        pairs.append((stamp.astimezone(timezone.utc), key))\n"
                  "    return [key for stamp, key in sorted(pairs)]\n",
        equivalent=_DATE + _SORT +
                   "    def rank(event):\n        stamp = datetime.fromisoformat(event[1])\n"
                   "        if stamp.utcoffset() is None:\n            raise ValueError\n"
                   "        return stamp, event[0]\n    return [e[0] for e in sorted(events, key=rank)]\n",
        development=Examples.of(
            (([["a", "2026-01-01T09:00:00+08:00"], ["b", "2026-01-01T02:00:00Z"]],), ["a", "b"]),
        ),
        development_codes=("timezone_instant_order",),
        independent=Examples.of(
            (([],), []),
            (([["z", "2026-01-01T00:10:00Z"], ["a", "2025-12-31T19:10:00-05:00"],
               ["c", "2026-01-01T03:15:00+04:00"]],), ["c", "a", "z"]),
            (([["a", "2026-02-01T00:00:00.05Z"], ["z", "2026-01-31T23:00:00-01:00"]],), ["z", "a"]),
            (([["bad", "not-a-time"]],), {"error": "ValueError"}),
            (([["naive", "2026-02-01T10:00:00"]],), {"error": "ValueError"}),
        ),
    ),
    Task(
        slug="csv",
        issue="csv_field(text) renders one field of a multi-column CSV row. Quote the field "
              "only when it contains a comma, double quote, CR or LF. Inside a quoted field "
              "double every double quote. Do not add a delimiter or record terminator.",
        function="csv_field",
        before=_CSV + "    return text\n",
        first=_CSV + """    return '"' + text + '"' if ',' in text else text\n""",
        reference=_CSV + r'''    if any(c in text for c in ',"\r\n'):
        return '"' + text.replace('"', '""') + '"'
    return text
''',
        equivalent="""import csv
import io


""" + _CSV + """    buf = io.StringIO(newline='')
    csv.writer(buf).writerow([text, ''])
    return buf.getvalue()[:-3]
""",
        development=Examples.of(
            (("bug, docs",), '"bug, docs"'),
            (('say "hi"',), '"say ""hi"""'),
            (("plain",), "plain"),
        ),
        development_codes=("csv_delimiter", "csv_quote", "csv_plain"),
        independent=Examples.of(
            (("",), ""),
            (("a\rb",), '"a\rb"'),
            (("a\nb",), '"a\nb"'),
            (("α\r\n,β",), '"α\r\n,β"'),
            (('", "',), '""", """'),
            (("  spaced  ",), "  spaced  "),
        ),
    ),
    Task(
        slug="labels",
        issue="labels(names) strips surrounding whitespace, skips empty names and keeps one "
              "item per Unicode casefold key, in first occurrence order. Preserve the first "
              "trimmed spelling of each label.",
        function="labels",
        before=_LABELS + "    return list(dict.fromkeys(names))\n",
        # The development examples miss non-ASCII folds. Do not use the
        # independent failure to authorize a repair.
        first=_LABELS + _LABEL_MAP.format(fold="lower"),
        reference=_LABELS + _LABEL_MAP.format(fold="casefold"),
        equivalent=_LABELS + """    seen = set()
    result = []
    for raw in names:
        name = raw.strip()
        if name and name.casefold() not in seen:
            result.append(name)
            seen.add(name.casefold())
    return result
""",
        development=Examples.of(
            (([" Docs ", "ux", "dOCS", "UX"],), ["Docs", "ux"]),
            ((["", "   ", "Open"],), ["Open"]),
        ),
        development_codes=("labels_preserve_first", "labels_discard_blank"),
        independent=Examples.of(
            (([],), []),
            ((["Straße", "STRASSE", "ss"],), ["Straße", "ss"]),
            ((["Σ", "ς", "σ"],), ["Σ"]),
            ((["\tX", "x ", " y z "],), ["X", "y z"]),
            ((["a-b", "a b", "A-B", "a_b"],), ["a-b", "a b", "a_b"]),
        ),
    ),
    Task(
        slug="billing",
        issue="cents(amount) receives a signed decimal string in dollars, up to 12 digits "
              "before the point and up to 4 digits after it. Return integer cents rounded "
              "to nearest, with exact half cents rounded away from zero.",
        function="cents",
        before=_CENTS + "    return int(float(amount) * 100)\n",
        first="from decimal import Decimal\n\n" + _CENTS + "    return round(Decimal(amount) * 100)\n",
        reference=_DECIMAL + _CENTS +
                  "    return int((Decimal(amount) * 100).to_integral_value(rounding=ROUND_HALF_UP))\n",
        equivalent=_DECIMAL + _CENTS +
                   "    rounded = Decimal(amount).quantize(Decimal('0.01'), rounding=ROUND_HALF_UP)\n"
                   "    return int(rounded * 100)\n",
        development=Examples.of(
            (("2.005",), 201),
            (("1.239",), 124),
            (("1.20",), 120),
        ),
        development_codes=("billing_tie", "billing_round_up", "billing_exact"),
        independent=Examples.of(
            (("-0.005",), -1),
            (("0.0049",), 0),
            (("-3.995",), -400),
            (("999999999999.9999",), 100000000000000),
            (("+4",), 400),
            (("0.29",), 29),
        ),
    ),
    Task(
        slug="reopens",
        issue="reopens(events) counts closed-to-open transitions for one issue, initially "
              "open. Events are chronological strings. 'close' and 'open' set the state, "
              "repeated settings have no effect, and all other events are ignored.",
        function="reopens",
        before=_REOPEN + "    return events.count('open')\n",
        first=_REOPEN + "    return sum(pair == ('close', 'open') for pair in zip(events, events[1:]))\n",
        reference=_REOPEN + """    count = 0
    closed = False
    for event in events:
        if event == 'close':
            closed = True
        elif event == 'open' and closed:
            count += 1
            closed = False
    return count
""",
        equivalent="from itertools import groupby\n\n" + _REOPEN + """    changes = [e for e in events if e in ('close', 'open')]
    return sum(k == 'open' for k, _ in groupby(['open'] + changes)) - 1
""",
        development=Examples.of(
            ((["open", "open"],), 0),
            ((["close", "comment", "open"],), 1),
            ((["close", "open", "close", "open"],), 2),
        ),
        development_codes=("reopens_initial", "reopens_noise", "reopens_cycles"),
        independent=Examples.of(
            (([],), 0),
            ((["close", "close", "open", "open", "close"],), 1),
            ((["close", "label", "comment", "open", "open"],), 1),
            ((["open", "close", "close"],), 0),
            ((["close", "open", "close", "assign", "open"],), 2),
        ),
    ),
    Task(
        slug="query",
        issue="query(pairs) renders an ordered list of [key, value] string pairs as "
              "key=value terms joined with '&'. Preserve duplicates and blanks. Percent-encode "
              "UTF-8 bytes using uppercase hex except for ASCII letters, digits and -._~. "
              "Encode spaces as %20.",
        function="query",
        before=_QUERY + "    return '&'.join(k + '=' + v for k, v in pairs)\n",
        first="from urllib.parse import urlencode\n\n" + _QUERY +
              "    return urlencode([tuple(p) for p in pairs])\n",
        reference="from urllib.parse import quote, urlencode\n\n" + _QUERY +
                  "    return urlencode([tuple(p) for p in pairs], quote_via=quote)\n",
        equivalent="from urllib.parse import quote\n\n" + _QUERY +
                   "    return '&'.join(quote(k, safe='') + '=' + quote(v, safe='') for k, v in pairs)\n",
        development=Examples.of(
            (([["tag", "a b"], ["tag", "c"]],), "tag=a%20b&tag=c"),
            (([["key", "&="]],), "key=%26%3D"),
        ),
        development_codes=("query_space", "query_separators"),
        independent=Examples.of(
            (([],), ""),
            (([["", "x"], ["", ""]],), "=x&="),
            (([["a b", "x+y"]],), "a%20b=x%2By"),
            (([["路径", "/a~"]],), "%E8%B7%AF%E5%BE%84=%2Fa~"),
            (([["x", "%20"], ["z", "-._~"]],), "x=%2520&z=-._~"),
        ),
    ),
    Task(
        slug="workload",
        issue="allocate(minutes, owners) splits nonnegative integer minutes among a "
              "nonempty list of unique owner names. Return a mapping including every owner. "
              "Divide evenly and give the first remainder owners one extra minute each.",
        function="allocate",
        before=_ALLOC + "    return {name: share for name in owners}\n",
        first=_ALLOC + """    result = {name: share for name in owners}
    result[owners[0]] += extra
    return result
""",
        reference=_ALLOC + "    return {name: share + (i < extra) for i, name in enumerate(owners)}\n",
        equivalent=_ALLOC + """    shares = [share + 1] * extra + [share] * (len(owners) - extra)
    return dict(zip(owners, shares))
""",
        development=Examples.of(
            ((8, ["b", "a", "c"]), {"b": 3, "a": 3, "c": 2}),
            ((4, ["x", "y"]), {"x": 2, "y": 2}),
        ),
        development_codes=("workload_balance", "workload_exact"),
        independent=Examples.of(
            ((2, ["z", "y", "x", "w"]), {"z": 1, "y": 1, "x": 0, "w": 0}),
            ((0, ["a", "b"]), {"a": 0, "b": 0}),
            ((1, ["b", "a"]), {"b": 1, "a": 0}),
            ((919, ["team"]), {"team": 919}),
            ((11, ["c", "a", "b"]), {"c": 4, "a": 4, "b": 3}),
        ),
    ),
    Task(
        slug="blockers",
        issue="blockers(graph, start) takes a map of string issue ids to lists of their "
              "direct dependencies. Return every reachable dependency id once, sorted "
              "lexicographically. Exclude start even on cycles. Missing keys are leaves.",
        function="blockers",
        before=_BLOCKERS + "    return sorted(set(graph.get(start, [])) - {start})\n",
        first=_BLOCKERS + """    direct = set(graph.get(start, []))
    further = {child for key in direct for child in graph.get(key, [])}
    return sorted((direct | further) - {start})
""",
        reference=_BLOCKERS + """    seen = {start}
    pending = [start]
    while pending:
        key = pending.pop()
        for dep in graph.get(key, []):
            if dep not in seen:
                seen.add(dep)
                pending.append(dep)
    return sorted(seen - {start})
""",
        equivalent=_BLOCKERS + """    found = set()
    frontier = {start}
    while frontier:
        found.update(frontier)
        frontier = {dep for key in frontier for dep in graph.get(key, [])} - found
    return sorted(found - {start})
""",
        development=Examples.of(
            (({"a": ["b"], "b": ["d"], "d": ["c"]}, "a"), ["b", "c", "d"]),
            (({"a": ["a", "x", "x"]}, "a"), ["x"]),
        ),
        development_codes=("blockers_transitive", "blockers_exclude_root"),
        independent=Examples.of(
            (({}, "x"), []),
            (({"a": ["b"], "b": ["a"]}, "a"), ["b"]),
            (({"x": ["2", "10"], "2": ["4"], "10": ["4"]}, "x"), ["10", "2", "4"]),
            (({"a": ["b"], "b": ["c"], "c": ["d"], "d": ["a"]}, "b"), ["a", "c", "d"]),
            (({"x": ["y"], "z": ["t"]}, "x"), ["y"]),
        ),
    ),
)})

DEVELOPMENT_CODES = frozenset(code for task in TASKS.values() for code in task.development_codes)

# Keep source-lineage metadata separate from the persisted repair manifest.
# Original task digests remain readable after the catalogue grows.
_LINEAGE = MappingProxyType({
    "pagination": ("cursor_progression", "pagination"),
    "config": ("nullable_precedence", "configuration"),
    "timezone": ("offset_chronology", "time"),
    "csv": ("csv_escaping", "serialization"),
    "labels": ("unicode_identity", "text"),
    "billing": ("decimal_rounding", "arithmetic"),
    "reopens": ("lifecycle_transition", "state"),
    "query": ("url_query_encoding", "serialization"),
    "workload": ("fractional_allocation", "arithmetic"),
    "blockers": ("dependency_closure", "graph"),
})


def development_metadata(task: Task) -> dict[str, str]:
    """Describe the reviewed source component and defect family for split checks."""
    if type(task) is not Task or TASKS.get(task.slug) is not task:
        raise ValueError("unknown public development task")
    family, category = _LINEAGE[task.slug]
    return {"source": "issue-export/" + task.slug, "family": family, "category": category}
