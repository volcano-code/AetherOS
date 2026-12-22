"""Grade one approved, digest-bound historical edit in disposable Git indexes."""

import difflib
from functools import partial
from pathlib import Path
import subprocess

from . import admit_runner, humanize_contract, snapshot
from .admission import SUITES, replay, require
from .admit_catalog import CASES
from .pilot import TASKS
from .pilot_review import check_observations, equivalent
from .repository import Revision
from .snapshot import digest


def _pilot(repo):
    task = TASKS[0]
    with task.checkout(repo) as (root, tree):
        require(tree == task.tree, "wrong pilot tree")
        source = (root / task.target).read_bytes()

    def assess(module):
        native = task.assess(repo, module, "development", False)
        checks = task.assess(repo, module, "independent", False)
        return [dict(native, suite="native", collection_sha256=humanize_contract.COLLECTION),
                checks]

    return (Revision(task.parent, task.tree), task.target, source,
            partial(task.checkout, repo), assess)


def _admitted(key, repo, protocol, admission):
    summary = replay(protocol, admission["protocol_sha256"], admission)
    require(key in summary["single_file"], "requires a single-file admission")
    case = next(c for c in CASES if c.key == key)
    target, = case.edits
    approved = next(s for s in protocol["cases"] if s["case"]["key"] == key)
    spec, variants, support, tests = admit_runner.prepare(case, repo, approved["image"])
    require(admit_runner.fingerprint(spec) == admit_runner.fingerprint(approved),
            "changed judgment inputs")
    group = next(g for g in admission["groups"] if g["id"] == key)
    native = next(r for r in group["runs"] if r["suite"] == "native")
    source = variants["parent"][target]
    profile = case.repository
    blob = case.at(repo, case.parent).blobs[target][0]
    checkout = partial(
        snapshot.sparse, profile.directory(repo), case.parent.commit, case.parent.tree,
        target, blob, (target, profile.license_path), digest(source),
        profile.license_path, profile.license_sha256,
    )

    def assess(module):
        files = case.overlay(variants["parent"], {target: module})
        inputs = (spec, {"candidate": files}, support, tests)
        rows = []
        for suite in SUITES:
            result = admit_runner.exercise(case, inputs, "candidate", suite)
            if suite == "native":
                require(result["collection_sha256"] == native["collection_sha256"]
                        and result["total"] == native["total"], "changed test collection")
            rows.append(dict(result, backend_digest=spec["backend_digest"]))
        return rows

    return case.parent, target, source, checkout, assess


def _apply(checkout, parent, target, source, patch, expected):
    """Accept only the host's canonical diff, even if Git would accept an offset."""
    header = f"--- a/{target}\n+++ b/{target}\n@@ ".encode()
    if (not patch.startswith(header) or len(patch) > 1024 * 1024
            or b"\n--- " in patch or b"\ndiff " in patch):
        return None
    try:
        with checkout(patch) as (root, tree):
            module = (root / target).read_bytes()
    except subprocess.CalledProcessError as exc:
        if exc.cmd[:2] == ["git", "apply"]:
            return None
        raise
    canonical = b"".join(difflib.diff_bytes(
        difflib.unified_diff, source.splitlines(True), module.splitlines(True),
        b"a/" + target.encode(), b"b/" + target.encode(),
    ))
    if (not module or len(module) > 512 * 1024 or tree == parent.tree
            or digest(module) != expected or patch != canonical):
        return None
    return tree, module


def grade(*, key, repo, patch, candidate_sha256, protocol, admission):
    """Caller must first approve the frozen batch and reconstruct each exact diff.

    P0 uses the pilot Git directory. Admitted tasks use the three-repository root.
    Infrastructure and provenance errors propagate instead of counting as test failures.
    """
    repo = Path(repo)
    parent, target, source, checkout, assess = (
        _pilot(repo) if key == "P0" else _admitted(key, repo, protocol, admission)
    )
    receipt = dict(key=key, parent=parent.commit, parent_tree=parent.tree,
                   candidate_tree=None, patch_sha256=digest(patch),
                   candidate_sha256=candidate_sha256, applied=False, after=[], clean=[])
    apply = partial(_apply, checkout, parent, target, source, patch, candidate_sha256)
    first = apply()
    if first is None:
        return dict(receipt, status="invalid")
    tree, module = first
    receipt.update(applied=True, candidate_tree=tree, after=assess(module))
    check_observations([receipt])
    for check in receipt["after"]:
        if check["matched"] != check["total"]:
            return dict(receipt, status=check["suite"] + "_failed")

    fresh = apply()
    if fresh != first:
        return dict(receipt, status="recheck_failed")
    receipt["clean"] = assess(fresh[1])
    check_observations([receipt])
    stable = ([equivalent(r) for r in receipt["after"]]
              == [equivalent(r) for r in receipt["clean"]])
    return dict(receipt, status="passed" if stable else "recheck_failed")
