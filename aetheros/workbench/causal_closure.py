"""Project a returned closure into its own frame, with a lossless edit back to the factory."""

import ast
from dataclasses import dataclass
from textwrap import dedent, indent

from . import atomic_edit, causal_actions, causal_edit, causal_fragments as fragments
from . import reliable_edit, reliable_agent
from .edit_policy import check


@dataclass(frozen=True)
class Closure:
    name: str
    offset: int
    end: int
    calls: list
    sources: dict
    observations: list
    parameters: tuple

    def receipt(self):
        return dict(function=self.name, offset=self.offset, calls=self.calls)

    @staticmethod
    def _prepare(repo, sites, sources, reply):
        edit, repairs = causal_edit.normalize(sources, reply)
        code = atomic_edit._edits(sources, [edit])
        old, new = (atomic_edit.function(doc["A"]) for doc in (sources, code))
        check(reliable_edit._key(old) != reliable_edit._key(new), "policy", "ineffective")
        causal_edit._defaults(old, new)
        return dict(code=code, edits=[edit], repairs=repairs)

    def compile_change(self, repo, sites, sources, profile, at, python):
        check(self.sources == sources, "scope", "stale_site")
        local = fragments.compile_change(
            repo, sites, sources, profile, at, python, render=self._prepare
        )
        before = atomic_edit.sources(repo, sites)["A"]
        factory = atomic_edit.function(before)
        child = next(
            n
            for n in factory.body
            if isinstance(n, ast.FunctionDef) and n.lineno == 1 + self.offset
        )
        lines = before.split("\n")
        margin = " " * child.col_offset
        original = "\n".join(lines[self.offset : self.end])
        check(
            child.end_lineno == self.end
            and child.name == self.name
            and indent(sources["A"], margin) == original,
            "scope",
            "stale_site",
        )
        changed = local["code"]["A"]
        child.body = atomic_edit.function(changed).body
        lines[self.offset : self.end] = [indent(changed, margin)]
        after = "\n".join(lines)
        check(ast.dump(atomic_edit.function(after)) == ast.dump(factory), "scope", "module_drift")
        # The model never supplies the text of the factory or an arbitrary rewrite.
        rewrite = dict(at="A", op="rewrite", new=after)
        code, modules, diff = causal_edit.render(repo, sites, [rewrite])
        edit = local["edits"][0]
        return dict(
            edits=[rewrite],
            inner_edit=edit,
            code=code,
            modules=modules,
            diff=diff,
            repairs=[*local["repairs"], "closure"],
        )

    def catalog(self, repo, sites, profile, ticket):
        # A missing provider result may reach a cache or converter too early.
        if (
            not profile.stable
            or not all(
                None in ticket.inputs[i]
                and ticket.expected[i][0] == "value"
                and _missing(ticket.expected[i][1])
                for i in profile.failed
            )
            or any(None in ticket.inputs[i] for i in profile.stable)
        ):
            return []
        body = profile.flow.functions["A"].body
        for source, dest in zip(body, body[1:]):
            if not (
                isinstance(source, ast.Assign)
                and len(source.targets) == 1
                and isinstance(source.targets[0], ast.Name)
                and isinstance(source.value, ast.Call)
                and isinstance(source.value.func, ast.Name)
                and source.value.func.id in self.parameters
                and not source.value.args
                and not source.value.keywords
            ):
                continue
            at = f"A:{dest.lineno}"
            token = f"if {source.targets[0].id} is None: return None"
            try:
                proposal = self.compile_change(repo, sites, self.sources, profile, at, token)
                return [
                    causal_actions.Action(
                        at,
                        "missing",
                        token,
                        fragments.identity(proposal),
                        reliable_agent._hypothesis(proposal["inner_edit"]),
                        proposal,
                    )
                ]
            except fragments.INVALID:
                continue
        return []


def _missing(value):
    return value is None or (isinstance(value, list) and any(_missing(item) for item in value))


def _select(events, outer, child):
    pivot = next(
        (
            i
            for i, (line, kind, _) in enumerate(events)
            if line == outer.lineno and kind == "return"
        ),
        None,
    )
    if pivot is None:
        return None
    calls = []
    current = []
    for line, kind, value in events[pivot + 1 :]:
        if not child.lineno < line <= child.end_lineno:
            return None
        current.append([line - child.lineno + 1, kind, value])
        if kind == "return":
            calls.append(current)
            current = []
    if not calls or current:
        return None
    i = next((i for i, call in enumerate(calls) if any(t[1] == "exception" for t in call)), 0)
    return i, calls[i]


def focus(sources, observations):
    """One direct return, one undecorated nested function, no free-variable writes."""
    if set(sources) != {"A"}:
        return None
    fn = atomic_edit.function(sources["A"])
    tail = fn.body[-1]
    if not isinstance(tail, ast.Return) or not isinstance(tail.value, ast.Name):
        return None
    found = [n for n in fn.body if isinstance(n, ast.FunctionDef)]
    if len(found) != 1:
        return None
    child = found[0]
    if child.name != tail.value.id or child.decorator_list or child.lineno == child.end_lineno:
        return None
    if any(
        isinstance(
            n,
            (
                ast.Nonlocal,
                ast.Global,
                ast.AsyncFunctionDef,
                ast.Lambda,
                ast.ClassDef,
                ast.Yield,
                ast.YieldFrom,
                ast.ListComp,
                ast.SetComp,
                ast.DictComp,
                ast.GeneratorExp,
            ),
        )
        or (isinstance(n, ast.Name) and n.id == child.name)
        or (isinstance(n, ast.FunctionDef) and n is not child)
        for n in ast.walk(child)
    ):
        return None
    if any(
        isinstance(n, ast.Name) and n.id == child.name and n is not tail.value for n in ast.walk(fn)
    ):
        return None
    text = "\n".join(sources["A"].split("\n")[child.lineno - 1 : child.end_lineno])
    if indent(dedent(text), " " * child.col_offset) != text:
        return None
    local = dedent(text)
    try:
        if ast.dump(atomic_edit.function(local)) != ast.dump(child):
            return None
    except fragments.INVALID:
        return None
    calls, examples = [], []
    for obs in observations:
        selected = _select(obs["events"], tail, child)
        if selected is None:
            return None
        index, events = selected
        calls.append(index)
        examples.append(dict(value=obs["value"], events=events))
    params = tuple(a.arg for a in (*fn.args.posonlyargs, *fn.args.args, *fn.args.kwonlyargs))
    return Closure(
        child.name, child.lineno - 1, child.end_lineno, calls, {"A": local}, examples, params
    )
