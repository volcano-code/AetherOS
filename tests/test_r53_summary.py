"""Contribution, intervention and privacy checks for the second regression view."""

import test_21_views as views
from scripts import aetheros_causal_report as export
from tempfile import TemporaryDirectory
from pathlib import Path
from copy import deepcopy
import json
from unittest import TestCase
from unittest.mock import patch

from aetheros.history import causal_retry_report as retry, causal_retry_score as score
from test_r53_report import sample
import test_r53_experiment as experiment


def example():
    public = sample()
    fixture = experiment.Paired()
    fixture.setUp()
    trial = fixture.run_trial()
    projected = {}
    for scope, ref in public["groups"].items():
        item = ref["rows"][0]
        goals = {"guided": scope == "primary", "rules": True, "ordered": False}
        tasks = {
            "F01": dict(
                repo=item["repo"],
                target=item["target"],
                arms={
                    name: score.case(arm, "passed" if goals[name] else "hidden_failed")
                    for name, arm in trial["arms"].items()
                },
            )
        }
        totals = {name: score.metrics([tasks["F01"]["arms"][name]]) for name in score.MODES}
        paired = {name: score.paired(tasks, name) for name in ("ordered", "rules")}
        batch = dict(records={"F01": trial})
        report = dict(tasks=tasks, totals=totals, paired=paired, physical=score.costs(batch))
        native = dict(tasks={"F01": {a: "passed" for a in score.MODES}})
        projected[scope] = retry.project(ref, batch, report, native)
        if scope == "primary":
            tasks["F01"].update(
                reproduced=True, located=True, editable=True, probes=5, private="secret"
            )
            holdout = retry.fresh(batch, report, native)
    return dict(public, retry=projected, holdout=holdout)


class Projection(TestCase):
    def test_choice_and_real_corrections_are_separately_attributed(self):
        data = example()
        txt = json.dumps(data, ensure_ascii=False)
        for term in (
            "x-y",
            "x+y",
            "x + y",
            "actual",
            "counterexample",
            "response",
            "private",
            "offered_code",
        ):
            self.assertNotIn(term, txt)
        stats = retry.totals(data["retry"], "guided")
        self.assertEqual(
            (stats["passed"], stats["selected_passes"], stats["written_passes"]), (1, 1, 0)
        )
        self.assertEqual((stats["corrected_public"], stats["corrected_hidden"]), (2, 1))
        g = data["retry"]["primary"]
        self.assertEqual(g["paired"]["ordered"]["guided_only"], ["F01"])
        self.assertEqual(g["summary"]["ordered"]["first_passes"], 0)
        self.assertEqual(g["rows"][0]["arms"]["guided"]["events"][1]["action"], "arithmetic")
        self.assertEqual(g["rows"][0]["arms"]["guided"]["events"][1]["outcome"], "all")
        self.assertEqual(g["physical"]["requests"], 2)
        self.assertEqual(g["physical"]["reused"], 1)
        self.assertIn("执行失败后", retry.markdown(data))

    def test_stopping_point_uses_all_executions_and_keeps_partial_changes_distinct(self):
        arm = dict(status="rejected", executions=0, edits=2, events=[{}, {}])
        self.assertEqual(retry.stopping_point(arm), "blocked")
        arm.update(executions=1, events=[dict(fixed=1, broken=1), {}])
        self.assertEqual(retry.stopping_point(arm), "none")
        arm["events"][0]["broken"] = 0
        self.assertEqual(retry.stopping_point(arm), "partial")
        self.assertEqual(retry.stopping_point(dict(arm, status="hidden_failed")), "hidden_failed")
        arm.update(status="passed", retry=False)
        self.assertEqual(retry.stopping_point(arm), "after_static")
        self.assertEqual(retry.stopping_point(dict(arm, edits=1)), "first")
        self.assertEqual(retry.stopping_point(dict(arm, retry=True)), "recovered")

    def test_first_draft_audit_checks_binding_and_counts_distinct_changes(self):
        def batch(name):
            first = dict(
                turn=dict(response="body", request_sha256="q"),
                executed=False,
                status="rejected",
                error="syntax",
            )
            return dict(
                records={"F01": dict(ticket="t", hit="h", arms={name: dict(attempts=[first])})}
            )

        before = batch("direct")
        after = batch("guided")
        expected = dict(contacted=1, requests=1, answers=1, outcomes=1)
        self.assertEqual(retry.drafts(before, after), expected)
        row = after["records"]["F01"]
        edit = row["arms"]["guided"]["attempts"][0]
        edit["turn"].update(response="alternate")
        self.assertEqual(retry.drafts(before, after), dict(expected, answers=0))
        edit.update(error="duplicate_ast")
        self.assertEqual(retry.drafts(before, after), dict(expected, answers=0, outcomes=0))
        row["ticket"] = "moved"
        with self.assertRaises(ValueError):
            retry.drafts(before, after)
        comparison = "\n".join(retry._bridge(example()))
        self.assertIn("主组F01", comparison)
        self.assertIn("补充组F01", comparison)
        self.assertNotIn("独立组", comparison)

    def test_holdout_is_disjoint_and_only_exposes_location_flags(self):
        data = example()
        self.assertEqual(
            data["holdout"]["rows"][0]["locator"],
            dict(reproduced=True, located=True, editable=True, probes=5),
        )
        s = retry.markdown(data, independent=True)
        for word in ("独立组 F01", "探测 5 次", "命中目标", "(frozen.json)", "实际调用 2 次"):
            self.assertIn(word, s)
        for word in ("两组合计", "primary/", "补充组", "secret"):
            self.assertNotIn(word, s)
        self.assertNotIn("独立组 F01", retry.markdown(data))

    def test_holdout_validation_before_reading_answers_or_results(self):
        from aetheros.history import causal_holdout as trial

        with (
            patch.object(trial, "inputs", return_value=(1, 2)),
            patch.object(trial, "read", return_value={}) as read,
            patch.object(trial, "validate", side_effect=ValueError("unsealed")),
        ):
            with self.assertRaisesRegex(ValueError, "unsealed"):
                retry.independent()
            read.assert_called_once_with(trial.EV / "frozen.json")

    def test_reject_changed_identifiers_and_unbounded_free_text(self):
        row = experiment.Paired()
        row.setUp()
        records = row.run_trial()["arms"]["guided"]
        copy = deepcopy(records)
        copy["attempts"][1]["kind"] = "a private message"
        with self.assertRaises(ValueError):
            retry.case(score.case(records, "passed"), copy, "passed")
        with self.assertRaises(ValueError):
            retry.project({"rows": []}, {"records": {"F01": {}}}, {"tasks": {"F01": {}}}, {})

    def test_graded_inputs_never_open_before_both_sets_verify(self):
        with (
            patch.object(retry.study, "inputs", return_value=(1, 2, 3)),
            patch.object(retry.study.st, "read", return_value={}),
            patch.object(retry.score, "verify", side_effect=[None, ValueError("unsealed")]),
            patch.object(retry, "_read") as read,
        ):
            with self.assertRaisesRegex(ValueError, "unsealed"):
                retry.collect({})
            read.assert_not_called()


