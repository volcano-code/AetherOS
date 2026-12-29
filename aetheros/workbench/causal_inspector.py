"""Read-only, visit-specific explanations derived from verified public executions."""

import ast
from collections import defaultdict
from difflib import SequenceMatcher
from aetheros.history.admission import require
from aetheros.history.fourteen_score import same
from . import causal_evidence


def changes(before, after):
    """Source-relative changed lines on both sides. These are not fault labels."""
    marks = [[], []]
    same(sorted(before), sorted(after))
    for tag in before:
        matcher = SequenceMatcher(
            None, before[tag].splitlines(), after[tag].splitlines(), autojunk=False
        )
        for action, i, j, x, y in matcher.get_opcodes():
            if action != "equal":
                marks[0].extend(f"{tag}:{n + 1}" for n in range(i, j))
                marks[1].extend(f"{tag}:{n + 1}" for n in range(x, y))
    return marks


def back_links(profile, points):
    """Use occurrence indices. Two iterations on a line may read two different assignments.

    These are possible dependencies, not value snapshots. Suppress unavailable
    writes, unentered loop targets and cross-call guesses about frame identity.
    """
    slots = defaultdict(dict)
    aliases = defaultdict(dict)
    reached = {}
    result = []
    for i, (site, error) in enumerate(points):
        tag = site.split(":")[0]
        point = profile.flow.points[site]
        if i and profile.flow.entry[tag] == site:
            # On a loop back edge we stay in the same invocation. Without a
            # known edge this may be a new frame with the same line labels.
            prior = points[i - 1][0]
            if not any(to == site for _, to in profile.flow.links[prior]):
                slots[tag].clear()
                aliases[tag].clear()
                reached = {k: v for k, v in reached.items() if not k.startswith(tag + ":")}
        caller = None
        if i and site == profile.flow.entry[tag]:
            prior, raised = points[i - 1]
            if (
                not raised
                and prior.split(":")[0] != tag
                and any(
                    isinstance(node, ast.Call)
                    and isinstance(node.func, (ast.Name, ast.Attribute))
                    and ast.unparse(node.func) in profile.call_names[tag]
                    for node in causal_evidence._parts(profile.flow.nodes[prior])
                )
            ):
                caller = i - 1
        definitions = {}
        for name in point.reads:
            if name in slots[tag]:
                definitions.setdefault(slots[tag][name], []).append(name)
        guards = sorted({reached[at] for at, _ in point.controls if at in reached})
        result.append(
            dict(
                writes=[dict(index=j, names=definitions[j]) for j in sorted(definitions)],
                guards=guards,
                caller=caller,
            )
        )
        reached[site] = i
        if error:
            continue
        if point.kind in ("For", "AsyncFor") and (
            i + 1 >= len(points) or ("body", points[i + 1][0]) not in profile.flow.links[site]
        ):
            continue
        causal_evidence._record_write(profile.flow.nodes[site], point, slots[tag], aliases[tag], i)
    return result


def trace(blocks, observations, ticket, marked, *, allow_empty=False):
    """Use statement positions from each variant, never line numbers from a different version."""
    profile = causal_evidence.Profile(
        blocks, observations, ticket["expected"], ticket["issue"], aliases=ticket.get("aliases")
    )
    result = []
    for i, obs in enumerate(observations):
        points = causal_evidence._path(profile.flow, obs)
        path = profile.paths[i]
        require((allow_empty or path) and path == [at for at, _ in points], "unmapped path")
        focus = next((j for j, at in enumerate(path) if at in marked), len(path) - 1)
        result.append(
            dict(
                result=obs["value"],
                ok=i in profile.stable,
                path=path,
                links=back_links(profile, points),
                focus=focus,
                exception=[e for _, e in points],
                edges=[profile.transitions[i].get(j) for j in range(len(path))],
            )
        )
    facts = {}
    for at in sorted(profile.visits):
        if not profile.visits[at]:
            continue
        point = profile.flow.points[at]
        facts[at] = dict(
            read=list(point.reads),
            write=list(point.writes),
            controls=[k for k, _ in point.controls],
            signals=profile.signals[at],
            sources=sorted(profile.dependencies.get(at, ())),
        )
    require(all(set(r["path"]) <= facts.keys() for r in result), "unbound statement")
    return dict(blocks=blocks, marked=marked, facts=facts, rows=result, passed=len(profile.stable))
