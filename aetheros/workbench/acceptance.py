"""Pinned, two-stage native acceptance. Approvals are specific to both the job and the stage."""

from datetime import datetime, timezone
from pathlib import Path

from aetheros.history.admission import require
from aetheros.history.admit_runner import fingerprint, hashes
from aetheros.history.snapshot import digest
from aetheros.integrations.hermes.workspace_client import parse_protocol_json
from aetheros.ledger import canonical_json
from . import native_partition as native

VERSION = "r4-23.1"
PHASES = ("public", "independent")


class Contract:
    def __init__(self, plan, record):
        self.plan = plan
        self.record = record
        self.binding = fingerprint(record)
        self.validate()

    def validate(self):
        p = self.plan
        r = self.record
        require(
            self.binding == fingerprint(r)
            and set(r) == {"version", "plan", "parent", "reference", "public"}
            and r["version"] == VERSION
            and r["plan"] == p.description,
            "contract drift",
        )
        base = r["parent"]
        native.verify_run(p, p.parent, None, base)
        ref = r["reference"]
        if p.description["parent_revision"] != p.description["revision"]:
            native.verify_run(p, p.reference, None, ref)
            require(
                native.tests.verdict(base, ref) == "reproduced"
                and base["collection"] == ref["collection"],
                "reference did not repair the pinned suite",
            )
        else:
            require(ref is None, "unexpected reference")
        public = native.indices(r["public"], base["total"])
        require(
            len(public) < base["total"] and set(public).intersection(base["failed_indices"]),
            "need a public reproduction and a distinct independent check",
        )
        require(
            p.description["tests"] == fingerprint(hashes(p.common))
            and p.description["dependency_digest"] == fingerprint(hashes(p.deps))
            and p.entries == p.description["entries"],
            "changed dependencies or suite",
        )

    def indices(self, stage):
        require(stage in PHASES, "unknown acceptance stage")
        keep = self.record["public"]
        if stage == "public":
            return list(keep)
        exclude = set(keep)
        return [i for i in self.record["parent"]["selected"] if i not in exclude]

    def summary(self):
        return dict(
            binding=self.binding,
            suite=self.plan.description["suite"],
            public=len(self.indices("public")),
            independent=len(self.indices("independent")),
            pytest=self.record["parent"]["pytest"],
        )


def calibrate(plan, public):
    parent = native.run(plan, plan.parent, None)
    require(parent["status"] == "completed" and parent["failed"], "parent not reproduced")
    if public is None:
        public = parent["failed_indices"][:1]
    fixed = None
    if plan.description["parent_revision"] != plan.description["revision"]:
        fixed = native.run(plan, plan.reference, None)
    return Contract(
        plan,
        dict(version=VERSION, plan=plan.description, parent=parent, reference=fixed, public=public),
    )


def write(contract, path):
    contract.validate()
    raw = (canonical_json(contract.record) + "\n").encode()
    with Path(path).open("xb") as f:
        f.write(raw)
    return str(path) + "::sha256:" + digest(raw)


def registry(sources, pins, dependencies):
    bundles = {}
    for pin in pins:
        name, sep, checksum = str(pin).rpartition("::sha256:")
        path = Path(name)
        require(
            sep
            and native.SHA.fullmatch(checksum)
            and not path.is_symlink()
            and path.is_file()
            and path.stat().st_size <= 4 * 1024 * 1024,
            "expected a pinned test contract",
        )
        raw = path.read_bytes()
        require(digest(raw) == checksum, "contract file changed")
        data = parse_protocol_json(raw)
        item = data["plan"]
        key = item["repo"]
        require(key in sources and key not in bundles, "missing or duplicate parent")
        p = native.plan_for(sources[key], item["revision"], item["suite"], dependencies)
        bundles[key] = Contract(p, data)
    return bundles


def _scope(contract, job, modules, stage):
    contract.validate()
    plan = contract.plan
    require(
        job["contract"] == contract.binding
        and job["repo"] == plan.description["repo"]
        and job["revision"] == plan.description["parent_revision"]
        and modules
        and modules.keys() <= plan.parent.keys()
        and all(plan.parent[k] != value for k, value in modules.items()),
        "different candidate",
    )
    previous = None
    if stage == "independent":
        first = inspect(contract, job, modules, "public")
        require(first["verdict"] == "passed", "no passing public check")
        previous = first["seal"]
    return scope_digest(
        job, contract.binding, hashes(modules), stage, contract.indices(stage), previous
    )


