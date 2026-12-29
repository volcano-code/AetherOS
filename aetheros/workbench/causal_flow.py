"""Conservative statement graph for public repair evidence, never an execution engine."""

import ast
from collections import defaultdict
from dataclasses import dataclass, replace

from . import atomic_edit

NESTED = (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)
LOOPS = (ast.For, ast.AsyncFor, ast.While)
TRIES = (ast.Try, ast.TryStar)
MUTATORS = frozenset(
    "append appendleft clear extend insert pop popleft remove update setdefault sort add discard write send".split()
)


def _parts(node):
    """Do not attribute the operations in a nested suite or comprehension to its header."""
    if isinstance(node, NESTED):
        yield from node.decorator_list
        return
    if isinstance(node, ast.Lambda):
        return
    for child in ast.iter_child_nodes(node):
        if isinstance(child, (ast.stmt, ast.ExceptHandler, ast.match_case)):
            continue
        yield child
        if isinstance(child, ast.comprehension):
            continue
        if isinstance(child, (ast.ListComp, ast.SetComp, ast.DictComp, ast.GeneratorExp)):
            expr = child.generators[0].iter
            yield expr
            yield from _parts(expr)
        else:
            yield from _parts(child)


def _root(node):
    while isinstance(node, (ast.Attribute, ast.Subscript)):
        node = node.value
    return node.id if isinstance(node, ast.Name) else None


@dataclass(frozen=True)
class Point:
    kind: str
    reads: tuple[str, ...]
    writes: tuple[str, ...]
    signals: tuple[str, ...]
    controls: tuple[tuple[str, str], ...]


def _point(node, controls):
    reads, writes, flags = set(), set(), set()
    if isinstance(node, NESTED) or isinstance(node, ast.ExceptHandler) and node.name:
        writes.add(node.name)
    if isinstance(node, ast.AugAssign) and isinstance(node.target, ast.Name):
        reads.add(node.target.id)
    if isinstance(node, LOOPS):
        flags.add("loop")
    if isinstance(node, (ast.If, ast.While, ast.match_case, ast.Match)):
        flags.add("branch")
    if isinstance(node, (ast.Return, ast.Raise, ast.Continue, ast.Break)):
        flags.add("exit")
    if isinstance(node, (ast.Assert, ast.Raise, ast.ExceptHandler)):
        flags.add("exception")
    for item in _parts(node):
        if isinstance(item, ast.Name):
            (reads if isinstance(item.ctx, ast.Load) else writes).add(item.id)
        if isinstance(item, (ast.MatchStar, ast.MatchAs)) and item.name:
            writes.add(item.name)
        if isinstance(item, ast.MatchMapping) and item.rest:
            writes.add(item.rest)
        if isinstance(item, ast.Attribute) and isinstance(item.ctx, ast.Load):
            reads.add("." + item.attr)
        if isinstance(item, (ast.Attribute, ast.Subscript)) and isinstance(
            item.ctx, (ast.Store, ast.Del)
        ):
            flags.add("mutation")
            if isinstance(item, ast.Attribute):
                writes.add("." + item.attr)
            if root := _root(item):
                writes.add(root)
        if isinstance(item, ast.Call):
            flags.add("call")
            if isinstance(item.func, ast.Attribute) and item.func.attr in MUTATORS:
                flags.add("mutation")
                if root := _root(item.func):
                    writes.add(root)
            if item.keywords or any(isinstance(a, ast.Starred) for a in item.args):
                flags.add("forwarding")
        if isinstance(item, ast.BoolOp):
            flags.add("short_circuit")
            if isinstance(item.op, ast.Or):
                flags.add("falsey_fallback")
        if isinstance(item, (ast.Yield, ast.YieldFrom)):
            flags.add("yield")
        if isinstance(item, (ast.Subscript, ast.Compare)):
            flags.add("boundary")
        if isinstance(item, ast.IfExp):
            flags.add("branch")
    return Point(
        type(node).__name__,
        tuple(sorted(reads)),
        tuple(sorted(writes)),
        tuple(sorted(flags)),
        controls,
    )


@dataclass(frozen=True)
class _Jumps:
    stop: str = "exit"
    error: str = "exception"
    leave: str = "exit"
    repeat: str = "exit"


def conditional_owners(text):
    """A reached elif can be addressed via its enclosing editable if."""
    roots = atomic_edit.anchors(text)
    lines = text.split("\n")
    result = {}
    for node in ast.walk(atomic_edit.function(text)):
        if not isinstance(node, ast.If) or str(node.lineno) not in roots:
            continue
        branch = node
        while len(branch.orelse) == 1 and isinstance(branch.orelse[0], ast.If):
            branch = branch.orelse[0]
            if not lines[branch.lineno - 1].lstrip().startswith("elif "):
                break
            result[str(branch.lineno)] = (node, branch)
    return result


