"""Read-only test overlays for two operator-selected Git snapshots. No project import."""

import ast
from dataclasses import dataclass
from pathlib import Path
import re
import tomllib

from aetheros.history.admission import require
from aetheros.history.admit_runner import fingerprint, hashes
from aetheros.history.snapshot import digest
from . import native_bundle
from .local_repository import EXCLUDE, Repository, git

CONFIG = {"pyproject.toml", "pytest.ini", "setup.cfg", "tox.ini"}
TEST = re.compile(r"tests/(?:[A-Za-z_]\w*/)*(?:test_\w+|\w+_test)\.py", re.ASCII)
DATA = re.compile(
    r"tests/(?:[A-Za-z_]\w*/)*(?:fixtures|data|resources)/(?:[\w-]+/)*"
    r"[\w-]+\.(?:csv|json|txt|toml|yaml|yml)",
    re.ASCII,
)
PRIVATE = re.compile(
    r"(?:secret|credential|password|token|private|local_settings|api[_-]?key)", re.I
)
ENTRY = re.compile(r"[A-Za-z_]\w*(?:\.[A-Za-z_]\w*)*:[A-Za-z_]\w*", re.ASCII)
VERSION_FILE = re.compile(r"src/(?:[A-Za-z_]\w*/)+_version\.py", re.ASCII)


def _extras(root, revision, catalogs):
    """Only small regular config and fixture blobs from the pinned tree."""
    selected = {}
    total = 0
    for raw in git(root, "ls-tree", "-rzl", revision).split(b"\0"):
        if not raw:
            continue
        meta, name = raw.split(b"\t", 1)
        key = name.decode("utf-8", errors="replace")
        if key in catalogs:
            mode, kind, oid, size = meta.split()
            checksum, compiled = catalogs[key]
            require(
                mode == b"100644"
                and kind == b"blob"
                and int(size) <= 256 * 1024
                and digest(git(root, "cat-file", "blob", oid.decode())) == checksum,
                "translation source changed",
            )
            selected[key[:-2] + "mo"] = compiled
            total += len(compiled)
            continue
        if key not in CONFIG and (
            not DATA.fullmatch(key)
            or len(key) > 220
            or PRIVATE.search(key)
            or EXCLUDE.intersection(key.split("/"))
        ):
            continue
        mode, kind, oid, size = meta.split()
        if mode not in (b"100644", b"100755") or kind != b"blob":
            continue
        total += int(size)
        require(int(size) <= 256 * 1024 and total <= 2**21 and len(selected) < 128, "fixture limit")
        selected[key] = git(root, "cat-file", "blob", oid.decode())
    require(
        sum(p.endswith(".mo") for p in selected) == len(catalogs)
        and total <= 2**21
        and len(selected) <= 128,
        "missing or oversized translations",
    )
    return selected


def _metadata(files):
    config = tomllib.loads(files.get("pyproject.toml", b"").decode())
    scripts = config.get("project", {}).get("scripts", {})
    require(isinstance(scripts, dict) and len(scripts) <= 32, "invalid console scripts")
    for name, entry in scripts.items():
        require(
            re.fullmatch(r"[A-Za-z][A-Za-z0-9_.-]{0,63}", name)
            and isinstance(entry, str)
            and len(entry) <= 160
            and ENTRY.fullmatch(entry),
            "unsupported script declaration",
        )
    hatch = config.get("tool", {}).get("hatch", {})
    vcs = hatch.get("build", {}).get("hooks", {}).get("vcs", {})
    version = vcs.get("version-file")
    if version is not None:
        require(
            isinstance(version, str) and VERSION_FILE.fullmatch(version), "invalid version file"
        )
        prefix = version.rpartition("/")[0] + "/"
        require(any(p.startswith(prefix) for p in files), "no package for version file")
    return scripts, version


def _selectors(files):
    choices = sorted(p for p in files if TEST.fullmatch(p))
    if not choices:
        return []
    methods = []
    for path in choices:
        try:
            tree = ast.parse(files[path].decode())
        except (SyntaxError, UnicodeError, RecursionError, ValueError):
            continue
        for cls in tree.body:
            if isinstance(cls, ast.ClassDef) and re.fullmatch(r"Test\w*", cls.name, re.ASCII):
                methods.extend(
                    f"{path}::{cls.name}::{fn.name}"
                    for fn in cls.body
                    if isinstance(fn, ast.FunctionDef)
                    and re.fullmatch(r"test_\w+", fn.name, re.ASCII)
                )
    return ["tests", *choices, *dict.fromkeys(methods[:512])]


