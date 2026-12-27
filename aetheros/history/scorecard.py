"""Public projections of verified evidence for the workbench and the portable demo."""

from aetheros.workbench import delivery_report
from . import study_protocol as protocol, study_score
from .admission import require
from .admit_runner import fingerprint
from .twenty import load

EV = protocol.EV.parent / "r4-26"
REHEARSAL = "8c7c729e6b3136dcf4c9eee1628ed270dbb77f529024e39e1568022ed91dd8c4"
ARMS = ("pure", "rules", "agent")


def _checks(job):
    return {
        stage: dict(
            before=c["before"]["failed"],
            after=c["after"]["failed"],
            total=c["after"]["total"],
            seal=c["seal"],
        )
        for stage, c in job["checks"].items()
    }


def challenge():
    folder = EV.parent / "r4-23"
    record = load(folder / "record.json")
    delivery_report.summarize(folder, record)
    positive = folder / "deliveries" / "humanize"
    package = load(positive / "bundle.json")
    restored = load(positive / "replay.json")
    blocked = record["controls"]["blocked"]
    example = load(EV / "rehearsal.json")
    require(
        fingerprint(example) == REHEARSAL
        and example["binding"] == blocked["job"]["binding"]
        and example["actor"] == blocked["actor"] == "operator"
        and example["files"] == blocked["changed"]
        and example["receipt"] == record["development"]["negative"]["actions"][0]["receipt"],
        "wrong negative example",
    )
    return [
        dict(
            actor=example["actor"],
            patch=example["patch"],
            digest=None,
            restored=None,
            **_checks(blocked["job"]),
        ),
        dict(
            actor=package["package"]["proposal"]["origin"],
            patch=package["package"]["patch"],
            digest=package["digest"],
            restored=restored["original"] == restored["restored"],
            **_checks(package["package"]["job"]),
        ),
    ]


def controlled(data, batch, report):
    rows = []
    for k, row in report["rows"].items():
        audit = batch["records"][k]["audit"]["arms"]["agent"]
        a = row["arms"]["agent"]
        trace = [
            {
                f: s[f]
                for f in ("stage", "execution", "origin", "error", "failed", "tokens", "elapsed_ms")
            }
            for s in study_score.timeline(audit)
        ]
        rows.append(
            dict(
                id=k,
                repo=row["repo"],
                issue=data["tickets"][k]["issue"],
                wins=[row["arms"][name]["independent"] for name in ARMS],
                public=row["public"],
                hidden=row["hidden"],
                submitted=a["public"],
                located=a["located"],
                reason=a["failure"],
                source=a["source"],
                constrained=a["constrained"],
                recovered=a["recovered"],
                trace=trace,
                tokens=a["total_tokens"],
                ms=a["model_ms"],
            )
        )
    paired = report["paired"]["agent_rules"]
    stats = report["metrics"]["agent"]
    return dict(
        rows=rows,
        wins=[report["metrics"][a]["independent"] for a in ARMS],
        net=paired["net"],
        only_model=len(paired["direct_left_only"]),
        pairs=[len(paired[k]) for k in ("both", "left_only", "right_only", "neither")],
        recovered=stats["recovered"],
        constrained=stats["constrained"],
        free=stats["direct_free"],
        rules=stats["rules"],
        tokens=stats["total_tokens"],
        requests=stats["requests"],
        ms=stats["model_ms"],
        wilson=stats["wilson95"],
        seal=report["seal"],
        public=stats["public"],
        located=stats["located"],
        executions=stats["model_executions"],
        edits=stats["edit_requests"],
    )


def development():
    data, plan, batch, report = (
        load(protocol.EV / (name + ".json")) for name in ("public", "plan", "frozen", "report")
    )
    study_score.dev_verification(data, plan, batch, report)
    return controlled(data, batch, report)
