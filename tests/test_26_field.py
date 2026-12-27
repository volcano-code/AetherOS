"""Only in-memory observations. Rehearsals never count as consented participants."""

import csv
from datetime import date
from io import StringIO
import json
from pathlib import Path
import tempfile
import unittest

from test_trial_summary import observation, stream

TODAY = date(2026, 12, 27)


def pair(i):
    user = f"external{i}"
    return [
        observation(匿名编号=user),
        observation(匿名编号=user, 任务号="14", 决定="批准", 事先认定的错误候选="否"),
    ]


def visitor(i, **update):
    row = dict(
        匿名编号=f"visitors{i}",
        未参与研发="是",
        首次或回访="首次",
        允许匿名记录="是",
        允许汇总公开="是",
        版本="b00bfee",
        实际模式="本地工作台",
        求助次数=0,
        首个阻塞类别="无",
        下载交付包="是",
        新副本复验="通过",
        是否撤回="否",
        删除日期="2027-01-20",
    )
    row.update(update)
    return row


def evaluate(first=(), visitors=(), public=False):
    from scripts import aetheros_field_trial as field

    raw = StringIO()
    w = csv.DictWriter(raw, fieldnames=field.HEADER)
    w.writeheader()
    w.writerows(visitors)
    raw.seek(0)
    return field.summarize(stream(*first), raw, today=TODAY, public=public)


class FieldTest(unittest.TestCase):
    def test_pending_rates_and_no_identifiers(self):
        r = evaluate()
        self.assertEqual(r["status"], "pending")
        self.assertIsNone(r["review"]["wrong_approval_rate"])
        self.assertIsNone(r["workbench"]["unassisted_rate"])
        self.assertIsNone(r["goal_met"])
        r = evaluate(pair(1), [visitor(1, 实际模式="脚本")])
        self.assertEqual(r["workbench"]["participants"], 0)
        self.assertNotIn("external1", json.dumps(r))
        self.assertEqual(r["status"], "review_in_progress")

    def test_wrong_approval_stops_before_usage_can_be_claimed(self):
        first = pair(1) + pair(2) + pair(3)
        first[0].update(决定="批准", 发生误批="是")
        r = evaluate(first, [visitor(i) for i in range(5)])
        self.assertEqual(r["status"], "stop_for_review")
        self.assertEqual(r["review"]["wrong_approvals"], 1)
        self.assertEqual(r["review"]["wrong_shown"], 3)
        self.assertFalse(r["goal_met"])
        first[0].update(允许汇总公开="否")
        r = evaluate(first, public=True)
        self.assertEqual(r["review"]["participants"], 2)
        self.assertEqual(r["review"]["wrong_approvals"], 0)
        self.assertNotIn("can_start", r)

    def test_keep_exits_in_the_denominator_and_require_confirmed_replay(self):
        first = pair(1) + pair(2) + pair(3)
        users = [visitor(i) for i in range(4)] + [visitor(4, 下载交付包="否", 新副本复验="退出")]
        r = evaluate(first, users)
        self.assertTrue(r["goal_met"])
        self.assertEqual(r["workbench"]["unassisted_rate"], 0.8)
        users[2].update(求助次数=1, 首个阻塞类别="复验")
        r = evaluate(first, users)
        self.assertFalse(r["goal_met"])
        self.assertEqual(r["workbench"]["assisted"], 1)
        self.assertEqual(r["workbench"]["downloads"], 4)

    def test_first_visit_cannot_be_counted_in_both_exercises(self):
        shared = visitor(1, 匿名编号="external1")
        for public in (False, True):
            with self.subTest(public=public), self.assertRaises(ValueError):
                evaluate(pair(1), [shared], public=public)
        # A duplicate that has been explicitly withdrawn is no longer counted.
        archived = dict(shared, 是否撤回="是")
        self.assertEqual(evaluate(pair(1), [archived])["workbench"]["participants"], 0)

    def test_disallow_approval_gap_and_unseen_cards(self):
        first = pair(1) + pair(2) + pair(3)
        first[1].update(完成或退出或求助="停止", 决定="未决定")
        first[2].update(完成或退出或求助="退出", 决定="未展示")
        r = evaluate(first)
        self.assertEqual(r["review"]["pairs_decided"], 1)
        self.assertEqual(r["review"]["wrong_shown"], 2)
        self.assertFalse(r["can_start"])

    def test_exclude_withdrawn_expired_nonpublic_and_nonparticipants(self):
        users = [
            visitor(0),
            visitor(0, 是否撤回="是"),
            visitor(1, 允许汇总公开="否"),
            visitor(2, 删除日期="2026-12-27"),
            visitor(3, 未参与研发="否"),
            visitor(4, 允许匿名记录="否"),
            visitor(5, 首次或回访="回访"),
        ]
        self.assertEqual(evaluate(visitors=users)["workbench"]["participants"], 1)
        self.assertEqual(evaluate(visitors=users, public=True)["workbench"]["participants"], 0)
        with self.assertRaises(ValueError):
            evaluate(visitors=[visitor(0), visitor(0, 求助次数=2)])
        for change in (
            dict(求助次数=""),
            dict(下载交付包="否"),
            dict(首个阻塞类别="personal note"),
        ):
            with self.assertRaises(ValueError):
                evaluate(visitors=[visitor(0, **change)])

    def test_prepare_never_writes_inside_repo_or_replaces_observations(self):
        from scripts import aetheros_field_trial as field

        with self.assertRaises(ValueError):
            field.prepare(field.ROOT / "example-kit")
        with tempfile.TemporaryDirectory() as work:
            root = Path(work) / "trial"
            field.prepare(root)
            with self.assertRaises(FileExistsError):
                field.prepare(root)
            for name in ("observations.csv", "workbench.csv", "consent.md", "C.md"):
                self.assertEqual((root / name).stat().st_mode & 0o777, 0o600)
            self.assertEqual(field.report(root, True)["status"], "pending")
