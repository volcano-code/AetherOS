"""Extra upstream checks of submitted files after both populations have been sealed."""

from dataclasses import replace

from aetheros.workbench.local_repository import Repository
from aetheros.workbench import native_snapshot
from . import causal_study as study, reliable_native as native
from .admission import require
from .fourteen_score import same


def suites(root, task, patches):
    specs = [str(root) + "::" + task[k] for k in ("parent", "fixed")]
    parent, ref = map(Repository.open, specs)
    registry = native_snapshot.Registry({parent.key: specs[0], ref.key: specs[1]}, [parent, ref])
    try:
        plans = {}
        for target in native.changed(parent.files, ref.files):
            plan = registry.compare(parent.key, ref.key, target.partition("::")[0])
            plans[target] = replace(plan, description=dict(plan.description, suite=target))
    except (SyntaxError, ValueError, RecursionError):
        return dict(problem="unsupported_snapshot", groups={})
    groups = {}
    for target, plan in plans.items():
        require(
            all(m and m.keys() <= plan.parent.keys() for m in patches.values()), "non-source change"
        )
        sources = dict(parent=plan.parent, reference=plan.reference)
        sources.update({name: plan.parent | m for name, m in patches.items()})
        groups[target] = {name: native._probe(plan, files) for name, files in sources.items()}
    return dict(problem=None, groups=groups)


def run(roots, answer, batch, modules):
    results = {}
    for k, entry in batch["records"].items():
        names = [name for name, arm in entry["arms"].items() if arm["program"]]
        if not names:
            continue
        task = answer["tasks"][k]
        patches = {name: modules[k, name] for name in names}
        for name, files in patches.items():
            same(
                {path: study.digest(data) for path, data in files.items()},
                entry["arms"][name]["modules"],
            )
        results[k] = suites(roots[task["repo"].split("/")[1]], task, patches)
        print(k, "upstream", len(results[k]["groups"]), flush=True)
    return results


def recount(batch, results):
    return native.recount(batch, results, arms=study.ARMS)
