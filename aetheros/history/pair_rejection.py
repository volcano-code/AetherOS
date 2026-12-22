"""Account for a definitively rejected B response, never for an interrupted dispatch."""

from contextlib import closing
from datetime import datetime
import json
import re
import sqlite3
import stat

from aetheros.effects.gateway import DispatchScope, PreparedDispatch, ToolIdentity, content_digest
from aetheros.integrations.hermes.workspace_client import parse_protocol_json
from aetheros.ledger import GENESIS_HASH, LedgerEvent
from aetheros.ledger.models import verify_event
from aetheros.retrieval.protocol import invoke
from . import locator, pair_agent as agent
from .admission import require
from .admit_runner import fingerprint
from .pilot_files import _encoded
from .snapshot import digest


_REJECTIONS = {"invalid locator output", "invalid search", "invalid read rank",
               "invalid citation decision", "duplicate protocol field", "non-finite protocol value"}
_EVENTS = ["effect.intent_recorded", "effect.permit_issued", "effect.dispatch_started",
           "effect.settled"]


def _replay(task, trace):
    require(type(trace) is dict and trace.keys() == {"turns", "elapsed_ms", "ledger_sha256"},
            "invalid rejection trace")
    turns, elapsed, ledger = trace["turns"], trace["elapsed_ms"], trace["ledger_sha256"]
    require(type(turns) is list and 1 <= len(turns) <= 3, "unexpected rejection turn count")
    require((ledger is None if len(turns) == 1 else
             type(ledger) is str and re.fullmatch("[0-9a-f]{64}", ledger)),
            "unconfirmed locator reads")
    refs = task.index()
    reads = []
    attempts = 0

    def replay(name, args):
        nonlocal attempts
        attempts += 1
        result = invoke(refs.index, name, args)
        reads.append((name, args, content_digest(result)))
        return result, {}

    plan = locator._plan(refs, task.issue, replay)
    next(plan)
    for i, turn in enumerate(turns, 1):
        try:
            plan.send(turn)
        except StopIteration:
            raise ValueError("completed locator cannot be a rejection") from None
        except ValueError as exc:
            # The only acceptable failure is in the final answer itself. In particular
            # prompt/usage errors, budget failures and read errors remain interruptions.
            if not (isinstance(exc, json.JSONDecodeError) or str(exc) in _REJECTIONS):
                raise
            require(i == len(turns) and attempts == len(reads) == i - 1,
                    "unexplained locator activity")
            reason = "invalid JSON" if isinstance(exc, json.JSONDecodeError) else str(exc)
            break
    else:
        raise ValueError("unconfirmed rejection")
    usage = agent.checked_usage(turns)
    require(type(elapsed) is int and usage["provider_ms"] <= elapsed <= agent.SECONDS * 1000,
            "proposal time budget")
    used = 0
    if len(reads) == 2:
        citation, = invoke(refs.index, "read", reads[1][1])["citations"]
        used = len(refs.source(citation)[1].encode())
    require(used <= agent.EVIDENCE_BYTES, "over locator evidence limit")
    location = dict(status="invalid", citation=None, reason=reason)
    receipt = dict(arm="B", revision=task.revision, issue_sha256=digest(task.issue.encode()),
                   index_revision=refs.index.revision, trace_sha256=fingerprint(trace),
                   location=location, located=False, status="invalid", elapsed_ms=elapsed,
                   evidence_bytes=used, candidate_sha256=None, patch_sha256=None, **usage)
    return receipt, reads


def reconstruct(task, trace):
    """Reproduce only a malformed locator answer from the public transcript."""
    try:
        return _replay(task, trace)[0]
    except (AttributeError, KeyError, TypeError, IndexError) as exc:
        raise ValueError("incomplete locator transcript") from exc


def _verify_reads(path, reads):
    """The local ledger must contain exactly the replayed successful MCP operations."""
    with closing(sqlite3.connect(path.absolute().as_uri() + "?mode=ro&immutable=1", uri=True)) as db:
        db.row_factory = sqlite3.Row
        rows = db.execute("SELECT * FROM ledger_events ORDER BY rowid LIMIT 9").fetchall()
    require(len(rows) == 4 * len(reads), "unexpected local reads")
    for i, (name, args, result_hash) in enumerate(reads):
        previous = GENESIS_HASH
        events = []
        for number, row in enumerate(rows[4*i:4*i+4], 1):
            data = dict(row)
            event = LedgerEvent(payload=parse_protocol_json(data.pop("payload_json").encode()), **data)
            verify_event(event, previous, number)
            previous = event.event_hash
            events.append(event)
        first = events[0].payload
        context = dict(first["context"])
        tool = ToolIdentity(context.pop("tool_name"), context.pop("schema_digest"),
                            context.pop("capability_digest"))
        expiry = datetime.fromisoformat(context.pop("expires_at"))
        action = PreparedDispatch(first["effect_id"], DispatchScope(**context), tool, args, expiry)
        settled = events[-1].payload
        require(tool.name == name and [event.event_type for event in events] == _EVENTS
                and all(e.stream_id == action.stream_id and e.payload["effect_id"] == action.effect_id
                        for e in events)
                and all(e.payload["action_digest"] == action.action_digest for e in events[:3])
                and settled["outcome"] == "succeeded"
                and settled["result_digest"] == "sha256:" + result_hash, "unsettled MCP dispatch")


def _read(path):
    info = path.lstat()
    require(stat.S_ISREG(info.st_mode) and info.st_nlink == 1 and 0 < info.st_size < 4 * 1024**2,
            "nonregular rejection evidence")
    return path.read_bytes()


def from_disk(task, slot_dir, elapsed_ms):
    """Read closed raw attempts before freezing or verify the same files after freezing."""
    try:
        state = slot_dir / "autonomous"
        require(not slot_dir.is_symlink() and not state.is_symlink(), "linked rejection directory")
        root = {p.name for p in slot_dir.iterdir()}
        require(root in ({"autonomous"}, {"autonomous", "trace.json", "proposal.json"}),
                "unexpected activity after rejection")
        turns, filenames = [], set()
        for n in range(1, 4):
            filename = f"turn-{n}.json"
            if not (state / filename).exists():
                break
            raw = _read(state / filename)
            turn = parse_protocol_json(raw)
            marker = f"turn-{n}.started"
            require(_encoded(turn) == raw and _read(state / marker) == turn["prompt_sha256"].encode(),
                    "altered raw turn")
            filenames.update((filename, marker))
            turns.append(turn)
        ledger = None
        db = state / "reads.sqlite"
        if len(turns) > 1:
            filenames.add(db.name)
            ledger = digest(_read(db))
        require({p.name for p in state.iterdir()} == filenames, "extra or missing locator activity")
        trace = dict(turns=turns, elapsed_ms=elapsed_ms, ledger_sha256=ledger)
        receipt, reads = _replay(task, trace)
        if reads:
            _verify_reads(db, reads)
        if "trace.json" in root:
            require(_read(slot_dir / "trace.json") == _encoded(trace)
                    and _read(slot_dir / "proposal.json") == _encoded(receipt), "rejection changed")
        return trace
    except (AttributeError, OSError, KeyError, TypeError, IndexError, sqlite3.Error) as exc:
        raise ValueError("invalid local rejection evidence") from exc
