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
)})

DEVELOPMENT_CODES = frozenset(code for task in TASKS.values() for code in task.development_codes)
