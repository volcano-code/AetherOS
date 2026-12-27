"""Audit a recorded delivery without importing the subject, calling a model or running tests.

Only rehearsal on the actual Git objects checks the contextual patch and source bytes.
This independent audit checks previously recorded identities, outcomes, partition and rollback.
"""

from types import SimpleNamespace

from aetheros.history.admission import require
from aetheros.history.admit_runner import fingerprint
from . import acceptance, delivery_bundle as bundle, native_partition as native
from .local_repository import SAFE


def _partition(record, run):
    desc = record["plan"]
    base = record["parent"]
    require(record["version"] == acceptance.VERSION, "unknown contract")
    run(base, None, desc["original"])
    ref = record["reference"]
    if desc["revision"] != desc["parent_revision"]:
        run(ref, None, desc["comparison"])
        require(
            native.tests.verdict(base, ref) == "reproduced"
            and base["collection"] == ref["collection"],
            "invalid reference",
        )
    else:
        require(ref is None, "unexpected reference")
    public = native.indices(record["public"], base["total"])
    keep = set(public)
    require(
        len(public) < base["total"] and keep.intersection(base["failed_indices"]),
        "invalid partition",
    )
    return dict(public=public, independent=[i for i in base["selected"] if i not in keep])


def check_stages(record, job, changed, after, replay=None):
    desc = record["plan"]
    binding = fingerprint(record)
    plan = SimpleNamespace(description=desc, binding=fingerprint(desc))
    seen = set()

    def run(row, keep, source):
        native.verify_receipt(plan, source, keep, row)
        require(row["run"] not in seen, "repeated run")
        seen.add(row["run"])

    bins = _partition(record, run)
    before = desc["original"]
    require(
        before != after
        and job["revision"] == desc["parent_revision"]
        and job["repo"] == desc["repo"]
        and job["contract"] == binding
        and native.SHA.fullmatch(job["binding"])
        and all(SAFE.fullmatch(k) and native.SHA.fullmatch(v) for k, v in changed.items())
        and 1 <= len(changed) <= 2,
        "wrong approval target",
    )
    base = record["parent"]
    phases = ("public",) if job["status"] == "failed" else acceptance.PHASES
    require(set(job["checks"]) == set(phases), "missing or unexpected stage")
    previous = None
    for stage in phases:
        entry = job["checks"][stage]
        keep = bins[stage]
        scope = acceptance.scope_digest(job, binding, changed, stage, keep, previous)
        require(entry["approval"] == fingerprint([scope, entry["at"]]), "unbound approval")
        for name, source in (("before", before), ("after", after)):
            row = entry[name]
            run(row, keep, source)
            require(
                row["pytest"] == base["pytest"]
                and row["collection"] == base["collection"]
                and row["collected"] == base["collected"]
                and row["nodes"] == [base["nodes"][i] for i in keep],
                "inventory mismatch",
            )
            if replay is not None:
                fresh = replay[stage][name]
                run(fresh, keep, source)
                require(
                    all(
                        fresh[k] == row[k]
                        for k in (
                            "failed_indices",
                            "nodes",
                            "outcomes",
                            "pytest",
                            "collection",
                            "collected",
                        )
                    ),
                    "different replay",
                )
        require(
            set(entry["before"]["failed_indices"])
            == set(keep).intersection(base["failed_indices"]),
            "cannot reproduce",
        )
        failed = entry["after"]["failed"]
        if stage == "public":
            verdict = "failed" if failed else "passed"
            require(verdict == "passed" or len(phases) == 1, "public failed")
        else:
            verdict = "independent_failed" if failed else "verified"
        previous = acceptance._seal(entry, verdict)
        require(entry["seal"] == previous and entry["verdict"] == verdict, "stage mismatch")
    require(job["status"] == verdict, "invalid result")
    return previous, bins


def audit(doc, replay, expected):
    package = bundle.check_digest(doc, expected)
    job = package["job"]
    record = package["contract"]
    files = package["files"]
    proposal = package["proposal"]
    require(
        replay["version"] == bundle.VERSION
        and replay["digest"] == expected
        and job["status"] == replay["status"] == "verified"
        and replay["revision"] == job["revision"]
        and replay["changed"] == sorted(files)
        and replay["original"] == replay["restored"] == record["plan"]["original"]
        and set(replay["runs"]) == set(acceptance.PHASES)
        and proposal["origin"] in ("model", "operator", "grammar")
        and native.SHA.fullmatch(proposal["receipt"]),
        "inconsistent rehearsal",
    )
    seal, bins = check_stages(
        record, job, {k: v["after"] for k, v in files.items()}, replay["applied"], replay["runs"]
    )
    require(seal == package["acceptance"], "acceptance seal mismatch")
    return dict(
        origin=proposal["origin"],
        public=len(bins["public"]),
        independent=len(bins["independent"]),
        revision=job["revision"],
        changed=sorted(files),
        digest=expected,
        rehearsed=True,
    )
