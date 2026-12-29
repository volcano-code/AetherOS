"""Derive bounded, public-only fault evidence. Paths and definitions are approximations."""

import ast
import re
from collections import defaultdict, Counter

from aetheros.history.fourteen_trace import failures

from .causal_flow import Flow, _parts

LENSES = ("branch", "data", "exception", "contract")


def _tokens(text):
    return {t.lower().rstrip("s") for t in re.findall("[A-Za-z]{3,}", text)} - {
        "the",
        "and",
        "with",
        "for",
        "return",
        "from",
        "not",
        "else",
        "none",
        "when",
        "this",
        "should",
        "value",
    }


def _contracts(fn, node, point):
    """Check parameter use and call sites, not the code that produced expected results."""
    args = fn.args
    pos = [a.arg for a in args.posonlyargs + args.args]
    defaults = dict(zip(reversed(pos), reversed(args.defaults)))
    defaults.update(
        {arg.arg: d for arg, d in zip(args.kwonlyargs, args.kw_defaults) if d is not None}
    )
    facts = set(point.signals)
    omitted = set()
    for item in _parts(node):
        if (
            isinstance(item, ast.UnaryOp)
            and isinstance(item.op, ast.Not)
            and isinstance(item.operand, ast.Compare)
        ):
            ops = item.operand.ops
            if len(ops) == 1 and isinstance(ops[0], (ast.Gt, ast.Lt)):
                facts.add("inclusive")
        if isinstance(item, ast.Compare):
            if any(isinstance(op, (ast.Gt, ast.Lt, ast.GtE, ast.LtE)) for op in item.ops):
                facts.add("ordering")
            if any(isinstance(op, (ast.Is, ast.IsNot)) for op in item.ops):
                facts.add("identity")
        if isinstance(item, ast.Call):
            if isinstance(item.func, ast.Name) and item.func.id == fn.name:
                facts.add("recursive")
                if all(kw.arg for kw in item.keywords) and not any(
                    isinstance(a, ast.Starred) for a in item.args
                ):
                    omitted.update(
                        defaults.keys()
                        - set(pos[: len(item.args)])
                        - {kw.arg for kw in item.keywords}
                    )
            if isinstance(item.func, ast.Name) and item.func.id in (
                "len",
                "list",
                "iter",
                "next",
                "range",
                "sorted",
            ):
                facts.add("iterable")
    if any(
        isinstance(defaults.get(name), ast.Constant) and defaults[name].value is None
        for name in point.reads
    ):
        facts.add("default_none")
    return sorted(facts), sorted(omitted)


def _path(flow, obs):
    """A line can span several trace events. Exception markers are not steps."""
    steps = []
    for line, event, kind in obs["events"]:
        at = flow.site(line)
        if not at or event == "return":
            continue
        if not steps or steps[-1][0] != at:
            steps.append([at, None])
        if event == "exception":
            steps[-1][1] = kind
    return steps


def _origin(flow, obs, steps):
    if obs["value"][0] != "error":
        return None
    kind = obs["value"][1]
    if frames := obs.get("frames"):
        site = flow.site(frames[-1][0])
        if site and [site, kind] in steps:
            return site
    # In the absence of a traceback never resolve two different possible origins.
    sites = {at for at, name in steps if name == kind}
    return next(iter(sites)) if len(sites) == 1 else None


def _record_write(node, point, last, aliases, index):
    # Track local names bound to the same object until a rebind. A mutation
    # through one of those names is a potential definition of all the others.
    same = None
    if (
        isinstance(node, ast.Assign)
        and len(node.targets) == 1
        and isinstance(node.targets[0], ast.Name)
        and isinstance(node.value, ast.Name)
    ):
        same = node.value.id
    for name in point.writes:
        if "mutation" in point.signals and name in point.reads:
            for other in aliases.get(name, {name}):
                last[other] = index
        else:
            if name in aliases:
                aliases[name].discard(name)
                aliases.pop(name)
            if same and same != name:
                group = aliases.setdefault(same, {same})
                group.add(name)
                aliases[name] = group
            last[name] = index


