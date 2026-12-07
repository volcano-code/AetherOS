"""Composable, immutable decision writes; preparing a plan grants no authority."""

from collections.abc import Mapping
from dataclasses import dataclass
from types import MappingProxyType

from aetheros.ledger import EventAppend


@dataclass(frozen=True, slots=True)
class DecisionWritePlan:
    """Existing domain decision events and the snapshots that admit them.

    A trusted application may add its own authentication audit and guards to
    the same transaction. Neither constructing nor returning this object writes
    an event, issues an execution permit, or invokes an external operation.
    """

    events: tuple[EventAppend, ...]
    expected_heads: Mapping[str, str]

    def __post_init__(self):
        events = tuple(self.events)
        heads = dict(self.expected_heads)
        if not all(isinstance(event, EventAppend) for event in events):
            raise TypeError("decision events must be EventAppend requests")
        if any(event.stream_id not in heads for event in events):
            raise ValueError("every decision event requires a source guard")
        if any(type(key) is not str or not key.strip() or type(value) is not str
               or len(value) != 64 or any(c not in "0123456789abcdef" for c in value)
               for key, value in heads.items()):
            raise ValueError("decision guards must be exact stream hashes")
        object.__setattr__(self, "events", events)
        object.__setattr__(self, "expected_heads", MappingProxyType(heads))
