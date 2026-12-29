"""Recognize a new failure site even if a driver returns the same exception name."""

import ast
from dataclasses import dataclass

from aetheros.history.admit_runner import fingerprint
from . import causal_edit, causal_fragments as fragments, causal_actions, reliable_agent
from .causal_evidence import Profile
from .edit_policy import check


@dataclass(frozen=True)
class Continuation:
    prior: dict
    profile: Profile
    sources: dict
    observations: list
    movement: dict

    def combine(self, repo, sites, next_step):
        left, right = self.prior["edits"], next_step["edits"]
        check(
            len(left) == len(right) == 1
            and right[0]["at"] == self.movement["to"]
            and left[0]["at"] != right[0]["at"],
            "scope",
            "invalid_anchor",
        )
        # The second edit was checked in isolation. Revalidate both in the parent
        # coordinates, with no exception for protected effects or overlapping spans.
        combined = [*left, *right]
        code, modules, diff = causal_edit.render(repo, sites, combined)
        answer = dict(
            edits=combined,
            code=code,
            modules=modules,
            diff=diff,
            repairs=self.prior["repairs"] + next_step["repairs"],
        )
        fragments.preserve_callbacks(self.profile, answer)
        return answer

    def rule(self, repo, sites, sources, rows):
        for item in fragments.catalog(repo, sites, sources, self.profile):
            try:
                pair = self.combine(repo, sites, item.proposal)
                key = fragments.identity(pair)
                if any(r.get("syntax") == key for r in rows):
                    continue
                return causal_actions.Action(
                    item.at,
                    item.kind,
                    item.python,
                    key,
                    reliable_agent._hypothesis(pair["edits"][-1]),
                    pair,
                )
            except fragments.INVALID:
                continue
        return None

    def compile_change(self, repo, sites, sources, profile, at, python):
        single = fragments.compile_change(repo, sites, sources, profile, at, python)
        return self.combine(repo, sites, single)

    @property
    def patch(self):
        return fingerprint(self.prior["diff"])


def _point(profile, i):
    hits = [at for at, indices in profile.origins.items() if i in indices]
    return hits[0] if len(hits) == 1 else None


def _shape(profile):
    return {at: (type(n), n.lineno, n.end_lineno) for at, n in profile.flow.nodes.items()}


def moved(ticket, hit, sources, profile, row, proposal):
    """Require a stable layout and an observed transition past the changed site.

    An exception type by itself cannot authorize a second change. The next target
    must be an untouched statement newly reached by every remaining failed input.
    """
    first = proposal["edits"]
    if (
        len(first) != 1
        or first[0]["op"] not in ("header", "replace")
        or first[0]["at"] != row["at"]
        or row["feedback"]["regressed"]
        or not row["feedback"]["failed"]
    ):
        return None
    updated = sources | proposal["code"]
    if any(updated[tag].count("\n") != text.count("\n") for tag, text in sources.items()):
        return None
    parent, actual = hit["observations"], row["observed"]
    indexes = row["feedback"]["failed"]
    if any(
        parent[i]["value"][0] != "error"
        or parent[i]["value"] != actual[i]["value"]
        or _point(profile, i) != row["at"]
        for i in indexes
    ):
        return None
    aliases = {"B": hit.get("edge", {}).get("name")}
    fresh = Profile(updated, actual, ticket.expected, ticket.issue, aliases=aliases)
    if _shape(fresh) != _shape(profile):
        return None
    targets = {_point(fresh, i) for i in indexes}
    if len(targets) != 1:
        return None
    at = targets.pop()
    if (
        at not in fresh.ranked
        or at == row["at"]
        or ast.dump(fresh.flow.nodes[at]) != ast.dump(profile.flow.nodes[at])
    ):
        return None
    for i in indexes:
        path = fresh.paths[i]
        if (
            at in profile.paths[i]
            or at not in path
            or row["at"] not in path
            or path.index(row["at"]) >= path.index(at)
        ):
            return None
    # Use original coordinates for compilation, updated source for the next prompt.
    local = Profile(sources, actual, ticket.expected, ticket.issue, aliases=aliases)
    local.ranked = [at]
    return Continuation(
        proposal, local, updated, actual, dict(source=row["at"], to=at, cases=indexes)
    )