def _dependencies(specs):
    require(len(specs) <= 4, "too many test dependencies")
    data, pins, catalogs, claimed = {}, [], {}, set()
    for spec in specs:
        require("::" in str(spec), "use an immutable commit for each test dependency")
        path, sep, checksum = str(spec).rpartition("::sha256:")
        if sep:
            modules, locale, metadata = native_bundle.read(path, checksum)
            require(not catalogs.keys() & locale.keys(), "duplicate translations")
            catalogs.update(locale)
            pin = dict(revision=checksum, **metadata)
        else:
            dep = Repository.open(spec)
            src = {p.split("/")[1] for p in dep.files if re.fullmatch(r"src/\w+/__init__\.py", p)}
            modules = {
                p[4:]: data
                for p, data in dep.files.items()
                if p.startswith("src/") and p.split("/")[1] in src
            }
            pin = dict(revision=dep.revision)
        packages = {p.split("/")[0].removesuffix(".py") for p in modules}
        require(packages and not packages & claimed, "package conflict")
        claimed.update(packages)
        data.update(modules)
        pins.append(dict(packages=sorted(packages), **pin))
    require(
        sum(map(len, data.values())) <= native_bundle.MAX_BYTES
        and len(data) <= native_bundle.MAX_MODULES,
        "dependency limit",
    )
    return data, pins, catalogs


@dataclass(frozen=True)
class Plan:
    parent: dict
    reference: dict
    common: dict
    deps: dict
    entries: dict
    description: dict

    @property
    def binding(self):
        return fingerprint(self.description)


def _source(files):
    return {
        p: raw for p, raw in files.items() if not (p.startswith("tests/") or p == "conftest.py")
    }


class Registry:
    """Only adjacent commits of the same configured checkout are eligible for comparison."""

    def __init__(self, specs, repos, dependencies=()):
        self.repos = {r.key: r for r in repos}
        self.deps, self.pins, catalogs = _dependencies(dependencies)
        self.parents, self.extras, self.choices, self.blocked = {}, {}, {}, {}
        roots = {
            key: Path(str(spec).split("::")[0]).expanduser().resolve(strict=True)
            for key, spec in specs.items()
        }
        for key, repo in self.repos.items():
            root = roots[key]
            self.choices[key] = _selectors(repo.files)
            raw = git(root, "cat-file", "commit", repo.revision).split(b"\n\n", 1)[0]
            match = re.search(rb"^parent ([a-f0-9]{40})$", raw, re.M)
            if match:
                for other, entry in self.repos.items():
                    if roots[other] == root and entry.revision == match[1].decode():
                        self.parents[key] = other
            try:
                self.extras[key] = _extras(root, repo.revision, catalogs)
                _metadata({**repo.files, **self.extras[key]})
            except (ValueError, RecursionError, AttributeError, TypeError):
                self.blocked[key] = "unsupported_config"

    def selectors(self, key):
        return list(self.choices[key])

    def compare(self, before, after, suite):
        require(
            before in self.repos
            and after in self.repos
            and (before == after or self.parents.get(after) == before),
            "unrelated revisions",
        )
        require(
            before not in self.blocked and after not in self.blocked, "unsupported configuration"
        )
        require(suite in self.choices[after], "unknown native suite")
        a, b = self.repos[before], self.repos[after]
        for key in CONFIG:
            require(
                self.extras[before].get(key) == self.extras[after].get(key), "configuration changed"
            )
        parent, reference = _source(a.files), _source(b.files)
        common = {p: v for p, v in b.files.items() if p not in reference}
        common.update(self.extras[after])
        entries, version = _metadata({**b.files, **self.extras[after]})
        generated = []
        if version and version not in reference and version not in parent:
            common[version] = b'__version__ = "0+offline"\n'
            generated.append(version)
        packages = {p.split("/")[0].removesuffix(".py") for p in self.deps}
        for sources in (parent, reference):
            require(not sources.keys() & common.keys(), "overlapping input sets")
            names = {p.removeprefix("src/").split("/")[0].removesuffix(".py") for p in sources}
            require(not packages & names, "dependency shadows project")
        description = dict(
            repo=before,
            reference=after,
            parent_revision=a.revision,
            revision=b.revision,
            suite=suite,
            tests=fingerprint(hashes(common)),
            dependencies=self.pins,
            dependency_digest=fingerprint(hashes(self.deps)),
            generated=generated,
            config=sorted(CONFIG.intersection(common)),
            fixtures=sum(bool(DATA.fullmatch(p)) for p in common),
            catalogs=sum(p.endswith(".mo") for p in common),
            entries=entries,
            original=fingerprint(hashes(parent)),
            comparison=fingerprint(hashes(reference)),
        )
        return Plan(parent, reference, common, self.deps, entries, description)

    def describe(self):
        records = []
        for key in self.repos:
            for before in [key, *([self.parents[key]] if key in self.parents else [])]:
                problem = self.blocked.get(key) or self.blocked.get(before)
                if not problem and not self.choices[key]:
                    problem = "no_tests"
                if not problem:
                    try:
                        plan = self.compare(before, key, "tests")
                    except ValueError:
                        problem = "incompatible_environment"
                records.append(
                    dict(
                        repo=before,
                        reference=key,
                        problem=problem,
                        suites=[] if problem else self.selectors(key),
                        environment=None if problem else plan.description,
                    )
                )
        return records
