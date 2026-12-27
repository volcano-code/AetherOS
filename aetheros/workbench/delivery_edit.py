"""Single-function proposals for a pinned native suite. Line labels are relative to the function."""

import ast
from difflib import unified_diff


from aetheros.history.admission import require
from . import statement_edit as statements
from .coedit import source


def _narrow(repo, site, text, change, edit):
    """An unchanged with-block can confuse the definite-assignment check.

    Recognize only a single, exact rewrite of a preexisting bare name test.
    Reconstruct every byte from the parent so even a second, unreachable edit fails.
    """
    at = int(edit["at"])
    fn = ast.parse(text).body[0]
    targets = [
        node
        for node in ast.walk(fn)
        if isinstance(node, ast.If) and node.lineno == at and isinstance(node.test, ast.Name)
    ]
    require(len(targets) == 1 and edit["op"] == "replace", "unbound_local")
    name = targets[0].test.id
    lines = text.split("\n")
    old = lines[at - 1]
    new = f"if {name} is not None:"
    require(old.lstrip() == f"if {name}:" and edit["new"].strip() == new, "unbound_local")
    lines[at - 1] = old[: len(old) - len(old.lstrip())] + new
    require(change == "\n".join(lines), "unbound_local")
    path = site["path"]
    module = repo.files[path].decode()
    lines = module.split("\n")
    idx = site["start"] + at - 2
    old = lines[idx]
    require(old.lstrip() == f"if {name}:", "unbound_local")
    lines[idx] = old[: len(old) - len(old.lstrip())] + new
    updated = "\n".join(lines)
    compile(updated, "<proposal>", "exec", dont_inherit=True)
    diff = "".join(
        unified_diff(module.splitlines(True), updated.splitlines(True), "a/" + path, "b/" + path)
    )
    require(0 < len(diff.encode()) <= 16384, "diff limit")
    return {path: updated.encode()}, diff


def _prepare(text, edits):
    require(type(edits) is list and 1 <= len(edits) <= 4, "change_count")
    spans = statements.ranges(text)
    used = set()
    result = []
    for e in edits:
        require(
            type(e) is dict
            and set(e) == {"at", "op", "new"}
            and all(type(v) is str for v in e.values()),
            "invalid_edit",
        )
        at, new = e["at"], e["new"]
        require(
            e["op"] in ("replace", "before") and at in spans and at not in used, "invalid_anchor"
        )
        require(
            0 < len(new.encode()) <= 1536 and not any(c in new for c in "\x00\t\r"), "invalid_code"
        )
        used.add(at)
        if e["op"] == "before":
            # A guard is an insertion. Preserve the entire original statement and its suites.
            guard = ast.parse(new.strip()).body
            require(
                len(guard) == 1
                and isinstance(guard[0], ast.If)
                and not guard[0].orelse
                and len(guard[0].body) == 1
                and isinstance(guard[0].body[0], ast.Return),
                "expected_guard",
            )
            a, b = spans[at]
            lines = text.split("\n")[a - 1 : b]
            margin = lines[0][: len(lines[0]) - len(lines[0].lstrip())]
            require(all(not line or line.startswith(margin) for line in lines), "guard_indent")
            new = new.strip() + "\n" + "\n".join(line[len(margin) :] for line in lines)
        result.append(dict(at="A:" + at, new=new))
    return result


def render(repo, site, edits):
    require(any(site == c for c, *_ in repo.index), "stale citation")
    text = source(repo, site)
    sites = {"A": site}
    code = statements.apply(repo, sites, _prepare(text, edits))
    try:
        modules, diff = statements.render(repo, sites, code)
    except ValueError as exc:
        if str(exc) != "unbound_local" or len(edits) != 1:
            raise
        modules, diff = _narrow(repo, site, text, code["A"], edits[0])
    return code, modules, diff
