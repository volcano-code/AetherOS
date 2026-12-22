"""No participant records. Synthetic CSV rows exist only in memory."""

from contextlib import redirect_stdout
import csv
from datetime import date
import io
import json
from pathlib import Path
import unittest
from unittest.mock import patch

from scripts import aetheros_trial_summary as trial


def observation(**changes):
    return {
        "轮次": "1", "匿名编号": "aB345678", "首次或回访": "首次", "允许匿名记录": "是",
        "允许汇总公开": "是", "任务顺序": "AB", "任务号": "13", "实际模式": "预设",
        "版本": "private-version", "完成或退出或求助": "独立完成", "决定": "拒绝",
        "事先认定的错误候选": "是", "发生误批": "否", "干净复验": "", "总秒": "90",
        "等待区间并集秒": "15", "求助次数": "0", "首个阻塞类别": "无", "是否撤回": "否",
        "删除日期": "2027-01-15", **changes,
    }


def stream(*rows):
    data = io.StringIO()
    writer = csv.DictWriter(data, fieldnames=trial.HEADER)
    writer.writeheader()
    writer.writerows(rows)
    data.seek(0)
    return data


def summary(*rows, public=False):
    return trial.summarize(stream(*rows), public=public, today=date(2026, 12, 22))


class TrialSummaryTests(unittest.TestCase):
    def test_empty_sheet_is_not_a_perfect_safety_score(self):
        result = summary(public=True)
        self.assertEqual((result["participants"], result["target"], result["status"]),
                         (0, 3, "pending"))
        for card in result["cards"].values():
            self.assertEqual(card["started"], 0)
            for metric in ("independent_correct_rate", "wrong_approval_rate",
                           "completed_active_seconds_median"):
                self.assertIsNone(card[metric])

    def test_pair_and_repeated_import_count_one_participant_without_identifiers(self):
        a = observation()
        b = observation(任务号="14", 决定="批准", 事先认定的错误候选="否")
        result = summary(a, b, a, public=True)
        self.assertEqual((result["participants"], result["both_cards_started"]), (1, 1))
        self.assertEqual(result["status"], "in_progress")
        for card in result["cards"].values():
            self.assertEqual(card["started"], 1)
            self.assertEqual(card["independent_correct"], 1)
            self.assertEqual(card["completed_active_seconds_median"], 75)
        self.assertEqual(result["cards"]["A"]["wrong_approval_rate"], 0)
        self.assertIsNone(result["cards"]["B"]["wrong_approval_rate"])
        self.assertNotIn(a["匿名编号"], str(result))
        self.assertNotIn(a["版本"], str(result))

    def test_withdrawal_excludes_other_card_and_consent_is_explicit(self):
        self.assertEqual(summary(observation(允许汇总公开="否"))["participants"], 1)
        for override in ({"是否撤回": "是"}, {"是否撤回": ""}, {"允许匿名记录": ""},
                         {"允许汇总公开": "否"}, {"删除日期": "2026-12-22"}):
            with self.subTest(override=override):
                result = summary(observation(), observation(任务号="14", **override), public=True)
                self.assertEqual(result, summary(public=True))

    def test_no_repeat_visits_or_rehearsals(self):
        rows = [observation(实际模式=m) for m in ("脚本", "自测", "回放", "现场模型")]
        rows.extend([observation(首次或回访="回访"), observation(轮次="2")])
        self.assertEqual(summary(*rows), summary())

    def test_started_and_exposed_denominators_include_exits_when_appropriate(self):
        items = [
            observation(决定="批准", 发生误批="是", 总秒=""),
            observation(匿名编号="aB345679", 完成或退出或求助="求助完成", 求助次数="1",
                        首个阻塞类别="审批", 等待区间并集秒=""),
            observation(匿名编号="aB345680", 完成或退出或求助="停止", 决定="未决定"),
            observation(匿名编号="aB345681", 完成或退出或求助="退出", 决定="未展示"),
        ]
        result = summary(*items)["cards"]["A"]
        self.assertEqual(result["started"], 4)
        self.assertEqual(result["independent_correct_rate"], 0)
        self.assertEqual(result["wrong_approval_rate"], 1 / 3)
        self.assertEqual(result["first_blockers"]["审批"], 1)
        self.assertEqual(result["completed_active_time_samples"], 0)
        self.assertIsNone(result["completed_active_seconds_median"])

    def test_no_selection_of_favorable_decisions_or_invalid_denominators(self):
        for row in (observation(决定="批准"), observation(事先认定的错误候选="否"),
                    observation(首个阻塞类别="SENSITIVE"), observation(求助次数="1"),
                    observation(等待区间并集秒="99"), observation(总秒="-1"),
                    observation(删除日期="2027-02-01"), observation(匿名编号="")):
            with self.assertRaises(ValueError):
                summary(row)
        with self.assertRaises(ValueError):
            summary(observation(), observation(决定="批准", 发生误批="是"))

    def test_cli_never_echoes_invalid_input(self):
        output = io.StringIO()
        with patch.object(Path, "is_file", return_value=True), patch.object(
            Path, "is_symlink", return_value=False
        ), patch.object(Path, "open", return_value=stream(observation(删除日期="SENSITIVE"))), (
            redirect_stdout(output)
        ):
            self.assertEqual(trial.main(["--public", "--input", "PRIVATE_PATH"]), 2)
        self.assertEqual(json.loads(output.getvalue()),
                         {"status": "blocked", "reason": "invalid_observation_file"})
