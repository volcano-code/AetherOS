"""Deliver exact function bytes through the existing approved, read-only MCP transport.

Ranking is local. The MCP search authorizes reads of the selected rank's bounded
projection only. No query text or path emitted by the model becomes a tool argument.
"""
from base64 import b64encode
from contextlib import ExitStack
import re
from types import SimpleNamespace
from uuid import UUID

from aetheros.effects.gateway import content_digest
from aetheros.ledger import SQLiteEventStore
from . import locator
from .admission import require
from .admit_runner import fingerprint
from .snapshot import digest


def _project(citation, code):
    raw = code.encode()
    require(0 < len(raw) <= 1024 and digest(raw) == citation["sha256"], "unbound excerpt")
    parts = [b64encode(raw[i:i + 600]).decode() for i in range(0, len(raw), 600)]
    docs = {"src/context.py": repr(fingerprint(citation)),
            "src/parts.py": "".join(f"piece{i} = '{part}'\n" for i, part in enumerate(parts))}
    target = "src/context.py"
    return SimpleNamespace(documents=docs, target=target, index=locator.Index(docs, target)), parts


def _actions(refs, parts):
    request = dict(revision=refs.index.revision, query="piece", k=3, strategy="symbol")
    result = yield "search", request
    hits = sorted(result["citations"], key=lambda c: c["start"])
    require(len(hits) == len(parts), "missing reference part")
    for i, hit in enumerate(hits):
        data = yield "read", {k: hit[k] for k in ("path", "start", "end", "revision")}
        require(data == {"citations": [hit]} and hit["text"] == f"piece{i} = '{parts[i]}'",
                "wrong MCP reference")


def _exchange(refs, parts, dispatch):
    plan = _actions(refs, parts)
    name, args = next(plan)
    proof = []
    while True:
        result, meta = dispatch(name, args)
        require(result == locator.invoke(refs.index, name, args), "MCP reply mismatch")
        proof.append(dict(tool=name, args_sha256=content_digest(args), result_sha256=content_digest(result),
                          receipt=meta))
        try:
            name, args = plan.send(result)
        except StopIteration:
            return proof


def read(citation, code, folder):
    refs, parts = _project(citation, code)
    folder.mkdir(mode=0o700)
    with ExitStack() as stack:
        proof = _exchange(refs, parts, locator._live(stack, refs, folder))
    with SQLiteEventStore(folder / "reads.sqlite") as store:
        for step in proof:
            meta = step["receipt"]
            events = store.verify_stream("effect:" + meta["effect_id"])
            require([e.event_type for e in events] == ["effect.intent_recorded", "effect.permit_issued",
                    "effect.dispatch_started", "effect.settled"]
                    and all(e.payload["action_digest"] == meta["action_sha256"] for e in events[:3])
                    and events[-1].payload["outcome"] == "succeeded"
                    and events[-1].payload["result_digest"] == "sha256:" + step["result_sha256"],
                    "unsettled MCP read")
    return proof


def verify(citation, code, proof, seen):
    refs, parts = _project(citation, code)
    stream = iter(proof)

    def replay(name, args):
        step = next(stream, None)
        require(isinstance(step, dict), "incomplete MCP receipt")
        meta = step["receipt"]
        key = meta["effect_id"]
        require(set(meta) == {"effect_id", "action_sha256", "elapsed_ns"}
                and UUID(key).version == 4 and key not in seen
                and re.fullmatch("sha256:[0-9a-f]{64}", meta["action_sha256"])
                and type(meta["elapsed_ns"]) is int and meta["elapsed_ns"] >= 0, "invalid read receipt")
        seen.add(key)
        return locator.invoke(refs.index, name, args), meta

    require(_exchange(refs, parts, replay) == proof, "changed MCP exchange")
