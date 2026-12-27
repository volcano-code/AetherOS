"""Consistency checks on the published, deliberately non-blind workbench walkthroughs."""

from aetheros.history.admission import require
from . import delivery_receipts, native_partition
from .delivery_bundle import load


def _sample(folder, name, ref, attempt):
    root = folder / "deliveries" / name
    doc = load(root / "bundle.json")
    replay = load(root / "replay.json")
    clean = load(root / "restored.json")
    result = delivery_receipts.audit(doc, replay, ref["digest"])
    item = doc["package"]
    proposal = item["proposal"]
    job = item["job"]
    actions = attempt["actions"]
    expected = (["propose", "test", "revise"] if proposal["parent"] else ["deliver"]) + [
        "test",
        "accept",
    ]
    require(
        dict(result, slug=ref["slug"]) == ref
        and attempt["status"] == actions[-1]["status"] == "verified"
        and [a["action"] for a in actions] == expected
        and [a["status"] for a in actions[-3:]] == ["review", "passed", "verified"]
        and all(a["binding"] == job["binding"] for a in actions[-3:])
        and actions[-3]["source"] == proposal["origin"]
        and actions[-3]["receipt"] == proposal["receipt"]
        and actions[-3]["policy"] == proposal["policy"]
        and actions[-3]["tokens"] == proposal["tokens"]
        and actions[-3]["ms"] == proposal["elapsed_ms"],
        "different proposal",
    )
    require(
        clean["digest"] == doc["digest"]
        and clean["before"] == clean["after"] == clean["rehearsal"]
        and clean["before"]["dirty"] == 2
        and native_partition.SHA.fullmatch(clean["before"]["tree"]),
        "original checkout changed",
    )
    return item


def _challenges(data, samples):
    record = samples["humanize"]["contract"]
    child = samples["humanize-feedback"]
    require(record == child["contract"], "unpaired test fixture")
    for name, status in (("blocked", "independent_failed"), ("public_failure", "failed")):
        control = data["controls"][name]
        job = control["job"]
        seal, _ = delivery_receipts.check_stages(
            record, job, control["changed"], job["checks"]["public"]["after"]["source"]
        )
        require(
            job["status"] == status
            and control["actor"] == "operator"
            and control["refusal"] == "stale_project_review",
            "unconfirmed refusal",
        )
        if status == "failed":
            rows = data["development"]["feedback2"]["actions"]
            require(
                control["terminal"] == "superseded"
                and child["proposal"]["prior_failure"] == seal
                and child["proposal"]["parent"] == job["id"]
                and child["proposal"]["round"] == 2
                and job["binding"] != child["job"]["binding"]
                and rows[0]["binding"] == rows[1]["binding"] == job["binding"]
                and rows[1]["status"] == "failed",
                "approval reused",
            )
        else:
            require(control["terminal"] == status, "not blocked")


def summarize(folder, data):
    trials = data["development"]
    require(
        set(data["deliveries"]) == {"humanize", "humanize-feedback", "python-dotenv"},
        "missing sample",
    )
    samples = {
        name: _sample(folder, name, ref, trials[ref["slug"]])
        for name, ref in data["deliveries"].items()
    }
    _challenges(data, samples)
    for trial in trials.values():
        for row in trial["actions"]:
            if row["action"] in ("deliver", "revise"):
                require(
                    1 <= row["turns"] <= 4
                    and row["tokens"] > 0
                    and len(row["edits"]) == row["turns"] - 1,
                    "incomplete model turns",
                )
            if row["action"] == "propose":
                require(
                    row["tokens"] == row["turns"] == 0 and row["source"] == "operator",
                    "manual misclassification",
                )
    stop, timeout = data["cancel"], data["timeout"]
    require(
        stop["status"] == "cancelled"
        and stop["tokens"] == 0
        and stop["local_only"] is True
        and stop["timeline"][-1]["outcome"] == "cancelled"
        and [r["name"] for r in stop["timeline"][-1]["stages"]] == ["queue", "index"],
        "incorrect stop",
    )
    after = timeout["after"]
    require(
        timeout["backend"] == native_partition.backend().digest
        and timeout["denied"] == 3
        and after["status"]
        == timeout["timeline"][-1]["outcome"]
        == timeout["status"]
        == "timed_out"
        and after["exited"]
        and after["cleaned"]
        and after["duration_ms"] >= 30000,
        "unconfirmed timeout",
    )
    return dict(
        repositories=len({v["job"]["repo"] for v in samples.values()}),
        deliveries=len(samples),
        blocked=1,
        superseded=1,
        human_trials=0,
        development_runs=len(trials),
        cancelled=True,
        timeout=True,
    )
