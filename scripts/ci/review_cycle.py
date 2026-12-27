#!/usr/bin/env python3
"""Explicit Docker integration rehearsal using scripted model replies on a synthetic repo."""

import argparse
from pathlib import Path
import sys
import time
from uuid import uuid4

ROOT = Path(__file__).resolve().parents[2]
sys.path[:0] = [str(ROOT), str(ROOT / "tests")]
import test_22_approval as reviews  # noqa:E402
from aetheros.history.admission import require, save_new  # noqa:E402
from aetheros.history.admit_runner import fingerprint  # noqa:E402
from aetheros.workbench import review_cycle  # noqa:E402


class Rehearsal(reviews.SecondReview):
    def settled(self, expected):
        end = time.monotonic() + 90
        while self.service.active is not None:
            require(time.monotonic() < end, "worker still running")
            time.sleep(0.05)
        row = self.send()["jobs"][0]
        self.assertEqual(row["status"], expected)
        return dict(id=row["id"], binding=row["binding"])

    def exercise(self):
        body = dict(
            action="recover",
            repo=self.repo.key,
            issue="add_units",
            model="q8",
            examples="[]",
            id=uuid4().hex,
        )
        with reviews.prior.offline([reviews.prior.DIAG, dict(expression="extra - current")]):
            self.send(body)
            parent = self.settled("review")
        self.send(dict(parent, action="test"))
        self.settled("failed")
        self.refresh()
        with reviews.prior.offline([reviews.prior.DIAG, reviews.GOOD]):
            self.send(dict(parent, action="revise", proposal=uuid4().hex))
            second = self.settled("review")
        self.send(dict(parent, action="test"), status=409)
        self.send(dict(second, action="test", binding=parent["binding"]), status=409)
        self.send(dict(second, action="test"))
        self.settled("passed")
        self.send(dict(second, action="test"), status=409)
        jobs, head = self.service.history()
        records = []
        for job in jobs.values():
            modules = self.service._candidate(job)
            review_cycle.verify(self.service.native, job, modules)
            run = job["attempts"][0]
            records.append(
                dict(
                    id=job["id"],
                    binding=job["binding"],
                    round=job["round"],
                    status=job["status"],
                    parent=job.get("parent"),
                    native_binding=job["native_binding"],
                    diff=fingerprint(run["diff"]),
                    before=run["before"],
                    after=run["after"],
                    receipt=run["native_receipt"],
                    uses=run["summary"]["correction"]["repository"],
                )
            )
        self.assertEqual(len(records), 2)
        self.assertEqual(len({r[s]["run"] for r in records for s in ("before", "after")}), 4)
        self.assertEqual((self.path / "stock.py").read_text(), "uncommitted\n")
        return dict(
            model="fixture",
            encoder="fixture",
            repo="synthetic",
            history=head,
            original_untouched=True,
            restart=True,
            conflicts=3,
            proposals=records,
        )


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--output", required=True, type=Path)
    args = cli.parse_args()
    require(not args.output.exists(), "use a fresh output file")
    scenario = Rehearsal()
    try:
        scenario.setUp()
        result = scenario.exercise()
    finally:
        scenario.doCleanups()
    save_new(args.output, result)
    print(fingerprint(result))
