"""Development only. Reject a repeatedly ineffective field, then try one structural alternative.

Uses only the already sealed public model trajectories. No model or upstream patch
is consulted by the selector. Never included in the paired trial or its scores.
"""
import ast
import json
from textwrap import dedent

from . import eleven_revisit as dev
from .admission import require
from .admit_runner import fingerprint
from .snapshot import digest

study = dev.study
s = dev.s
BATCH = "3dce6d18167986a4481d4ff755123e6f7800ffc623be6586a97535f8ab77fa30"
DEVELOPMENT = "1996b209cad5f2096aca0cacb326bde35ae7bcebc543e0a2922c2996cce8cc03"


def select(previous, prior, other, menu):
    """Abstain unless a unique related field was copied and the failed field was tried twice."""
    if (previous["status"] != "public_failed" or previous["reason"] != "no_effect"
            or len(previous["attempts"]) != 1 or not prior["executed"] or prior["reason"] != "no_effect"):
        return None
    last, = previous["attempts"]
    rejected = last["operation"]["field"]
    if not any(item["field"] == rejected for item in menu):
        return None
    try:
        edits = json.loads(prior["previous"])
        names = {node.attr for edit in edits for node in ast.walk(ast.parse(dedent(edit["new"])))
                 if isinstance(node, ast.Attribute) and isinstance(node.value, ast.Name)
                 and node.value.id == "self" and isinstance(node.ctx, ast.Load)}
    except (ValueError, SyntaxError, KeyError, TypeError):
        return None
    if rejected not in names:
        return None
    tree = ast.parse(dedent(other))
    fields = {n.comparators[0].attr for n in ast.walk(tree)
              if isinstance(n, ast.Compare) and len(n.ops) == 1 and isinstance(n.ops[0], ast.In)
              and isinstance(n.comparators[0], ast.Attribute) and isinstance(n.comparators[0].value, ast.Name)
              and n.comparators[0].value.id == "self"}
    if len(fields) != 1:
        return None
    prefix = next(iter(fields)) + "_"
    candidates = [item for item in menu if item["field"] not in names and item["field"].startswith(prefix)]
    return candidates[0] if len(candidates) == 1 else None


def probe(case, repo, key, parent, module, diff, policy, recorded, execute):
    request = s.agent._probe(key, 1, fingerprint(policy), parent, diff, module)
    require(request["grant"]["status"] == "approved", "unapproved public probe")
    if recorded is None:
        tree, applied = case.apply(repo, diff, digest(module))
        require(module == applied, "different public module")
        event = dict(stage="probe", input_sha256=fingerprint(request), grant=request["grant"],
                     tree=tree, public=case.probe(module))
    else:
        event, = recorded["records"][key]["events"]
    s.agent._verify(request, event, set(), parent)
    study.base._probe(case, repo, request, event, diff, execute)
    return event


async def public(repo, folder=None, recorded=None, execute=False):
    require((folder is None) != (recorded is None), "select one mode")
    files = ["aetheros/history/eleven_recovery.py", "scripts/aetheros_eleven_recovery.py"]
    policy = dict(development_only=True, sources=study.catalog.sources(files), batch=BATCH,
                  previous=DEVELOPMENT, rule="unique related sibling after two ineffective field uses",
                  extra_model_calls=0, extra_public_budget=1)
    if folder is not None:
        folder.mkdir(mode=0o700)
        study.save(folder/"policy.json", policy)
    before = s.pair_protocol.load_checked(study.PUBLIC/"revisit.json", DEVELOPMENT)
    await dev.collect(repo, BATCH, recorded=before, execute=execute)
    frozen = s.pair_protocol.load_checked(study.PUBLIC/"frozen.json", BATCH)
    data = study.approved(repo, frozen["plan_sha256"])
    records, jobs = {}, []
    for original in frozen["rows"]:
        key = dev.identity(original)
        old = before["records"].get(key)
        if old is None or "decision" not in old:
            continue
        case, = [item for item in study.cohort() if item.key == original["case"]]
        controls = data["controls"][case.key]
        parent = controls["public"]["parent"]
        cite = old["citation"]
        task, other, menu, _ = dev.inputs(repo, case, original, parent, cite)
        entry = select(old["decision"], original["decision"]["feedback"], other, menu)
        if entry is None:
            records[key] = dict(skip="no unambiguous alternative")
            continue
        module, diff = dev.render(task, cite, entry)
        event = probe(case, repo, key, parent, module, diff, policy, recorded, execute)
        reason = s.agent.classify(parent, event["public"])
        status = "proposed" if reason == "public_pass" else "public_failed"
        attempt = dict(s.agent._outcome(status, reason, diff, module), origin="operator", operation=entry, probe=1)
        row = dict(case=case.key, arm=old["arm"], events=[event], citation=cite,
                   decision=dict(status=status, reason=reason, attempts=[attempt]))
        records[key] = row
        jobs.append((case, row, diff if status == "proposed" else None, controls["fixed"]))
    result = dict(policy=policy, records=records)
    if recorded is None:
        study.save(folder/"recovery.json", result)
    else:
        require(fingerprint(result) == fingerprint(recorded), "different recovery")
    return jobs
