"""Read committed Python blobs only. No checkout, working files, filters or remotes."""
import ast
from collections import Counter
from dataclasses import dataclass
from math import log
from pathlib import Path
import re
import subprocess

from aetheros.history.admit_runner import fingerprint
from aetheros.history.snapshot import digest

ENV = dict(PATH="/usr/bin:/bin", GIT_CONFIG_NOSYSTEM="1", GIT_CONFIG_GLOBAL="/dev/null",
           GIT_TERMINAL_PROMPT="0", GIT_NO_LAZY_FETCH="1", GIT_NO_REPLACE_OBJECTS="1",
           GIT_ALLOW_PROTOCOL="")
SAFE = re.compile(r"(?:[A-Za-z_]\w*/)*[A-Za-z_]\w*\.py", re.ASCII)
EXCLUDE = {"venv", "vendor", "node_modules", "build", "dist", "__pycache__", "site_packages"}
STOP = set("a an the is in def if it or of for and to on from return with none not as true false self".split())


def git(root, *args, data=b""):
    return subprocess.run(["git", "--no-pager", *args], cwd=root, env=ENV, input=data, check=True,
                          timeout=20, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL).stdout


def blobs(root, revision):
    raw = git(root, "ls-tree", "-rzl", revision)
    entries = []
    for record in raw.split(b"\0"):
        if not record:
            continue
        meta, name = record.split(b"\t", 1)
        path = name.decode("utf-8", errors="replace")
        if (not SAFE.fullmatch(path) or len(path) > 220 or set(path.split("/")) & EXCLUDE
                or path.rsplit("/", 1)[-1] in {"secrets.py", "credentials.py", "local_settings.py"}):
            continue
        mode, kind, oid, size = meta.split()
        if mode in (b"100644", b"100755") and kind == b"blob":
            if int(size) > 512 * 1024:
                raise ValueError("Python module too large")
            entries.append((path, oid, int(size)))
    if not 0 < len(entries) <= 1500 or sum(e[2] for e in entries) > 12*1024*1024:
        raise ValueError("expected 1–1500 Python files within 12 MiB")
    data = git(root, "cat-file", "--batch", data=b"".join(oid+b"\n" for _, oid, _ in entries))
    result, pos = {}, 0
    for path, oid, size in entries:
        end = data.index(b"\n", pos)
        if data[pos:end].split() != [oid, b"blob", str(size).encode()]:
            raise ValueError("incorrect object")
        result[path] = data[end+1:end+1+size]
        pos = end+size+2
    if pos != len(data):
        raise ValueError("unexpected object stream")
    return result


def terms(text):
    words = re.findall(r"[a-zA-Z_][a-zA-Z_0-9]*", text)
    return {token for name in words for token in [name.lower(), *name.lower().split("_")]
            if len(token) >= 2 and token not in STOP}


def functions(path, source, revision):
    if b"\r" in source or not source.endswith(b"\n"):
        return
    try:
        text = source.decode()
        tree = ast.parse(text)
    except (ValueError, SyntaxError, RecursionError):
        return
    lines = text.split("\n")
    for scope in [tree, *(item for item in tree.body if isinstance(item, ast.ClassDef))]:
        for fn in scope.body:
            if not isinstance(fn, (ast.FunctionDef, ast.AsyncFunctionDef)) or fn.lineno == fn.end_lineno:
                continue
            snippet = "\n".join(lines[fn.lineno-1:fn.end_lineno])
            if len(snippet.encode()) > 3072:
                continue
            symbol = ("" if scope is tree else scope.name+".") + fn.name
            cite = dict(path=path, revision=revision, symbol=symbol, function_start=fn.lineno,
                        start=fn.lineno, end=fn.end_lineno, sha256=digest(snippet.encode()))
            yield cite, terms(symbol), terms(path), terms(snippet)


@dataclass
class Repository:
    name: str
    revision: str
    files: dict
    index: list
    tests: list

    @classmethod
    def open(cls, spec):
        path, sep, pin = str(spec).rpartition("::")
        root = Path(path if sep else str(spec)).expanduser().resolve(strict=True)
        if sep and not re.fullmatch("[a-f0-9]{40}", pin):
            raise ValueError("expected a full commit ID")
        if not (root/".git").exists() and not (root/"objects").is_dir():
            raise ValueError("expected a Git root")
        revision = git(root, "rev-parse", "--verify", (pin if sep else "HEAD")+"^{commit}").decode().strip()
        if not re.fullmatch("[a-f0-9]{40}", revision) or (sep and revision != pin):
            raise ValueError("invalid revision")
        files = blobs(root, revision)
        index, tests = [], []
        for name, source in files.items():
            if re.fullmatch(r"tests/test_\w+\.py", name):
                tests.append(name)
            if ("tests" not in name.split("/") and "test" not in name.split("/")
                    and not name.rsplit("/", 1)[-1].startswith("test_")):
                index.extend(functions(name, source, revision))
        if not index:
            raise ValueError("no supported Python functions")
        return cls(root.name.removesuffix(".git"), revision, files, index, tests)

    @property
    def key(self):
        return fingerprint([self.name, self.revision])

    def describe(self):
        return dict(id=self.key, name=self.name, revision=self.revision, files=len(self.files),
                    functions=len(self.index), tests=len(self.tests),
                    framework="pytest" if any(re.search(rb"(?m)^(?:import pytest|from pytest |def test_)", self.files[p])
                                              for p in self.tests) else "unittest" if self.tests else "none")

    def search(self, issue):
        query = terms(issue)
        df = Counter(t for _, _, _, body in self.index for t in query & body)
        ranked = []
        for cite, names, path, body in self.index:
            common = query & (names | body | path)
            if not common:
                continue
            score = sum((10 if w in names else 3 if w in path else 1) *
                        (1+log((1+len(self.index))/(1+df[w]))) for w in sorted(common))
            if cite["symbol"].split(".")[-1].lower() in query:
                score += 100
            ranked.append((score, cite))
        return [c for _, c in sorted(ranked, key=lambda pair: -pair[0])[:5]]

    def excerpt(self, cite):
        return "\n".join(self.files[cite["path"]].decode().split("\n")[cite["start"]-1:cite["end"]])