class Profile:
    """Combine path-sensitive last writes, control context and failure/pass contrasts.

    Uses no locals or driver. Treat line-only recursion, aliasing, exceptional
    branches and short circuits as *possible* dependencies, not counterfactual proof.
    """

    def __init__(self, sources, observations, expected, issue, *, aliases=None):
        self.flow = Flow(sources)
        self.call_names = {
            tag: {fn.name, (aliases or {}).get(tag)} for tag, fn in self.flow.functions.items()
        }
        self.callees = defaultdict(set)
        self.failed = failures(observations, expected)
        self.stable = [i for i in range(len(expected)) if i not in self.failed]
        self.visits = defaultdict(set)
        self.edges = defaultdict(lambda: defaultdict(set))
        self.dependencies = defaultdict(set)
        self.origins = defaultdict(set)
        self.exceptions = defaultdict(set)
        self.relevant = set()
        self.repeated = set()
        self.paths = []
        self.transitions = []
        self.signals = {}
        self.omitted = {}
        self.divergent = set()
        self.overlap = {}
        self.literals = set()
        separators = set()
        for i in self.failed:
            old, new = observations[i]["value"], expected[i]
            if old[0] == new[0] == "value" and type(old[1]) is type(new[1]) is str:
                first = next(
                    (n for n, (a, b) in enumerate(zip(old[1], new[1])) if a != b),
                    min(len(old[1]), len(new[1])),
                )
                separators.update(
                    c
                    for c in old[1][first : first + 1] or old[1][-1:]
                    if not c.isspace() and not c.isalnum()
                )
        terms = _tokens(issue)
        for at, point in self.flow.points.items():
            tag = at.split(":")[0]
            node = self.flow.nodes[at]
            self.signals[at], self.omitted[at] = _contracts(self.flow.functions[tag], node, point)
            self.overlap[at] = len(terms & _tokens(" ".join(point.reads + point.writes)))
            if any(
                isinstance(n, ast.Constant)
                and type(n.value) is str
                and separators.intersection(n.value)
                for n in _parts(node)
            ):
                self.literals.add(at)
        for i, obs in enumerate(observations):
            self._run(i, obs)
        self.contrast = list(self._contrasts())[:4]
        for at, kinds in self.edges.items():
            if self.visits[at].intersection(self.stable) and any(
                rows.intersection(self.failed) and not rows.intersection(self.stable)
                for rows in kinds.values()
            ):
                self.divergent.add(at)
        # An empty item is still one item. Flag observed yields on paths
        # requiring an empty sequence, without assuming how the driver consumes it.
        self.surplus = {
            at
            for i in self.failed
            if expected[i] == ["value", []]
            and observations[i]["value"][0] == "value"
            and type(observations[i]["value"][1]) is list
            and observations[i]["value"][1]
            for at in self.paths[i]
            if "yield" in self.signals[at]
        }
        candidates = [at for at in self.flow.editable if self.visits[at].intersection(self.failed)]
        self.ranked = sorted(
            candidates, key=lambda at: (-self._weight(at), at[0], int(at.split(":")[1]))
        )[:18]

    def focus(self):
        """Prefer a gate over an explicit raise and producers over incidental consumers."""
        if self.origins:
            keys = set()
            for at in self.origins:
                point = self.flow.points[at]
                if point.kind == "Raise":
                    controls = [
                        k
                        for k, _ in point.controls
                        if k in self.ranked and "branch" in self.signals[k]
                    ]
                    if controls:
                        keys.add(controls[-1])
                        continue
                keys.add(at)
            return [k for k in self.ranked if k in keys]
        focused = [
            at
            for at in self.ranked
            if self.omitted[at]
            or at in self.literals
            or ("default_none" in self.signals[at] and "falsey_fallback" in self.signals[at])
            or ("inclusive" in self.signals[at] and "loop" in self.signals[at])
        ]
        return focused or [a for a in self.ranked if a in self.surplus]

    def _contrasts(self):
        for bad in self.failed:
            for good in self.stable:
                for j, (a, b) in enumerate(zip(self.paths[bad], self.paths[good])):
                    if a == b:
                        continue
                    # At most one comparison per pair. Never compare edges from
                    # different iterations, branches or invocations after a split.
                    yes = self.transitions[bad].get(j - 1)
                    no = self.transitions[good].get(j - 1)
                    if yes and no and yes != no:
                        yield dict(
                            at=self.paths[bad][j - 1],
                            failed=bad,
                            stable=good,
                            taken=yes,
                            otherwise=no,
                        )
                    break

    def _run(self, i, obs):
        steps = _path(self.flow, obs)
        path = [at for at, _ in steps]
        self.paths.append(path)
        self.transitions.append({})
        bad = i in self.failed
        origin = _origin(self.flow, obs, steps)
        if bad and origin:
            self.origins[origin].add(i)
        if bad:
            self.repeated.update(at for at, n in Counter(path).items() if n > 1)
        last, aliases = defaultdict(dict), defaultdict(dict)
        reached = {}
        needs = defaultdict(set)
        sinks = set()
        for j, (at, exc) in enumerate(steps):
            tag = at.split(":")[0]
            point = self.flow.points[at]
            self.visits[at].add(i)
            if exc:
                self.exceptions[at].add(exc)
            if j + 1 < len(path):
                target = path[j + 1]
                other = target.split(":")[0]
                if (
                    bad
                    and other != tag
                    and self.flow.entry[other] == target
                    and any(
                        isinstance(n, ast.Call)
                        and isinstance(n.func, (ast.Name, ast.Attribute))
                        and ast.unparse(n.func) in self.call_names[other]
                        for n in _parts(self.flow.nodes[at])
                    )
                ):
                    self.callees[at].add(target)
                    needs[j + 1].add(j)
                options = [
                    why
                    for why, dest in self.flow.links[at]
                    if dest == path[j + 1]
                    and (why == "error") == bool(exc and point.kind != "Raise")
                ]
                if len(options) == 1:
                    self.edges[at][options[0]].add(i)
                    self.transitions[i][j] = options[0]
            parents = {last[tag][name] for name in point.reads if name in last[tag]}
            needs[j].update(parents)
            needs[j].update(reached[key] for key, _ in point.controls if key in reached)
            if bad:
                self.dependencies[at].update(path[k] for k in parents if path[k] != at)
            if (
                at == origin
                or point.kind in ("Return", "Break", "Continue")
                or "yield" in point.signals
                or "branch" in point.signals
                or "mutation" in point.signals
                and point.kind == "Expr"
            ):
                sinks.add(j)
            reached[at] = j
            if not exc and not (
                point.kind in ("For", "AsyncFor")
                and (j + 1 == len(path) or ("body", path[j + 1]) not in self.flow.links[at])
            ):
                _record_write(self.flow.nodes[at], point, last[tag], aliases[tag], j)
        if bad and path:
            sinks.add(len(path) - 1)
            seen = set()
            while sinks:
                j = sinks.pop()
                if j not in seen:
                    seen.add(j)
                    self.relevant.add(path[j])
                    sinks.update(needs[j] - seen)

    def _weight(self, at):
        flags = self.signals[at]
        score = (
            100 * bool(self.origins.get(at))
            + 8 * (at in self.relevant)
            + 6 * (at in self.divergent)
        )
        score += min(3, self.overlap[at]) * 3 + 5 * (not self.visits[at].intersection(self.stable))
        score += 6 * (len(self.visits[at].intersection(self.failed)) == len(self.failed))
        score += (
            9 * (at in self.literals)
            + 8 * bool(self.omitted[at])
            + 6 * ("falsey_fallback" in flags and "default_none" in flags)
        )
        score += 3 * ("ordering" in flags) + 2 * ("branch" in flags) + ("mutation" in flags)
        if self.flow.points[at].kind in ("Try", "TryStar", "Pass"):
            score -= 12
        return score

    def relationship(self, focus, changed):
        """Classify the observed edit relative to the hypothesis, without claiming proof."""
        if changed == focus:
            return "same"
        if any(k[0] == changed[0] for k in self.callees[focus]):
            return "callee"
        if any(k[0] == focus[0] for k in self.callees[changed]):
            return "caller"
        if changed in self.dependencies[focus]:
            return "definition"
        if focus in self.dependencies[changed]:
            return "consumer"
        if any(at == changed for at, _ in self.flow.points[focus].controls):
            return "control"
        if any(at == focus for at, _ in self.flow.points[changed].controls):
            return "body"
        return "elsewhere"

    def inspect(self, at, lens):
        if at not in self.ranked or lens not in LENSES:
            raise ValueError("unobserved site or unknown lens")
        point = self.flow.points[at]
        info = dict(
            at=at,
            kind=point.kind,
            failed=sorted(self.visits[at].intersection(self.failed)),
            stable=sorted(self.visits[at].intersection(self.stable)),
        )
        if lens == "branch":
            possible = {
                k for k, _ in self.flow.links[at] if k in ("true", "false", "body", "exhausted")
            }
            info.update(
                edges={k: sorted(v) for k, v in sorted(self.edges[at].items())},
                unseen=sorted(possible - self.edges[at].keys()),
                controls=[list(c) for c in point.controls[-4:]],
                repeated=at in self.repeated,
            )
        elif lens == "data":
            if self.callees[at]:
                info.update(calls=sorted(self.callees[at]))
            info.update(
                reads=list(point.reads[:12]),
                writes=list(point.writes[:12]),
                definitions=sorted(self.dependencies[at])[:8],
                uses=sorted(key for key, v in self.dependencies.items() if at in v)[:8],
            )
        elif lens == "exception":
            info.update(
                controls=[list(c) for c in point.controls[-4:]],
                exception=sorted(self.exceptions[at]),
                origin=sorted(self.origins.get(at, ())),
                handlers=sorted(
                    key for why, key in self.flow.links[at] if why in ("error", "raise")
                ),
            )
        else:
            info.update(signals=self.signals[at], recursive_defaults=self.omitted[at])
        return info
