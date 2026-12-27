"""Private, content-pinned test dependencies. No installer, import or project build hooks."""

from base64 import b64decode, b64encode, urlsafe_b64encode
import csv
from hashlib import sha256
import os
from pathlib import Path
import re
import subprocess

from aetheros.history.admission import require
from aetheros.history.snapshot import digest
from aetheros.integrations.hermes.workspace_client import parse_protocol_json
from aetheros.ledger import canonical_json
from .local_repository import SAFE, git

MAX_MODULES = 2048
MAX_BYTES = 16 * 1024**2
MAX_BUNDLE = 24 * 1024**2
PO = re.compile(r"src/\w+/locale/[\w@-]+/LC_MESSAGES/\w+\.po", re.ASCII)
HEX = re.compile("[0-9a-f]{64}")


def python_name(name):
    return (
        isinstance(name, str)
        and len(name) <= 240
        and SAFE.fullmatch(name)
        and not {"test", "tests", "__pycache__"}.intersection(name.split("/"))
    )


def _read(record, modules):
    record = Path(record)
    dist = record.parent.name.removesuffix(".dist-info")
    require(
        record.name == "RECORD"
        and not record.is_symlink()
        and record.parent.name.endswith(".dist-info")
        and re.fullmatch(r"[A-Za-z0-9_.+-]{1,100}", dist)
        and record.stat().st_size <= 2**20,
        "expected a local wheel RECORD",
    )
    root = record.parent.parent.resolve(strict=True)
    raw = record.read_bytes()
    before = len(modules)
    for name, checksum, size in csv.reader(raw.decode().splitlines()):
        if not python_name(name):
            continue
        path = root / name
        require(
            path.is_file()
            and path.resolve() == path
            and name not in modules
            and len(modules) < MAX_MODULES
            and size == str(path.stat().st_size)
            and int(size) <= 2**20,
            "unsupported distribution member",
        )
        data = path.read_bytes()
        code = urlsafe_b64encode(sha256(data).digest()).decode().rstrip("=")
        require(checksum == "sha256=" + code and len(data) == int(size), "distribution changed")
        modules[name] = data
    require(len(modules) > before, "no eligible Python modules")
    return dist, digest(raw)


def compile_po(tool, data):
    tool = Path(tool)
    require(tool.is_absolute() and tool.is_file(), "explicit local msgfmt required")
    return subprocess.run(
        [tool, "--check", "-o", "-", "-"],
        input=data,
        stdout=subprocess.PIPE,
        stderr=subprocess.DEVNULL,
        check=True,
        timeout=10,
        env={"LANG": "C.UTF-8"},
    ).stdout


def _catalogs(source, msgfmt):
    folder, _, ref = source.rpartition("::")
    require(folder and re.fullmatch("[a-f0-9]{40}", ref), "pin a translation revision")
    catalogs = {}
    for row in git(folder, "ls-tree", "-rzl", ref).split(b"\0"):
        if not row:
            continue
        meta, name = row.split(b"\t", 1)
        key = name.decode(errors="replace")
        mode, kind, oid, size = meta.split()
        if mode != b"100644" or kind != b"blob" or not PO.fullmatch(key):
            continue
        require(len(catalogs) < 128 and int(size) <= 256 * 1024, "translation limit")
        data = git(folder, "cat-file", "blob", oid.decode())
        binary = compile_po(msgfmt, data)
        require(
            binary.startswith((b"\xde\x12\x04\x95", b"\x95\x04\x12\xde"))
            and len(binary) <= 256 * 1024,
            "unsupported GNU catalog",
        )
        catalogs[key] = dict(source=digest(data), content=b64encode(binary).decode())
    require(catalogs, "no translations found")
    return catalogs


def build(records, output, *, source=None, msgfmt=None):
    """Runs only during explicit offline preparation, never during test approval."""
    require(1 <= len(records) <= 32 and bool(source) == bool(msgfmt), "invalid dependency set")
    modules, releases = {}, {}
    for record in records:
        name, checksum = _read(record, modules)
        require(
            name not in releases and sum(map(len, modules.values())) <= MAX_BYTES,
            "duplicate or oversized dependency",
        )
        releases[name] = checksum
    bundle = dict(
        format="aetheros.test-dependencies.v1",
        releases=releases,
        modules={key: b64encode(data).decode() for key, data in modules.items()},
        catalogs=_catalogs(source, msgfmt) if source else {},
        compiler=digest(Path(msgfmt).read_bytes()) if msgfmt else None,
    )
    payload = canonical_json(bundle).encode()
    require(len(payload) <= MAX_BUNDLE, "oversized dependency bundle")
    with os.fdopen(os.open(output, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600), "wb") as f:
        f.write(payload)
    return digest(payload)


def read(path, expected):
    path = Path(path)
    require(
        HEX.fullmatch(expected)
        and path.is_file()
        and not path.is_symlink()
        and path.stat().st_size <= MAX_BUNDLE,
        "invalid dependency bundle",
    )
    data = path.read_bytes()
    require(digest(data) == expected, "dependency bundle changed")
    obj = parse_protocol_json(data)
    require(
        isinstance(obj, dict)
        and set(obj) == {"format", "releases", "modules", "catalogs", "compiler"}
        and obj["format"] == "aetheros.test-dependencies.v1"
        and isinstance(obj["modules"], dict)
        and 1 <= len(obj["modules"]) <= MAX_MODULES
        and isinstance(obj["releases"], dict)
        and 1 <= len(obj["releases"]) <= 32
        and all(
            re.fullmatch(r"[A-Za-z0-9_.+-]{1,100}", n) and HEX.fullmatch(s)
            for n, s in obj["releases"].items()
        )
        and isinstance(obj["catalogs"], dict)
        and len(obj["catalogs"]) <= 128
        and (not obj["catalogs"] or HEX.fullmatch(obj["compiler"])),
        "invalid test dependency metadata",
    )
    modules, catalogs = {}, {}
    for name, code in obj["modules"].items():
        require(python_name(name), "unsupported module path")
        modules[name] = b64decode(code, validate=True)
        require(len(modules[name]) <= 2**20, "module limit")
    require(sum(map(len, modules.values())) <= MAX_BYTES, "oversized dependency")
    for name, row in obj["catalogs"].items():
        require(PO.fullmatch(name) and HEX.fullmatch(row["source"]), "invalid translation path")
        raw = b64decode(row["content"], validate=True)
        require(
            len(raw) <= 256 * 1024 and raw.startswith((b"\xde\x12\x04\x95", b"\x95\x04\x12\xde")),
            "invalid catalog",
        )
        catalogs[name] = (row["source"], raw)
    return modules, catalogs, dict(releases=obj["releases"], compiler=obj["compiler"])
