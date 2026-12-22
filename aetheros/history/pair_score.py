"""Offline paired outcomes for the frozen R4-05 order, without dispatch or retries.

The primary metric includes every registered pair, including all incomplete slots.
Only pairs with a definite test outcome on *both* arms count in valid_pairs.
That diagnostic excludes abstentions, invalid edits and execution interruptions.
Rows are derived from verified receipts by the caller. This module checks the
denominator, terminal state and aggregate costs. The caller must also check
individual context limits against each original turn.
"""

from collections import Counter
from itertools import batched

from .admit_catalog import CASES, HUMANIZE

_ORDER = (("H1", "AB"), ("H2", "BA"), ("D1", "BA"), ("D2", "AB"), ("C1", "AB"))
_REPOS = {"P0": HUMANIZE.name, **{case.key: case.repository.name for case in CASES}}
_GRADED = {"passed", "native_failed", "independent_failed", "recheck_failed"}
_STATUSES = _GRADED | {"stopped", "invalid", "off_scope", "timeout", "unknown", "error", "missing"}
MAX_CALLS = 4
CONTEXT_TOKENS = 8192
_COUNTERS = ("calls", "tokens", "elapsed_ms")
_FIELDS = {"id", "case", "arm", "status", "located", "applied", *_COUNTERS}


def schedule(pilot=False):
    if type(pilot) is not bool:
        raise ValueError("invalid pilot flag")
    order = (("P0", "AB"),) if pilot else _ORDER
    return [dict(id=f"{case}-{arm}", case=case, arm=arm)
            for case, arms in order for arm in arms]


def _check(slot, row):
    if (type(row) is not dict or row.keys() != _FIELDS
            or any(row[k] != v for k, v in slot.items())):
        raise ValueError("unexpected paired result or order")
    status, located, applied = row["status"], row["located"], row["applied"]
    if (type(status) is not str or status not in _STATUSES
            or type(located) is not bool or type(applied) is not bool
            or (applied and not located)
            or (status in _GRADED and not applied)
            or (status in {"invalid", "stopped"} and applied)
            or (status in {"missing", "off_scope"} and located)):
        raise ValueError("inconsistent paired result")
    for name in _COUNTERS:
        value = row[name]
        if value is not None and (type(value) is not int or value < 0
                                  or status == "missing" or (status == "unknown" and value == 0)):
            raise ValueError("invalid paired counter")
    calls, tokens = row["calls"], row["tokens"]
    bound = MAX_CALLS if calls is None else calls
    if bound > MAX_CALLS or (tokens is not None and tokens > bound * CONTEXT_TOKENS):
        raise ValueError("paired usage exceeds budget")
    if (calls == 0 or tokens == 0) and (
        calls != tokens or located or status not in {"stopped", "error", "timeout"}
    ):
        raise ValueError("unconfirmed zero usage")


def _arm(rows):
    stats = dict(denominator=len(rows), located=sum(r["located"] for r in rows),
                 applied=sum(r["applied"] for r in rows), passed=sum(r["status"] == "passed" for r in rows),
                 statuses=dict(Counter(r["status"] for r in rows)), observed={}, missing={})
    for key in _COUNTERS:
        known = [r[key] for r in rows if r[key] is not None]
        stats["observed"][key] = sum(known) if known else None
        stats["missing"][key] = [r["id"] for r in rows if r[key] is None]
        stats[key] = sum(known) if len(known) == len(rows) else None
    return stats


def _summary(rows):
    arms = {arm: _arm([r for r in rows if r["arm"] == arm]) for arm in "AB"}
    fixed = dict(both=0, only_A=0, only_B=0, neither=0)
    valid = fixed.copy()
    pairs = []
    for pair in batched(rows, 2):
        a, b = sorted(pair, key=lambda r: r["arm"])
        passed = (a["status"] == "passed", b["status"] == "passed")
        cell = {(True, True): "both", (False, False): "neither",
                (True, False): "only_A", (False, True): "only_B"}[passed]
        complete = a["status"] in _GRADED and b["status"] in _GRADED
        fixed[cell] += 1
        if complete:
            valid[cell] += 1
        pairs.append(dict(case=a["case"], A=a["status"], B=b["status"], valid=complete, cell=cell))
    gain = fixed["only_B"] - fixed["only_A"]
    return dict(denominator=len(pairs), fixed_grid=fixed, valid_grid=valid,
                valid_pairs=sum(valid.values()), gain=gain, percentage_points=100 * gain / len(pairs),
                arms=arms, pairs=pairs)


def summarize(rows, *, pilot=False):
    """Score an ordered terminal ledger. Unstarted slots need explicit missing rows."""
    slots = schedule(pilot)
    if type(rows) is not list or len(rows) != len(slots):
        raise ValueError("incomplete paired ledger")
    repositories = {}
    for slot, row in zip(slots, rows, strict=True):
        _check(slot, row)
        repositories.setdefault(_REPOS[slot["case"]], []).append(row)
    if all(r["status"] == "missing" for r in rows):
        raise ValueError("cannot score an unstarted run")
    return dict(_summary(rows), pilot=pilot,
                by_repo={name: _summary(group) for name, group in repositories.items()})
