"""Diagnostic replay of disclosed failures only. Never pass historical proposals to generation."""

import ast
from copy import deepcopy
from aetheros.integrations.hermes.workspace_client import parse_protocol_json
from aetheros.workbench import coedit, expression_edit, statement_edit

from . import eighteen, seventeen
from .admission import require
from .admit_runner import fingerprint


def project(repo, sites, candidate):
    """Recover changed dictionary values only if the entire historical AST is reproduced."""
    original = coedit.source(repo, sites["A"])
    require(len(ast.parse(candidate).body) == 1, "changed module")
    before = ast.parse(original).body[0]
    after = ast.parse(candidate).body[0]
    mappings = []
    for fn in (before, after):
        require(
            isinstance(fn, ast.FunctionDef)
            and isinstance(fn.body[-1], ast.Return)
            and isinstance(fn.body[-1].value, ast.Dict),
            "not a literal return mapping",
        )
        mapping = fn.body[-1].value
        require(
            all(isinstance(k, ast.Constant) and type(k.value) is str for k in mapping.keys),
            "non-literal key",
        )
        values = {k.value: v for k, v in zip(mapping.keys, mapping.values, strict=True)}
        require(len(values) == len(mapping.keys), "duplicate key")
        mappings.append(values)
    old, new = mappings
    require(list(old) == list(new), "changed keys")
    normalized = deepcopy(after)
    normalized.body[-1].value = before.body[-1].value
    require(ast.dump(normalized) == ast.dump(before), "changed surrounding code")
    table = expression_edit.catalog(repo, sites)
    edits = []
    for field, value in old.items():
        if ast.dump(value) == ast.dump(new[field]):
            continue
        keys = [
            k
            for k, s in table.items()
            if k.startswith("A")
            and s.role == "dict_value"
            and s.note == field
            and s.line == value.lineno
            and ast.dump(s.node) == ast.dump(value)
        ]
        require(len(keys) == 1, "ambiguous value")
        edits.append(dict(at=keys[0], new=ast.unparse(new[field])))
    bound = expression_edit.bind(table, edits)
    changes, modules, diff = expression_edit.apply(repo, sites, bound)
    require(
        ast.dump(ast.parse(changes["A"])) == ast.dump(ast.parse(candidate)),
        "changed surrounding code",
    )
    return bound, changes, modules, diff


def mapping_case(repo, sites, ticket, task, ctrl, arm, round_no, cohort, execute):
    receipt = arm["turns"][round_no]
    edits = parse_protocol_json(receipt["response"].encode())["edits"]
    previous = arm["rejected"][round_no - 1]["error"]
    result = dict(task=task["id"], round=round_no, receipt=receipt["sha256"], previous=previous)
    try:
        proposal = statement_edit.apply(repo, sites, edits)
        require(list(proposal) == ["A"], "other edits")
        bound, changes, _, diff = project(repo, sites, proposal["A"])
    except (ValueError, SyntaxError) as error:
        result.update(projection="rejected", reason=str(error)[:80])
        return result
    result.update(
        projection="same_ast", roles=[e["proof"]["role"] for e in bound], diff=fingerprint(diff)
    )
    if execute:
        rows = cohort.CASES[task["id"]].rows
        obs = cohort.observe(changes["A"], ticket.driver(sites["A"]), rows)
        require(len(obs) == len(rows), "partial diagnostic")
        for part in ("public", "hidden"):
            matches = [fingerprint(obs[i]) == fingerprint(ctrl["after"][i]) for i in ctrl[part]]
            result[part] = dict(matched=sum(matches), total=len(matches))
    return result


def check(roots, old, historical, *, execute=False):
    """Independent of the paired batch. Include both safe admissions and refusals."""
    extra_plan, extra_frozen, _ = historical
    mapping = []
    guards = {}
    for name, num in (("D02", 0), ("D06", 1), ("E03", 3), ("E10", 0), ("E12", 0)):
        if name.startswith("D"):
            cohort, plan, frozen = seventeen, extra_plan, extra_frozen
        else:
            cohort, plan, frozen = eighteen, old.plan, old.frozen
        (task,) = [t for t in cohort.tasks() if t["id"] == name]
        arm = frozen["records"][name]["audit"]["arms"]["agent"]
        repo, ticket = cohort.public(task, roots, plan)
        sites = arm["sites"]
        table = expression_edit.catalog(repo, sites)
        for i in range(1, num + 1):
            mapping.append(
                mapping_case(
                    repo, sites, ticket, task, plan["controls"][name], arm, i, cohort, execute
                )
            )
        if name == "D02":
            initial = arm["turns"][1]
            proposal = statement_edit.apply(
                repo, sites, parse_protocol_json(initial["response"].encode())["edits"]
            )
            try:
                statement_edit.render(repo, sites, proposal)
            except ValueError as exc:
                require(str(exc) == "protected_effect", "wrong context manager diagnosis")
            else:
                raise ValueError("unprotected read")
            require(
                not any(s.line in (2, 3) for k, s in table.items() if k.startswith("A")),
                "read became editable",
            )
            guards[name] = dict(
                receipt=initial["sha256"],
                previous=arm["rejected"][0]["error"],
                current="protected_effect",
                read_editable=False,
            )
        if name == "E10":
            (key,) = [
                k
                for k, s in table.items()
                if k.startswith("A") and s.role == "keywords" and s.note.startswith("cfg_function(")
            ]
            site = table[key]
            require(
                {"cond", "uncond_"} <= site.available
                and not {"cond", "uncond"} & site.sig.parameters.keys(),
                "parent signature drift",
            )
            bound = expression_edit.bind(table, [dict(at=key, new="cond=cond, uncond=uncond_")])
            try:
                expression_edit.apply(repo, sites, bound)
            except ValueError as exc:
                require(str(exc) == "signature_mismatch", "wrong rejection")
            else:
                raise ValueError("unverified forwarding")
            guards[name] = dict(
                parameters=list(site.sig.parameters),
                visible=["cond", "uncond_"],
                site=key,
                current="signature_mismatch",
                executed=False,
            )
        if name == "E12":
            (key,) = [k for k, s in table.items() if s.ctx.nested and s.role == "condition"]
            site = table[key]
            original = coedit.source(repo, sites["A"])
            require(
                str(site.line) not in statement_edit.ranges(original)
                and "dtype_t5" in site.available,
                "unverified closure",
            )
            guards[name] = dict(
                scope=site.ctx.name,
                site=key,
                line=site.line,
                old_exposed=False,
                current="condition",
                executed=False,
            )
    return dict(
        scope="historical_diagnostic_only",
        model_calls=0,
        paired_credit=0,
        mapping=mapping,
        guards=guards,
    )
