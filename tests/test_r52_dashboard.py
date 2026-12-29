"""The workbench publishes counts, not any source, reproducers or model transcripts."""

import json
from unittest import TestCase
from unittest.mock import patch

from aetheros.history import reliable_native as native, reliable_confirmation as trial
import test_21_views as views
import test_local_projects as projects


def preview():
    stats = dict(
        tasks=1,
        requests=2,
        executions=1,
        coverage=1,
        public=1,
        independent=1,
        executed_after_rejection=1,
        corrected_after_execution=0,
        tokens=600,
        model_ms=5000,
    )
    results = dict(
        status="passed", executions=1, requests=2, errors=["duplicate_ast", None], turn="excluded"
    )
    arms = {name: dict(results) for name in native.study.ARMS}
    baseline = dict(
        stats, executions=0, coverage=0, public=0, independent=0, executed_after_rejection=0
    )
    arms["baseline"].update(status="rejected", executions=0, errors=["unchanged", "unchanged"])
    report = dict(
        totals=dict(baseline=baseline, reliable=stats),
        correct_locations=1,
        tasks={"F01": dict(repo="tests/repo", target="Example.name", arms=arms)},
        observations="excluded",
    )
    upstream = dict(
        totals=dict(baseline=dict(passed=0), reliable=dict(passed=1)),
        tasks={"F01": dict(baseline="no_submission", reliable="passed")},
    )
    return native.dashboard(report, upstream)


def extra():
    value = preview()
    value["summary"]["scoped"] = value["summary"].pop("baseline")
    first = value["rows"][0]["arms"]
    first["scoped"] = first.pop("baseline")
    value["adapted_requests"] = 2
    return value


class NewEvidence(TestCase):
    setUp = projects.LocalProjects.setUp
    send = projects.LocalProjects.send

    def test_confirmation_is_a_separate_authenticated_read_only_resource(self):
        result = extra()
        with patch.object(trial, "collect", return_value=result) as read:
            self.send(token="bad", suffix="/confirmation", status=401)
            self.send({}, suffix="/confirmation", status=405)
            read.assert_not_called()
            self.assertEqual(self.send(suffix="/confirmation"), result)
            read.side_effect = ValueError("private path")
            self.assertEqual(
                self.send(suffix="/confirmation", status=503),
                {"error": {"code": "evidence_unavailable"}},
            )

    def test_guard_read_only_recount_and_no_private_transcripts(self):
        result = preview()
        self.assertNotIn("excluded", json.dumps(result))
        with patch.object(native, "collect", return_value=result) as read:
            self.send(token="bad", suffix="/editing", status=401)
            self.send({}, suffix="/editing", status=405)
            read.assert_not_called()
            self.assertEqual(self.send(suffix="/editing"), result)
            read.side_effect = ValueError("private path")
            self.assertEqual(
                self.send(suffix="/editing", status=503),
                {"error": {"code": "evidence_unavailable"}},
            )

            def cancelled():
                self.queue.credentials.revoke(self.grant.credential_id)
                return result

            read.side_effect = cancelled
            self.send(suffix="/editing", status=401)


class Dashboard(views.StopViews):
    def test_stop_states_evidence_and_explicit_native_approval(self):
        model = extra()
        model["rows"][0]["diagnosis"] = "补充诊断提示"
        view = views.FIXTURE.replace(
            "const job=", "data.scoped_policy=policy;data.reliable_policy=policy; const job="
        ).replace(
            "{el,benchmark,",
            "{el,benchmark,editing:async()=>("
            + json.dumps(preview())
            + "),confirmation:async()=>("
            + json.dumps(model)
            + "),",
        )
        with patch.object(views, "FIXTURE", view):
            super().test_stop_states_evidence_and_explicit_native_approval()

    def exercise(self, page):
        page.get_by_role("button", name="纠错评测", exact=True).click()
        main = page.locator("main")
        self.assertIn("50.00%", main.inner_text())
        self.assertIn("0.00%", main.inner_text())
        self.assertIn("后续成功执行 1 题", main.inner_text())
        page.locator("summary").first.click()
        self.assertIn("Example.name", main.inner_text())
        self.assertIn("上游测试通过", main.inner_text())
        self.assertIn("至少执行 1/1 题", main.inner_text())
        self.assertIn("600 token", main.inner_text())
        self.assertIn("5.0 秒", main.inner_text())
        mode = page.get_by_label("按新版结果筛选")
        for key, shown in (("miss", 0), ("failed", 0), ("retry", 1), ("new", 1), ("all", 1)):
            mode.select_option(key)
            self.assertEqual(main.locator("summary:visible").count(), shown)
            self.assertIn(f"显示 {shown}/1 题", main.inner_text())
            self.assertIn("50.00%", main.inner_text())
        batches = page.get_by_label("选择评测批次")
        batches.select_option("extra")
        page.get_by_text("R5-02 · 补充盲测", exact=True).wait_for()
        headers = main.locator(".project-score strong")
        self.assertEqual(
            headers.all_text_contents(), ["R5-02.1 · 编辑执行率", "R5-02.2 · 编辑执行率"]
        )
        self.assertIn("按需调整了 2 次请求", main.inner_text())
        self.assertEqual(main.locator(".project-alert").count(), 0)
        main.locator("summary").first.click()
        self.assertIn("补充诊断提示", main.inner_text())
        for key, shown in (("new", 0), ("lost", 1), ("failed", 1)):
            mode.select_option(key)
            self.assertEqual(main.locator("summary:visible").count(), shown)
        self.assertTrue(page.evaluate("document.documentElement.scrollWidth<=innerWidth+1"))
        batches.select_option("primary")
        page.get_by_text("R5-02 · 新缺陷盲测", exact=True).wait_for()
        self.assertEqual(
            headers.all_text_contents(), ["R5-01 · 编辑执行率", "R5-02.1 · 编辑执行率"]
        )
        self.assertEqual(mode.input_value(), "all")
        self.assertTrue(page.evaluate("document.documentElement.scrollWidth<=innerWidth+1"))
        self.assertEqual(page.evaluate("posts.length"), 0)
