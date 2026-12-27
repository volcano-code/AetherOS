"""Durable, single-use evaluation slots. A started slot never goes back to the queue."""

from collections import Counter
import json
import os
import re
from pathlib import Path

from .admission import require
from .admit_runner import fingerprint
from aetheros.integrations.hermes.workspace_client import parse_protocol_json


def _sync(path):
    fd = os.open(path, os.O_RDONLY | os.O_DIRECTORY)
    try:
        os.fsync(fd)
    finally:
        os.close(fd)


def _put(path, data):
    require(not path.is_symlink(), "unsafe ledger record")
    raw = json.dumps(data, ensure_ascii=False, allow_nan=False, separators=(",", ":")).encode()
    with path.open("xb") as output:
        output.write(raw)
        output.flush()
        os.fsync(output.fileno())
    _sync(path.parent)
    return path


def _load(path):
    require(path.is_file() and not path.is_symlink(), "missing or unsafe ledger record")
    return parse_protocol_json(path.read_bytes())


def _check(plan):
    keys = plan["tasks"]
    models = plan["models"]
    require(
        keys
        and all(re.fullmatch(r"[A-Z][0-9]{2,4}", k) for k in keys)
        and len(keys) == len(set(keys)),
        "invalid task identity",
    )
    require(
        models and len(set(models)) == len(models) and set(models) <= set(plan["arms"]),
        "invalid treatment",
    )
    size, lim = plan["shard_size"], plan["requests"]
    require(
        type(size) is type(lim) is int and 0 < size <= 12 and 0 < lim <= 4 and size * lim <= 48,
        "session request budget",
    )


class Ledger:
    @classmethod
    def create(cls, root, plan):
        _check(plan)
        root = Path(root)
        root.mkdir(mode=0o700)
        _sync(root.parent)
        _put(root / "plan.json", plan)
        return cls(root, plan)

    def __init__(self, root, plan):
        _check(plan)
        self.root = Path(root)
        self.plan = _load(self.root / "plan.json")
        self.pin = fingerprint(self.plan)
        require(self.pin == fingerprint(plan), "changed study plan")

    def shard(self, key):
        require(key in self.plan["tasks"], "unknown task")
        return 1 + self.plan["tasks"].index(key) // self.plan["shard_size"]

    def identity(self, key):
        return dict(plan=self.pin, task=key, shard=self.shard(key))

    def claim(self, key):
        identity = self.identity(key)
        folder = self.root / key
        try:
            folder.mkdir(mode=0o700)
        except FileExistsError as exc:
            raise ValueError("already started, do not retry") from exc
        _sync(self.root)
        _put(folder / "claim.json", identity)
        return _Claim(self, identity, folder)

    def envelope(self, key):
        identity = self.identity(key)
        folder = self.root / key
        require(
            not folder.is_symlink() and _load(folder / "claim.json") == identity, "invalid claim"
        )
        data = _load(folder / "sealed.json")
        require(
            data["identity"] == identity
            and fingerprint({k: v for k, v in data.items() if k != "sha256"}) == data["sha256"],
            "seal mismatch",
        )
        pairs = []
        counts = Counter()
        for i, entry in enumerate(data["trail"], 1):
            req = _load(folder / f"{i:02d}.request")
            ack = _load(folder / f"{i:02d}.receipt")
            arm = req["arm"]
            require(
                arm in self.plan["models"]
                and req["identity"] == identity
                and req["n"] == i
                and ack["bind"] == fingerprint(req),
                "unbound request",
            )
            counts[arm] += 1
            require(counts[arm] <= self.plan["requests"], "over budget")
            pairs.append([fingerprint(req), fingerprint(ack["receipt"])])
        require(
            data["trail"] == pairs and len(list(folder.iterdir())) == 2 + 2 * len(pairs),
            "unaccounted request",
        )
        return data

    def read(self, key):
        return self.envelope(key)["result"]

    def status(self):
        status = dict(sealed=[], unknown=[], interrupted=[], waiting=[])
        for key in self.plan["tasks"]:
            folder = self.root / key
            require(not folder.is_symlink(), "unsafe slot")
            if not folder.exists():
                state = "waiting"
            elif (folder / "sealed.json").exists():
                self.envelope(key)
                state = "sealed"
            else:
                state = "interrupted"
                for path in folder.glob("*.request"):
                    try:
                        receipt = _load(path.with_suffix(".receipt"))
                        require(
                            receipt["bind"] == fingerprint(_load(path)) and receipt["receipt"],
                            "receipt drift",
                        )
                    except (ValueError, OSError, KeyError, TypeError):
                        state = "unknown"
                        break
            status[state].append(key)
        return status

    def complete(self):
        require(self.status()["sealed"] == self.plan["tasks"], "unsealed study")
        return {k: self.read(k) for k in self.plan["tasks"]}


class _Claim:
    def __init__(self, ledger, identity, folder):
        self.identity = identity
        self.plan = ledger.plan
        self.folder = folder
        self.output = folder / "sealed.json"
        self.counts = Counter()
        self.pending = None
        self.trail = []

    def start(self, arm, prompt):
        require(
            not self.output.exists()
            and self.pending is None
            and arm in self.plan["models"]
            and self.counts[arm] < self.plan["requests"],
            "no permission for another request",
        )
        n = len(self.trail) + 1
        req = dict(identity=self.identity, arm=arm, n=n, prompt=fingerprint(prompt))
        path = _put(self.folder / f"{n:02d}.request", req)
        self.pending = (fingerprint(req), path)
        self.counts[arm] += 1
        return path

    def received(self, receipt):
        require(self.pending and receipt and not self.output.exists(), "no in-flight request")
        bind, path = self.pending
        _put(path.with_suffix(".receipt"), dict(bind=bind, receipt=receipt))
        self.trail.append([bind, fingerprint(receipt)])
        self.pending = None

    def seal(self, result, receipts):
        require(
            self.pending is None
            and not self.output.exists()
            and [fingerprint(x) for x in receipts] == [t[1] for t in self.trail],
            "unmatched receipts or closed",
        )
        data = dict(identity=self.identity, trail=self.trail, result=result)
        _put(self.output, dict(data, sha256=fingerprint(data)))