def scope_digest(job, binding, changed, stage, indices, previous):
    return fingerprint(
        [
            VERSION,
            job["id"],
            job["binding"],
            binding,
            job["revision"],
            changed,
            stage,
            indices,
            previous,
        ]
    )


def approve(contract, job, modules, stage):
    expected = {"public": "review", "independent": "passed"}
    require(
        stage in PHASES and job["status"] == expected[stage] and stage not in job.get("checks", {}),
        "not awaiting approval",
    )
    scope = _scope(contract, job, modules, stage)
    at = datetime.now(timezone.utc).isoformat()
    job.setdefault("checks", {})[stage] = dict(at=at, approval=fingerprint([scope, at]))
    job["status"] = "testing" if stage == "public" else "accepting"


def _authorized(contract, job, modules, stage):
    scope = _scope(contract, job, modules, stage)
    entry = job["checks"][stage]
    require(entry["approval"] == fingerprint([scope, entry["at"]]), "missing or incorrect approval")
    return entry


def _match(contract, stage, sources, row):
    keep = contract.indices(stage)
    native.verify_run(contract.plan, sources, keep, row)
    base = contract.record["parent"]
    require(
        row["collection"] == base["collection"]
        and row["collected"] == base["collected"]
        and row["pytest"] == base["pytest"]
        and row["nodes"] == [base["nodes"][i] for i in keep],
        "test inventory changed",
    )


def _verdict(contract, job, modules, stage):
    entry = _authorized(contract, job, modules, stage)
    before = entry["before"]
    after = entry["after"]
    plan = contract.plan
    _match(contract, stage, plan.parent, before)
    _match(contract, stage, plan.parent | modules, after)
    actual = set(contract.record["parent"]["failed_indices"]) & set(contract.indices(stage))
    require(actual == set(before["failed_indices"]), "baseline results changed")
    runs = [contract.record["parent"]["run"]]
    if contract.record["reference"]:
        runs.append(contract.record["reference"]["run"])
    for name in PHASES[: PHASES.index(stage) + 1]:
        runs.extend(job["checks"][name][k]["run"] for k in ("before", "after"))
    require(len(runs) == len(set(runs)), "repeated native run")
    if stage == "public":
        require(before["failed"], "missing baseline failure")
        return "failed" if after["failed"] else "passed"
    return "independent_failed" if after["failed"] else "verified"


def _seal(entry, verdict):
    return fingerprint([entry["approval"], entry["before"], entry["after"], verdict])


def inspect(contract, job, modules, stage):
    verdict = _verdict(contract, job, modules, stage)
    entry = job["checks"][stage]
    require(
        entry["verdict"] == verdict and entry["seal"] == _seal(entry, verdict), "altered verdict"
    )
    return entry


def verified(contract, job, modules):
    require(job["status"] == "verified", "independent check required")
    entry = inspect(contract, job, modules, "independent")
    require(entry["verdict"] == "verified", "independent rejection")
    return entry["seal"]


def perform(contract, job, modules, stage, guard):
    entry = _authorized(contract, job, modules, stage)
    require(
        set(entry) == {"approval", "at"}
        and job["status"] == ("testing" if stage == "public" else "accepting"),
        "already consumed",
    )
    p = contract.plan
    for key, sources in (("before", p.parent), ("after", p.parent | modules)):
        guard()
        row = native.run(p, sources, contract.indices(stage))
        entry[key] = row
        guard()
        if row["status"] in ("timed_out", "output_limit"):
            job["status"] = row["status"]
            return
        _match(contract, stage, sources, row)
        if key == "before":
            require(
                set(row["failed_indices"])
                == set(contract.record["parent"]["failed_indices"]) & set(row["selected"]),
                "baseline results changed",
            )
    verdict = _verdict(contract, job, modules, stage)
    entry.update(verdict=verdict, seal=_seal(entry, verdict))
    job["status"] = verdict
    if stage == "public":
        last = job["attempts"][-1]
        if verdict == "failed":
            last["error"] = "test_failed"
        last["native_receipt"] = entry["seal"]
