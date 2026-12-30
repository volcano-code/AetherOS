"""Supplemental only. Recheck two blocked upstream suites without modifying submissions."""

import argparse
import asyncio
from dataclasses import replace
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from scripts import aetheros_response_score as score, aetheros_response_recovery as recovery
from scripts.aetheros_response_study import (
    EV,
    read,
    write,
    same,
    require,
    fingerprint,
    MODEL,
    long_agent,
)
from aetheros.history.admit_runner import hashes


def hook(body):
    old = b"pytest_ignore_collect(path, config)"
    attr = b"filename = path.basename"
    same(body.count(old), 1)
    same(body.count(attr), 1)
    return body.replace(old, b"pytest_ignore_collect(collection_path, config)").replace(
        attr, b"filename = collection_path.name"
    )


def verify(data):
    statuses = {}
    for key, name in (("T06", "checks"), ("T15", "recovery-checks")):
        original = read(EV / (name + ".json"))[key]["native"]["groups"]
        new = data[key]["groups"]
        same(sorted(new), sorted(original))
        require(new, "empty upstream replay")
        for selector, group in original.items():
            same(sorted(group), sorted(new[selector]))
            for side, row in group.items():
                same(row["status"], "runner_failed")
                for attr in ("source", "image", "backend"):
                    same(row[attr], new[selector][side][attr])
        statuses[key] = {
            arm: score.native.verdict(new, arm)
            for arm in sorted(group.keys() - {"parent", "reference"})
        }
    return statuses


async def run(roots, coverage, freezegun, deps_root):
    tickets, answers, plan, batch = [
        read(EV / (k + ".json")) for k in ("tickets", "answers", "plan", "batch")
    ]
    originals = await score.reconstruct(roots, {"T06": tickets["T06"]}, plan, batch, False)
    aux = read(EV / "recovery.json")
    same(aux["binding"], recovery.binding(batch))
    _, programs = await recovery.run(
        roots,
        tickets,
        dict(cases={"T15": batch["cases"]["T15"]}),
        long_agent.transport(MODEL),
        archive=aux,
    )
    deps = {
        "coverage/" + p.name: p.read_bytes()
        for p in coverage.glob("*.py")
        if p.is_file() and not p.is_symlink()
    }
    for name, folder in (("freezegun", freezegun), ("dateutil", deps_root / "dateutil")):
        deps.update(
            {
                name + "/" + p.relative_to(folder).as_posix(): p.read_bytes()
                for p in folder.rglob("*.py")
                if p.is_file() and not p.is_symlink()
            }
        )
    deps["six.py"] = (deps_root / "six.py").read_bytes()
    require(
        {"freezegun/api.py", "dateutil/__init__.py"} <= deps.keys(), "missing frozen time libraries"
    )
    require(
        "coverage/exceptions.py" in deps and sum(map(len, deps.values())) < 4000000,
        "expected local coverage sources",
    )

    # Compile the actual upstream translation used by the locale test. Neither tree gets a custom message.
    from io import BytesIO
    from babel.messages.pofile import read_po
    from babel.messages.mofile import write_mo

    po = "src/humanize/locale/fr_FR/LC_MESSAGES/humanize.po"
    root = roots / "humanize.git"
    source = score.core.git(root, "show", tickets["T15"]["parent"] + ":" + po)
    require(
        source == score.core.git(root, "show", answers["T15"]["fixed"] + ":" + po),
        "changed translations",
    )
    output = BytesIO()
    write_mo(output, read_po(BytesIO(source), locale="fr_FR"))
    mo = output.getvalue()

    def adapt(plan, name):
        if name == "boltons":
            path = "tests/conftest.py"
            common = plan.common | {path: hook(plan.common[path])}
            return replace(
                plan,
                common=common,
                description=dict(plan.description, tests=fingerprint(hashes(common))),
            )
        same(name, "humanize")
        require(not deps.keys() & plan.deps.keys(), "overlapping dependencies")
        common = plan.common | {po[:-2] + "mo": mo}
        plan = replace(
            plan,
            common=common,
            description=dict(plan.description, tests=fingerprint(hashes(common)), catalogs=1),
        )
        combined = plan.deps | deps
        return replace(
            plan,
            deps=combined,
            description=dict(plan.description, dependency_digest=fingerprint(hashes(combined))),
        )

    result = dict(
        po=fingerprint(hashes({po: source})),
        mo=fingerprint(hashes({po[:-2] + "mo": mo})),
        dependencies=fingerprint(hashes(deps)),
    )
    for key, active in (originals | programs).items():
        item = tickets[key]
        result[key] = score.core.upstream(
            roots / (item["repo"] + ".git"), item, answers[key], active, augment=adapt
        )
    return result


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--roots", type=Path)
    parser.add_argument("--coverage", type=Path)
    parser.add_argument("--freezegun", type=Path)
    parser.add_argument("--deps", type=Path)
    args = parser.parse_args()
    path = EV / "compat.json"
    if args.roots:
        data = asyncio.run(run(args.roots, args.coverage, args.freezegun, args.deps))
        print(verify(data))
        if path.exists():
            same(read(path), data)
        else:
            write(path, data)
    else:
        print(verify(read(path)))
