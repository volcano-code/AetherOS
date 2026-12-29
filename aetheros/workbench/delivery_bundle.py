"""Portable native approval receipts and reversible application on a fresh Python snapshot."""

from dataclasses import replace
from difflib import unified_diff
from pathlib import Path
from subprocess import SubprocessError
from tempfile import TemporaryDirectory

from aetheros.history.admission import require
from aetheros.history.admit_runner import fingerprint, hashes
from aetheros.history.snapshot import digest
from aetheros.integrations.hermes.workspace_client import parse_protocol_json
from . import acceptance, native_partition as native
from .local_repository import SAFE, git

VERSION = "r4-23.delivery.v1"
RECEIPT_FIELDS = ("id", "repo", "revision", "status", "binding", "contract", "checks")
LIMIT = 16 * 1024 * 1024


def _diff(parent, modules):
    lines = []
    for name in sorted(modules):
        require(
            SAFE.fullmatch(name) and name in parent and parent[name] != modules[name],
            "invalid module",
        )
        lines.extend(
            unified_diff(
                parent[name].decode().splitlines(True),
                modules[name].decode().splitlines(True),
                "a/" + name,
                "b/" + name,
            )
        )
    return "".join(lines)


def _files(parent, modules):
    return {p: dict(before=digest(parent[p]), after=digest(v)) for p, v in sorted(modules.items())}


def export(contract, job, modules):
    """Called only after the server has re-rendered this exact proposal from its ledger."""
    seal = acceptance.verified(contract, job, modules)
    last = job["attempts"][-1]
    patch = _diff(contract.plan.parent, modules)
    require(patch and patch == last["diff"], "rendered patch differs")
    decision = last["summary"]["decision"]
    origin = decision["origin"]
    control = job.get("native_feedback", {})
    proposal = dict(
        policy=decision.get("request_planner", decision["policy"]),
        origin=origin,
        round=job["round"],
        parent=job.get("parent"),
        prior_failure=control.get("receipt"),
        model=job["model"] if origin == "model" else None,
        receipt=last["receipt"],
        tokens=last["tokens"],
        elapsed_ms=last["elapsed_ms"],
    )
    if decision.get("method") == "selected" and origin == "grammar":
        proposal["selected_by"] = job["model"]
    item = dict(
        version=VERSION,
        contract=contract.record,
        patch=patch,
        acceptance=seal,
        files=_files(contract.plan.parent, modules),
        proposal=proposal,
        job={k: job[k] for k in RECEIPT_FIELDS},
    )
    return dict(package=item, digest=fingerprint(item))


def load(path):
    path = Path(path)
    require(
        not path.is_symlink() and path.is_file() and 1 <= path.stat().st_size <= LIMIT,
        "invalid bundle",
    )
    return parse_protocol_json(path.read_bytes())


def check_digest(doc, expected):
    require(
        type(expected) is str
        and native.SHA.fullmatch(expected)
        and set(doc) == {"package", "digest"}
        and expected == doc["digest"] == fingerprint(doc["package"]),
        "bundle digest mismatch",
    )
    item = doc["package"]
    require(
        set(item) == {"version", "contract", "proposal", "files", "patch", "job", "acceptance"}
        and item["version"] == VERSION
        and set(item["job"]) == set(RECEIPT_FIELDS),
        "wrong package",
    )
    return item