class Flow:
    """Targets are tag:line. Edges describe possibilities, not proof a path ran.

    Finally joins the possible continuation targets. The observed path, when
    available, disambiguates them. Nested function bodies have separate locals.
    """

    def __init__(self, sources):
        self.points = {}
        self.nodes = {}
        self.links = defaultdict(set)
        self.lines = {}
        self.editable = set()
        self.functions = {}
        self._seen = set()
        self.entry = {}
        self._ambiguous = set()
        offset = 0
        for tag, text in sorted(sources.items()):
            self._tag = tag
            self._offset = offset
            fn = atomic_edit.function(text)
            self.functions[tag] = fn
            self.entry[tag] = self._block(
                fn.body[int(ast.get_docstring(fn) is not None) :], "exit", _Jumps(), ()
            )
            self.editable.update(tag + ":" + key for key in atomic_edit.anchors(text))
            self.editable.update(tag + ":" + key for key in conditional_owners(text))
            offset += text.count("\n") + 1
        self.editable.intersection_update(self.points.keys() - self._ambiguous)

    def site(self, line):
        at = self.lines.get(line)
        return at if at not in self._ambiguous else None

    def _key(self, node):
        return (
            self._tag
            + ":"
            + str((node.pattern if isinstance(node, ast.match_case) else node).lineno)
        )

    def _index(self, node, controls):
        at = self._key(node)
        if at in self._seen:
            self._ambiguous.add(at)
        self._seen.add(at)
        self.points[at] = _point(node, controls)
        self.nodes[at] = node
        first = (node.pattern if isinstance(node, ast.match_case) else node).lineno
        body = getattr(node, "body", None)
        children = body if isinstance(body, list) else []
        if isinstance(node, ast.Match):
            children = [node.cases[0].pattern]
        last = children[0].lineno - 1 if children else node.end_lineno
        for i in range(first, max(first, last) + 1):
            line = self._offset + i
            if line in self.lines:
                self._ambiguous.update((at, self.lines[line]))
            self.lines[line] = at
        return at

    def _block(self, body, after, jumps, controls):
        for stmt in reversed(body):
            after = self._statement(stmt, after, jumps, controls)
        return after

    def _statement(self, node, after, jumps, controls):
        at = self._index(node, controls)
        edges = self.links[at]

        def suite(kind, body, dest=after, scope=jumps):
            return self._block(body, dest, scope, controls + ((at, kind),))

        if jumps.error != "exception" and not isinstance(
            node, (ast.Break, ast.Continue, ast.Raise, ast.Pass)
        ):
            edges.add(("error", jumps.error))
        if isinstance(node, ast.If):
            edges.add(("true", suite("true", node.body)))
            edges.add(("false", suite("false", node.orelse)))
        elif isinstance(node, LOOPS):
            loop = replace(jumps, leave=after, repeat=at)
            edges.add(("body", suite("body", node.body, at, loop)))
            edges.add(("exhausted", suite("exhausted", node.orelse)))
        elif isinstance(node, (ast.With, ast.AsyncWith)):
            edges.add(("enter", suite("enter", node.body)))
        elif isinstance(node, TRIES):
            # Return, break, continue and uncaught errors must visit finally.
            inner = jumps
            end = after
            if node.finalbody:
                begin = self._key(node.finalbody[0])
                end = suite("finally", node.finalbody)
                inner = _Jumps(begin, begin, begin, begin)
                finals = {
                    key for key, point in self.points.items() if (at, "finally") in point.controls
                }
                for key in finals:
                    if any(
                        dest == after
                        and why not in ("error", "break", "return", "raise", "continue")
                        for why, dest in self.links[key]
                    ):
                        self.links[key].update(
                            ("resume", dest)
                            for dest in (jumps.error, jumps.leave, jumps.repeat, jumps.stop)
                        )
            normal = suite("else", node.orelse, end, inner)
            catch = inner.error
            for handler in reversed(node.handlers):
                label = self._index(handler, controls + ((at, "handler"),))
                self.links[label].add(("caught", suite("handler", handler.body, end, inner)))
                if handler.type is not None:
                    self.links[label].add(("miss", catch))
                catch = label
            edges.add(("try", suite("try", node.body, normal, replace(inner, error=catch))))
        elif isinstance(node, ast.Match):
            target = after
            for case in reversed(node.cases):
                label = self._index(case, controls + ((at, "case"),))
                if case.guard or not isinstance(case.pattern, ast.MatchAs) or case.pattern.pattern:
                    self.links[label].add(("miss", target))
                branch = controls + ((at, "case"), (label, "match"))
                self.links[label].add(("match", self._block(case.body, after, jumps, branch)))
                target = label
            edges.add(("case", target))
        elif isinstance(node, ast.Break):
            edges.add(("break", jumps.leave))
        elif isinstance(node, ast.Continue):
            edges.add(("continue", jumps.repeat))
        elif isinstance(node, ast.Raise):
            edges.add(("raise", jumps.error))
        elif isinstance(node, ast.Return):
            edges.add(("return", jumps.stop))
        else:
            edges.add(("next", after))
        return at
