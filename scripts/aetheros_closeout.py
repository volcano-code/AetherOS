#!/usr/bin/env python3
"""Audit the frozen R4 results and release candidate with the Python standard library."""

import argparse
from hashlib import sha256
import json
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from aetheros.history import closeout  # noqa: E402
from aetheros.history.admission import require  # noqa: E402
from aetheros.history.admit_runner import fingerprint  # noqa: E402
from aetheros.history.fourteen_score import same  # noqa: E402
from aetheros.history.twenty import load  # noqa: E402
from aetheros.workbench import delivery_receipts  # noqa: E402
from scripts import aetheros_candidate as rc  # noqa: E402
from scripts import aetheros_rejected_delivery as rejected  # noqa: E402
from scripts import aetheros_trial_ready as trial  # noqa: E402

PROOF = rc.BASE / "rechecks"
DELIVERIES = rc.BASE.parent / "r4-23/deliveries"
COMMIT = "6a6bad74a3872f2215129ca44468a158dcf1cce4"
STOCK = "69198e71a77038c42abc3bf1448345100945e6a8195958524fd263de9e96582c"
RELEASE = rc.ROOT / "releases/candidates"


def runs(receipt):
    return {stage["run"] for phase in receipt["runs"].values() for stage in phase.values()}


def original_runs(doc):
    package = doc["package"]
    return {
        entry[side]["run"]
        for entry in package["job"]["checks"].values()
        for side in ("before", "after")
    } | {row["run"] for key in ("parent", "reference") if (row := package["contract"][key])}


def scripted(report):
    reference = load(rc.BASE.parent / "r4-02/controls.json")
    controls = {row["card"]: trial.fingerprint(row) for row in reference["runs"]}
    expected = [dict(card=key, run_sha256=controls[key]) for key in "".join(trial.ORDERS)]
    same(
        report,
        dict(
            kind="scripted_browser_rehearsal",
            provider="offline_fixture",
            status="passed",
            participants=0,
            model_calls=0,
            image="sha256:79157d6e6006bc59c30c65206a99a45842e51ab9c7c906a48896c3cb19307b53",
            test_image="sha256:f9a4322dd6fe1ce103f1043a5b9bb208663e2d3f12ec76f98563ec04263889c1",
            orders=list(trial.ORDERS),
            checks=expected,
        ),
    )
    return len(expected)


def rechecks(folder=PROOF):
    history, current, revisions = set(), set(), set()
    cases = {"humanize": 7, "humanize-feedback": 7, "python-dotenv": 44}
    for case, independent in cases.items():
        source = DELIVERIES / case
        body = load(source / "bundle.json")
        old = load(source / "restored.json")
        fresh = load(folder / (case + ".json"))
        tree = load(folder / (case + "-tree.json"))
        expected = old["digest"]
        report = delivery_receipts.audit(body, fresh, expected)
        same(
            tree,
            dict(before=old["before"], after=old["before"], commit=COMMIT, digest=expected),
        )
        require(
            report["origin"] == "model"
            and (report["public"], report["independent"]) == (1, independent),
            "changed delivery scope",
        )
        revisions.add(report["revision"])
        history.update(runs(load(source / "replay.json")))
        history.update(original_runs(body))
        current.update(runs(fresh))
    require(len(revisions) == 2, "wrong number of upstream defects")
    same(
        load(folder / "inventory.json"),
        dict(
            kind="synthetic_inventory",
            participants=0,
            model_calls=0,
            actions=["lexical", "reject", "lexical", "test", "accept", "bundle"],
            public=1,
            independent=2,
            restored=True,
        ),
    )
    stock = load(folder / "stock-bundle.json")
    fresh = load(folder / "stock-replay.json")
    result = delivery_receipts.audit(stock, fresh, STOCK)
    history.update(original_runs(stock))
    current.update(runs(fresh))
    require(
        (result["origin"], result["public"], result["independent"]) == ("grammar", 1, 2)
        and stock["package"]["proposal"]["tokens"] == 0
        and stock["package"]["proposal"]["model"] is None,
        "different demo",
    )
    blocked = load(folder / "blocked.json")
    same(
        blocked,
        dict(control=rejected.REJECTED, export="refused", runs=blocked["runs"]),
    )
    same(rejected.verify(blocked["runs"]), dict(public=1, independent=7, failed=1))
    current.update(runs(blocked))
    require(len(current) == 4 * (2 + len(cases)) and current.isdisjoint(history), "reused runs")
    return dict(
        known_defects=len(revisions),
        fresh_rehearsals=len(cases),
        synthetic_rehearsals=1,
        rejected_rehearsals=1,
    )


def digest(path):
    require(path.is_file() and not path.is_symlink(), "missing regular file")
    return sha256(path.read_bytes()).hexdigest()


def published(data, folder=RELEASE):
    evidence = load(folder / (rc.NAME + ".json"))
    path = folder / rc.NAME
    checksum = digest(path)
    same(
        evidence,
        dict(
            source=evidence["source"],
            version=rc.replay.VERSION,
            archive=rc.NAME,
            bytes=path.stat().st_size,
            sha256=checksum,
            demo_sha256=digest(rc.BASE / "DEMO.mp4"),
            captions_sha256=digest(rc.BASE / "DEMO.zh.vtt"),
            application_sha256=digest(rc.BASE / "APPLICATION.pdf"),
            agent_sha256=digest(rc.BASE / "AGENT.pdf"),
        ),
    )
    require(
        (folder / (rc.NAME + ".sha256")).read_bytes() == f"{checksum}  {rc.NAME}\n".encode(),
        "bad archive checksum",
    )
    rc.check_archive(path, expected_files=rc.assets(data), expected_source=evidence["source"])
    return dict(source=evidence["source"], archive_sha256=checksum)


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument(
        "--published", action="store_true", help="Also verify the tracked candidate and video"
    )
    args = cli.parse_args()
    data = closeout.collect()
    totals = rc.replay.recount(data)
    result = dict(
        **totals,
        **rechecks(),
        snapshot=fingerprint(data),
        latency=fingerprint(data["timing"]),
        coder="not_run",
        scripted_trial_sessions=scripted(load(rc.BASE / "trial/check.json")),
        replayed_issues=len(data["development"]["rows"]),
    )
    if args.published:
        result.update(published(data))
    print(json.dumps(result, indent=2))


if __name__ == "__main__":
    main()
