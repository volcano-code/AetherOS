"""Host-only intake of an independently authored split, never used by the agent.

No task registration, answer export, candidate execution or model requests here.
Only a whole-file commitment crosses the public/private boundary.
"""

from __future__ import annotations

import ast
from difflib import SequenceMatcher
import hashlib
import io
import keyword
import os
from pathlib import Path
import re
import stat
import tokenize

from aetheros.integrations.hermes.workspace_client import parse_protocol_json
from aetheros.ledger.models import canonical_json
from aetheros.workspaces.files import _open_absolute_directory, _text_bytes

from .catalog import TASKS, Examples, Task, development_metadata
from .private_driver import private_driver

_COUNT = 10
_LIMIT = 512 * 1024
_VARIANTS = ("before", "first", "reference", "equivalent")
_FIELDS = {"slug", "source", "family", "category", "license", "issue", "function",
           "development", "development_codes", "independent", *_VARIANTS}


def _require(condition):
    if not condition:
        raise ValueError("split validation failed")


def private_bytes(path: Path) -> bytes:
    """Reject links, non-private parents and aliases. Never log the path or bytes."""
    path = path.expanduser().absolute()
    parent = _open_absolute_directory(path.parent)
    try:
        info = os.fstat(parent)
        _require(info.st_uid == os.geteuid() and stat.S_IMODE(info.st_mode) == 0o700)
        fd = os.open(path.name, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=parent)
        with os.fdopen(fd, "rb") as handle:
            info = os.fstat(fd)
            _require(stat.S_ISREG(info.st_mode) and info.st_nlink == 1
                     and info.st_uid == os.geteuid() and stat.S_IMODE(info.st_mode) in (0o400, 0o600)
                     and 0 < info.st_size <= _LIMIT)
            raw = handle.read(_LIMIT + 1)
            _require(len(raw) == info.st_size)
            return raw
    finally:
        os.close(parent)


def decode_task(row: dict) -> Task:
    """Parse data only. Never import or evaluate the implementation on the host."""
    _require(type(row) is dict and set(row) == _FIELDS and row["license"] == "MIT")
    _require(type(row["source"]) is str and
             re.fullmatch(r"[a-z][a-z0-9_-]{0,63}/[a-z][a-z0-9_-]{0,63}", row["source"]))
    codes = row["development_codes"]
    _require(type(codes) is list)
    for name in (row["slug"], row["family"], row["category"], row["function"], *codes):
        _require(type(name) is str and re.fullmatch("[a-z][a-z0-9_]{0,63}", name))
    _require(len(set(codes)) == len(codes) and 0 < len(_text_bytes(row["issue"])) <= 2048)
    _require(len({row[k] for k in ("before", "reference", "equivalent")}) == 3
             and row["first"] != row["before"])
    for kind in _VARIANTS:
        code = row[kind]
        _require(0 < len(_text_bytes(code)) <= 2048)
        try:
            module = ast.parse(code)
        except SyntaxError:
            raise ValueError("invalid fixture syntax") from None
        _require(sum(isinstance(n, ast.FunctionDef) and n.name == row["function"]
                     for n in module.body) == 1)
    seen = set()

    def examples(items, minimum):
        _require(type(items) is list and minimum <= len(items) <= 32)
        for pair in items:
            _require(type(pair) is list and len(pair) == 2 and type(pair[0]) is list)
            key = canonical_json(pair[0])
            _require(key not in seen)
            seen.add(key)
        return Examples.of(*items)

    task = Task(**{k: row[k] for k in ("slug", "issue", "function", *_VARIANTS)},
                development=examples(row["development"], 1), development_codes=tuple(codes),
                independent=examples(row["independent"], 4))
    for suite in ("development", "independent"):
        _text_bytes(private_driver(task, suite))
    return task


def _structure(code):
    # Ignore spelling changes, literals, comments and formatting. Preserve
    # keywords and operators so unrelated control flow remains distinguishable.
    result = []
    for token in tokenize.generate_tokens(io.StringIO(code).readline):
        if token.type == tokenize.NAME:
            result.append(token.string if keyword.iskeyword(token.string) else "ID")
        elif token.type == tokenize.OP:
            result.append(token.string)
        elif token.type in {tokenize.NUMBER, tokenize.STRING}:
            result.append("VALUE")
    return result


def check_pair(a: Task, b: Task) -> None:
    def input_keys(case):
        return {canonical_json(args) for args in parse_protocol_json(case.independent.inputs.encode())}

    _require(input_keys(a) != input_keys(b))
    answers = ("first", "reference", "equivalent")
    _require(not {tuple(_structure(getattr(a, key))) for key in answers}
             & {tuple(_structure(getattr(b, key))) for key in answers})
    words = [re.findall(r"\w+", case.issue.casefold()) for case in (a, b)]
    _require(SequenceMatcher(None, *words, autojunk=False).ratio() < 0.85)
    # Compare the buggy implementation in either direction against all variants.
    # Also catch direct reuse of a reference implementation as a new answer.
    _require(not {getattr(a, k) for k in _VARIANTS} & {getattr(b, k) for k in _VARIANTS})
    for left, right in ((a, b), (b, a)):
        shape = _structure(left.before)
        for key in _VARIANTS:
            match = SequenceMatcher(None, shape, _structure(getattr(right, key)), autojunk=False)
            _require(match.ratio() < 0.92)


def screen(payload: dict) -> list[Task]:
    _require(type(payload) is dict and set(payload) == {"version", "split", "tasks"}
             and type(payload["version"]) is int and payload["version"] == 1
             and payload["split"] == "holdout" and type(payload["tasks"]) is list
             and len(payload["tasks"]) == len(TASKS) == _COUNT)
    metadata = [development_metadata(task) for task in TASKS.values()]
    origins = {entry["source"].split("/")[0] for entry in metadata}
    families = {entry["family"] for entry in metadata}
    names = set(TASKS)
    sources = set()
    private = []
    for row in payload["tasks"]:
        task = decode_task(row)
        _require(row["source"].split("/")[0] not in origins and row["source"] not in sources
                 and row["family"] not in families and task.slug not in names)
        for existing in (*TASKS.values(), *private):
            check_pair(task, existing)
        names.add(task.slug)
        sources.add(row["source"])
        families.add(row["family"])
        private.append(task)
    return private


def _lock(raw, profile):
    _require(re.fullmatch("[a-f0-9]{64}", profile))
    return {
        "version": 1, "split": "holdout", "count": _COUNT, "screen_version": 1,
        "sha256": hashlib.sha256(raw).hexdigest(), "development_manifest_sha256": profile,
    }


def commitment(raw: bytes, profile: str) -> dict:
    screen(parse_protocol_json(raw))
    return _lock(raw, profile)


def verify_commitment(raw: bytes, profile: str, lock: dict) -> list[Task]:
    # Reject any change before parsing the private contents.
    _require(canonical_json(_lock(raw, profile)) == canonical_json(lock))
    return screen(parse_protocol_json(raw))
