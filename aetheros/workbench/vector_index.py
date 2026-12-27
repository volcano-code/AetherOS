"""Content-addressed BGE function index. Keep text and embeddings out of review receipts."""

from base64 import b64decode
from collections import OrderedDict
from contextlib import closing
import importlib.util
import math
import os
from pathlib import Path
import re
import sqlite3
from threading import Lock

from aetheros.history import search_v3
from aetheros.history.admission import require
from aetheros.history.admit_runner import fingerprint
from aetheros.history.snapshot import digest
from aetheros.ledger import canonical_json
from scripts import aetheros_vector_worker as worker
from scripts.ci import paired_bge as bge

CHUNK = worker.LIMIT
SCALE = search_v3.worker.SCALE
WORKERS = ("scripts/aetheros_vector_worker.py", "scripts/ci/paired_bge.py")
PROJECTION = "path, split identifier, compact body (448 UTF-8 bytes) v1"
MAX_ROWS = 16384


def _transport():
    # Reuse the byte-pinned networkless launch, mount checks and cleanup in a private
    # module instance. The historical worker and concurrent legacy searches stay intact.
    spec = importlib.util.spec_from_file_location(
        search_v3.__package__ + "._vector_transport", search_v3.__file__
    )
    transport = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(transport)
    transport.WORKERS = WORKERS
    return transport._run


def profile():
    return dict(
        image=search_v3.IMAGE,
        cpu=search_v3.CPU_STACK,
        model=bge.MODEL,
        weights=bge.MODEL_FILES,
        options=bge.OPTIONS,
        dimension=bge.DIMENSION,
        workers=search_v3.container.worker_digest(WORKERS),
        projection=PROJECTION,
        chunk=CHUNK,
    )


def document(repo, cite):
    name = re.sub(r"([a-z])([A-Z])", r"\1 \2", cite["symbol"]).replace("_", " ")
    body = " ".join(repo.excerpt(cite).split()).encode()[:448].decode(errors="ignore")
    return f"{cite['path']} {name[:160]}\n{body}"


def documents(repo, namespace):
    keys, docs = [], {}
    for cite, *_ in repo.index:
        text = document(repo, cite)
        key = fingerprint([namespace, cite["sha256"], text])
        docs[key] = text
        keys.append(key)
    return keys, docs


def _vector(raw):
    require(type(raw) is bytes and len(raw) == bge.FORMAT.size, "invalid vector")
    row = bge.FORMAT.unpack(raw)
    require(math.isclose(math.hypot(*row), 1, abs_tol=1e-4), "invalid vector norm")
    return row


def _encode(encode, texts):
    payload = canonical_json(texts).encode()
    result = encode(payload)
    require(
        type(result) is dict
        and result.keys() == {"input_sha256", "version", "rows"}
        and result["input_sha256"] == digest(payload)
        and type(result["version"]) is str
        and re.fullmatch(r"\d+\.\d+\.\d+", result["version"])
        and type(result["rows"]) is list
        and len(result["rows"]) == len(texts)
        and all(type(r) is str and len(r) == 5464 for r in result["rows"]),
        "unbound vector receipt",
    )
    rows = [b64decode(r, validate=True) for r in result["rows"]]
    for raw in rows:
        _vector(raw)
    return rows


class _Cache:
    """Bounded memory for the UI, optional private SQLite file for offline batch work."""

    def __init__(self, db, memory):
        self.db = db
        self.memory = memory

    def get(self, key):
        if self.db is None:
            return self.memory.get(key)
        row = self.db.execute("SELECT row, seal FROM vectors WHERE key=?", (key,)).fetchone()
        if row is None:
            return None
        raw, seal = row
        require(type(raw) is bytes and seal == digest(key.encode() + raw), "corrupt cached vector")
        return raw

    def save(self, pairs):
        if self.db is None:
            self.memory.update(pairs)
            while len(self.memory) > MAX_ROWS:
                self.memory.popitem(last=False)
        else:
            with self.db:
                self.db.executemany(
                    "INSERT OR IGNORE INTO vectors VALUES (?, ?, ?)",
                    ((k, v, digest(k.encode() + v)) for k, v in pairs),
                )


class VectorIndex:
    def __init__(self, encode=None, path=None):
        self.encode = encode or _transport()
        self.namespace = fingerprint(profile())
        self.path = Path(path) if path is not None else None
        self.memory = OrderedDict()
        self.lock = Lock()

    def score(self, repo, issue):
        require(
            type(issue) is str and issue.strip() and len(issue.encode()) <= 2048,
            "invalid search query",
        )
        with self.lock:
            if self.path is None:
                return self._score(repo, issue, _Cache(None, self.memory))
            try:
                self.path.touch(mode=0o600, exist_ok=False)
            except FileExistsError:
                pass
            require(
                not self.path.is_symlink()
                and self.path.is_file()
                and self.path.stat().st_uid == os.getuid()
                and not self.path.stat().st_mode & 0o077,
                "expected a private vector cache",
            )
            with closing(sqlite3.connect(self.path)) as db:
                db.execute(
                    "CREATE TABLE IF NOT EXISTS vectors(key TEXT PRIMARY KEY, row BLOB, seal TEXT)"
                )
                return self._score(repo, issue, _Cache(db, None))

    def _score(self, repo, issue, cache):
        require(0 < len(repo.index) <= MAX_ROWS, "unsupported index size")
        keys, docs = documents(repo, self.namespace)
        rows = {k: cache.get(k) for k in docs}
        missing = [k for k, raw in rows.items() if raw is None]
        # Query vectors are ephemeral, even for an explicitly persisted index.
        todo = [None, *missing]
        for offset in range(0, len(todo), CHUNK):
            batch = todo[offset : offset + CHUNK]
            texts = [issue if k is None else docs[k] for k in batch]
            encoded = _encode(self.encode, texts)
            rows.update(zip(batch, encoded, strict=True))
            cache.save((k, rows[k]) for k in batch if k is not None)
        query = _vector(rows[None])
        norm = math.hypot(*query)
        scores = []
        for k in keys:
            v = _vector(rows[k])
            scores.append(round(math.sumprod(query, v) * SCALE / (norm * math.hypot(*v))))
        return dict(
            documents=fingerprint(keys),
            query=digest(issue.encode()),
            profile=self.namespace,
            cosines=scores,
            misses=len(missing),
            hits=len(docs) - len(missing),
            batches=(len(todo) + CHUNK - 1) // CHUNK,
        )