class DualReport(views.StopViews):
    def test_stop_states_evidence_and_explicit_native_approval(self):
        self.data = example()
        with patch.object(
            views,
            "FIXTURE",
            views.FIXTURE.replace("const job=", "data.causal_policy=policy;const job="),
        ):
            super().test_stop_states_evidence_and_explicit_native_approval()

    def exercise(self, page):
        page.set_default_timeout(3800)
        with TemporaryDirectory() as root:
            path = Path(root) / "report.html"
            path.write_text(export.render(self.data))
            requests = []
            page.on("request", lambda req: requests.append(req.url))
            page.goto(path.as_uri())
            main = page.locator("main")
            self.assertIn("独立任务的自主修复表现", main.inner_text())
            self.assertIn("命中目标 1/1", main.inner_text())
            self.assertIn("实际调用 2 次", main.inner_text())
            page.locator(".cr-breakdown summary").click()
            self.assertIn(
                "经历执行失败后通过保留", page.locator(".cr-breakdown table").inner_text()
            )
            self.assertTrue(page.evaluate("document.documentElement.scrollWidth<=innerWidth+1"))
            group = page.get_by_label("任务范围")
            self.assertTrue(group.is_disabled())
            self.assertEqual(group.locator("option").count(), 1)
            self.assertEqual(page.locator(".cr-row").count(), 1)
            page.locator(".cr-row summary").click()
            self.assertIn("探测 5 次 · 已复现 · 命中目标 · 可编辑", main.inner_text())
            self.assertNotIn("undefined", main.inner_text())
            page.get_by_label("筛选任务").select_option("miss")
            self.assertEqual(page.locator(".cr-row").count(), 0)
            page.get_by_label("评测轮次").select_option("retry")
            self.assertEqual(group.input_value(), "all")
            self.assertIn("反例纠错与修复表现", main.inner_text())
            self.assertIn("实际调用 4 次", main.inner_text())
            self.assertEqual(page.locator(".cr-row").count(), 2)
            page.get_by_role("button", name="查看仅模型选择组通过的任务").click()
            self.assertEqual(page.locator(".cr-row").count(), 1)
            page.get_by_label("筛选任务").select_option("chosen")
            page.locator(".cr-row summary").click()
            text = main.inner_text()
            for word in ("选择 M1", "实测全部通过", "算术运算", "模型选取", "1/2", "上游测试通过"):
                self.assertIn(word, text)
            for word in ("NaN", "undefined", "counterexample", "private"):
                self.assertNotIn(word, text)
            page.get_by_label("对照策略").select_option("rules")
            page.get_by_label("筛选任务").select_option("other_only")
            self.assertEqual(page.locator(".cr-row").count(), 1)
            self.assertIn("净变化 -1 题", main.inner_text())
            page.get_by_label("任务范围").select_option("extension")
            self.assertTrue(page.evaluate("document.documentElement.scrollWidth<=innerWidth+1"))
            page.get_by_label("评测轮次").select_option("holdout")
            self.assertEqual(group.input_value(), "holdout")
            self.assertNotIn("补充组", main.inner_text())
            page.get_by_label("评测轮次").select_option("diagnosis")
            self.assertEqual(page.get_by_label("任务范围").input_value(), "extension")
            self.assertIn("根因诊断与修复表现", main.inner_text())
            page.get_by_label("评测轮次").select_option("retry")
            self.assertEqual(page.locator(".cr-row").count(), 1)
            self.assertTrue(page.evaluate("document.documentElement.scrollWidth<=innerWidth+1"))
            self.assertEqual(requests, [path.as_uri()])