def _identify(spec, dependencies, doc, expected):
    item = check_digest(doc, expected)
    description = item["contract"]["plan"]
    require(
        "::" in spec and spec.rpartition("::")[2] == description["parent_revision"],
        "pin the exact parent",
    )
    plan = native.plan_for(spec, description["revision"], description["suite"], dependencies)
    # Repository.key also includes the checkout basename. Never use a package's
    # aliases to select a checkout, commit, test or dependency. After reconstructing
    # both snapshots locally, carry only these two display identities across copies.
    aliases = {k: description[k] for k in ("repo", "reference")}
    require(
        all(type(v) is str and native.SHA.fullmatch(v) for v in aliases.values())
        and aliases["repo"] == item["job"]["repo"]
        and description["parent_revision"] == item["job"]["revision"]
        and (aliases["repo"] == aliases["reference"])
        == (description["parent_revision"] == description["revision"]),
        "inconsistent repository identity",
    )
    portable = dict(plan.description, **aliases)
    require(fingerprint(portable) == fingerprint(description), "snapshot differs from approval")
    plan = replace(plan, description=portable)
    contract = acceptance.Contract(plan, item["contract"])
    paths = item["files"]
    require(
        type(paths) is dict
        and 1 <= len(paths) <= 2
        and all(
            SAFE.fullmatch(p)
            and p in plan.parent
            and files["before"] == digest(plan.parent[p])
            and native.SHA.fullmatch(files["after"])
            for p, files in paths.items()
        ),
        "unexpected path or parent",
    )
    patch = item["patch"]
    require(
        type(patch) is str and 0 < len(patch.encode()) <= 16384 and "\x00" not in patch,
        "invalid diff",
    )
    # Allow only the canonical plain diff emitted by the renderer. No mode, rename,
    # binary or filesystem directives. All paths are existing allowlisted modules.
    lines = patch.splitlines()
    headers = [line for line in lines if line.startswith(("--- ", "+++ "))]
    require(
        headers == [prefix + p for p in sorted(paths) for prefix in ("--- a/", "+++ b/")]
        and all(s.startswith((" ", "+", "-", "@@ ")) for s in lines),
        "unexpected patch header",
    )
    return contract, item


def _snapshot(root, inventory):
    files = {}
    for path in root.rglob("*"):
        name = path.relative_to(root)
        if name.parts[0] == ".git":
            continue
        require(not path.is_symlink(), "symlink in rehearsal")
        if path.is_dir():
            continue
        require(name.as_posix() in inventory and path.is_file(), "unexpected output")
        files[name.as_posix()] = path.read_bytes()
    require(files.keys() == inventory.keys(), "incomplete snapshot")
    return files


def _apply(root, patch, reverse=False):
    flags = ["--reverse"] if reverse else []
    try:
        for action in (["--check"], []):
            git(root, "apply", "--whitespace=nowarn", *flags, *action, "-", data=patch.encode())
    except SubprocessError as exc:
        raise ValueError("cannot apply patch") from exc


def _rerun(contract, item, base, changed):
    job = item["job"]
    seen = {
        job["checks"][stage][name]["run"]
        for stage in acceptance.PHASES
        for name in ("before", "after")
    }
    seen.update(
        row["run"] for row in (contract.record["parent"], contract.record["reference"]) if row
    )
    runs = {}
    for stage in acceptance.PHASES:
        runs[stage] = {}
        for name, files in (("before", base), ("after", changed)):
            row = native.run(contract.plan, files, contract.indices(stage))
            acceptance._match(contract, stage, files, row)
            original = job["checks"][stage][name]
            require(
                row["run"] not in seen
                and row["outcomes"] == original["outcomes"]
                and row["failed_indices"] == original["failed_indices"]
                and row["subtests"] == original["subtests"],
                "rehearsal differs from approved results",
            )
            seen.add(row["run"])
            runs[stage][name] = row
    return runs


def rehearse(spec, dependencies, doc, expected):
    """Use only trusted, pinned Git objects and system-configured dependencies.

    A fresh private directory is removed even on interruption. No command runs inside
    the source working tree except the read-only Git object reads in plan_for().
    """
    contract, item = _identify(spec, dependencies, doc, expected)
    parent = contract.plan.parent
    with TemporaryDirectory(prefix="aetheros-rehearse-") as home:
        root = Path(home)
        git(root, "init", "-q", "--template=")
        for name, content in parent.items():
            require(SAFE.fullmatch(name), "invalid source path")
            path = root / name
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(content)
        base = _snapshot(root, parent)
        require(base == parent, "materialization mismatch")
        _apply(root, item["patch"])
        try:
            changed = _snapshot(root, parent)
            modules = {p: v for p, v in changed.items() if v != base[p]}
            require(
                _files(base, modules) == item["files"] and _diff(base, modules) == item["patch"],
                "changed module mismatch",
            )
            require(
                acceptance.verified(contract, item["job"], modules) == item["acceptance"],
                "invalid approval",
            )
            runs = _rerun(contract, item, base, changed)
        finally:
            _apply(root, item["patch"], reverse=True)
            restored = _snapshot(root, parent)
            require(restored == parent, "rollback failed")
        return dict(
            version=VERSION,
            digest=expected,
            status="verified",
            revision=item["job"]["revision"],
            original=fingerprint(hashes(base)),
            applied=fingerprint(hashes(changed)),
            restored=fingerprint(hashes(restored)),
            changed=sorted(modules),
            runs=runs,
        )
