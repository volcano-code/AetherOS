"""Audit the shared offline and authenticated R5-03 report without a model."""

from pathlib import Path
import json
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch

from aetheros.history import causal_report as report
from scripts import aetheros_causal_report as export
import test_21_views as views
import test_local_projects as projects


def _events():
    diagnose = dict(
        stage="diagnose",
        status="diagnosed",
        error=None,
        executed=False,
        plan=dict(tool="branch", at="A:2", fault="boundary", invariant="model-private"),
    )
    again = dict(
        stage="reconsider",
        status="fallback",
        error="contradicted_goal",
        executed=False,
        plan=dict(tool="data", at="A:4", fault="unresolved"),
    )
    first = dict(
        stage="edit",
        status="failed",
        error="regression",
        executed=True,
        relationship="same",
        observed=[{"value": "private-input"}] * 3,
        feedback=dict(repaired=[1], regressed=[2], failed=[2], counterexample="private-input"),
    )
    last = dict(
        stage="correct",
        status="public_pass",
        error=None,
        executed=True,
        observed=[{"value": "private-next"}] * 3,
        feedback=dict(repaired=[1], regressed=[], failed=[]),
        turn={"response": "model-private"},
    )
    return [diagnose, first, again, last]


def _one(win):
    records, summary, arms, tests = {}, {}, {}, {}
    for name in report.ARMS:
        causal = name == "causal"
        ok = win == causal
        status = "passed" if ok else "hidden_failed"
        upstream = "passed" if ok else "failed"
        rows = _events() if causal else [_events()[-1] | {"stage": "edit"}]
        n = 2 if causal else 1
        records[name] = dict(attempts=rows)
        tests[name] = upstream
        arms[name] = dict(
            status=status,
            public=True,
            edits=n,
            executions=n,
            requests=len(rows),
            tokens=270 * n,
            model_ms=470 * n,
        )
        summary[name] = dict(
            arms[name],
            tasks=1,
            contacted=1,
            passed=int(ok),
            reconsidered=int(causal),
            fallbacks=int(causal),
            coverage=1,
            corrected_public=int(causal),
            corrected_hidden=int(causal and ok),
            completion=42,
            diagnostics=dict(
                requests=2 * int(causal), tokens=128 * int(causal), model_ms=120 * int(causal)
            ),
        )
    task = dict(repo="org/example" if win else "org/other", target="Order.count", arms=arms)
    pair = {
        k: (["F01"] if k == ("causal_only" if win else "comparison_only") else [])
        for k in ("causal_only", "comparison_only", "both", "neither")
    }
    raw = dict(tasks={"F01": task}, totals=summary, paired={"direct": pair, "reliable": pair})
    batch = dict(records={"F01": dict(arms=records)})
    native = dict(tasks={"F01": tests})
    return report._group("primary" if win else "extension", raw, batch, batch, native, native)


def sample():
    cue = dict(kind="changed", choices=["A:2", "A:4"], changed=["A:2"])
    measured = {
        label: dict(
            tasks={"F01": dict(reference=cue)},
            choice={"all": dict(changed=1, first=1, ranked=1), "multiple": dict(changed=1)},
        )
        for label in report.SCOPES
    }
    with (
        patch.object(
            report, "collect", return_value={"primary": _one(True), "extension": _one(False)}
        ),
        patch.object(report.study, "read", return_value=measured),
        patch.object(report, "ALIGNMENT", report.study.fingerprint(measured)),
    ):
        return report.dashboard(include_retry=False)


class Projection(TestCase):
    def test_only_emit_verdicts_by_public_index_against_the_parent(self):
        plan, first, _, last = _events()
        self.assertNotIn("witnesses", report._event(plan))
        self.assertEqual(report._event(first)["witnesses"], ["stable", "fixed", "broken"])
        self.assertEqual(report._event(last)["witnesses"], ["stable", "fixed", "stable"])
        first["feedback"].update(failed=[1], repaired=[], regressed=[])
        self.assertEqual(report._event(first)["witnesses"], ["stable", "still", "stable"])
        self.assertNotIn("private", json.dumps(report._event(first)))

    def test_ambiguous_incomplete_and_out_of_range_verdicts_are_rejected(self):
        for invalid in [
            dict(repaired=[True]),
            dict(repaired=[1, 1]),
            dict(regressed=[0]),
            dict(failed=[1, 2]),
            dict(failed=[2, 3]),
            dict(failed=[-1, 2]),
        ]:
            row = _events()[1]
            row["feedback"].update(invalid)
            with self.assertRaises(ValueError):
                report._event(row)

    def test_different_parent_masks_are_not_comparable(self):
        rows = _events()
        rows[-1]["feedback"]["repaired"] = [0]
        with self.assertRaises(ValueError):
            report._case(dict(status="passed"), rows, "passed")

    def test_fallback_retry_movement_and_two_populations_with_matching_ids(self):
        data = sample()
        self.assertNotIn("private", json.dumps(data))
        m = report.totals(data["groups"], "causal")
        self.assertEqual((m["passed"], m["tasks"], m["diagnostic_calls"]), (1, 2, 4))
        self.assertEqual((m["moved"], m["fallbacks"], m["contradictions"]), (2, 2, 2))
        self.assertEqual((m["retries"], m["corrected_public"], m["corrected_hidden"]), (2, 2, 1))
        self.assertEqual((m["upstream"], m["both_checks"]), (1, 1))
        self.assertEqual(report.totals(data["groups"], "direct")["moved"], 0)

    def test_teaching_examples_have_consistent_paths_and_are_separate_from_evaluation(self):
        data = sample()
        self.assertEqual(len(data["examples"]), 6)
        self.assertEqual(report.totals(data["groups"], "causal")["tasks"], 2)
        for example in data["examples"]:
            available = {
                f"{tag}:{line}"
                for tag, text in example["sources"].items()
                for line in range(1, len(text.splitlines()) + 1)
            }
            self.assertTrue(set(example["detail"]) <= available)
            self.assertTrue(example["rows"][0]["failed"])
            for row in example["rows"]:
                self.assertTrue(set(row["path"]) <= example["detail"].keys())
                self.assertEqual(len(row["path"]), len(row["edges"]))
        start = data["examples"][0]
        terminal = start["detail"][start["start"]]
        self.assertTrue(terminal["origin"])
        self.assertEqual(terminal["exceptions"], ["ZeroDivisionError"])
        self.assertEqual(terminal["sources"], ["A:5"])

    def test_rejection_is_not_a_failed_execution(self):
        bad = dict(stage="edit", executed=False, error="unknown_name", status="rejected")
        values = dict(
            status="passed",
            public=True,
            edits=2,
            executions=1,
            requests=2,
            tokens=600,
            model_ms=3700,
        )
        result = report._case(values, [bad, _events()[-1]], "no_changed_tests")
        self.assertFalse(result["retry"])
        self.assertIn("尚未确认", result["note"])
        with self.assertRaises(ValueError):
            report._event(dict(bad, error="arbitrary input"))
        plan = _events()[0]
        plan["plan"]["at"] = "untrusted label"
        with self.assertRaises(ValueError):
            report._event(plan)

    def test_report_escapes_inline_content_and_rejects_stale_output(self):
        payload = sample()
        payload["groups"]["extension"]["rows"][0]["target"] = (
            "</script><script>window.injected=1</script>"
        )
        with (
            TemporaryDirectory() as temp,
            patch.object(report, "dashboard", return_value=payload),
            patch("builtins.print"),
        ):
            folder = Path(temp)
            export.build(folder, check=False)
            html = (folder / "report.html").read_text()
            self.assertEqual(html.lower().count("</script>"), 1)
            self.assertIn("default-src 'none'", html)
            self.assertNotIn("model-private", html)
            self.assertIn("主组 F01", (folder / "cases.md").read_text())
            export.build(folder, check=True)
            (folder / "cases.md").write_text("changed")
            with self.assertRaisesRegex(ValueError, "stale report"):
                export.build(folder, check=True)

    def test_no_report_is_loaded_until_both_batches_verify(self):
        with (
            patch.object(report.study, "inputs", return_value=(1, 2, 3)),
            patch.object(report.study, "read", return_value={}),
            patch.object(report.score, "verify", side_effect=[None, ValueError("bad seal")]),
            patch.object(report, "_read") as project,
        ):
            with self.assertRaisesRegex(ValueError, "bad seal"):
                report.collect()
            project.assert_not_called()


class EvidenceEndpoint(TestCase):
    setUp = projects.LocalProjects.setUp
    send = projects.LocalProjects.send

    def test_login_read_only_generic_error_and_recheck(self):
        result = sample()
        with patch.object(report, "dashboard", return_value=result) as read:
            self.send(token="bad", suffix="/causal", status=401)
            self.send({}, suffix="/causal", status=405)
            read.assert_not_called()
            self.assertEqual(self.send(suffix="/causal"), result)
            read.side_effect = ValueError("private-input")
            self.assertEqual(
                self.send(suffix="/causal", status=503), {"error": {"code": "evidence_unavailable"}}
            )

            def cancelled():
                self.queue.credentials.revoke(self.grant.credential_id)
                return result

            read.side_effect = cancelled
            self.send(suffix="/causal", status=401)


class Panel(views.StopViews):
    def test_stop_states_evidence_and_explicit_native_approval(self):
        code = views.FIXTURE.replace("const job=", "data.causal_policy=policy;const job=").replace(
            "{el,benchmark,",
            "{el,benchmark,causal:async()=>target=>mountCausal(target,"
            + json.dumps(sample())
            + "),",
        )
        with patch.object(views, "FIXTURE", code):
            super().test_stop_states_evidence_and_explicit_native_approval()

    def exercise(self, page):
        page.set_default_timeout(10000)
        page.add_style_tag(path=str(export.STATIC / "causal.css"))
        page.add_script_tag(
            content=(export.STATIC / "causal.js").read_text().replace("export function", "function")
        )
        page.get_by_role("button", name="根因评测", exact=True).click()
        main = page.locator("main")
        self.assertIn("1/2 · 50.0%", main.inner_text())
        self.assertIn("2 次复查换了位置", main.inner_text())
        self.assertEqual(page.locator(".cr-row").count(), 2)
        page.get_by_role("button", name="查看仅诊断通过的任务").click()
        self.assertEqual(page.locator(".cr-row").count(), 1)
        page.get_by_label("筛选任务").select_option("recovered")
        page.locator(".cr-row summary").click()
        self.assertIn("上游测试通过", main.inner_text())
        self.assertIn("期望类型矛盾", main.inner_text())
        self.assertIn("上游改动原位置 A:2", main.inner_text())
        verdicts = page.locator(".cr-trace").first.locator(".cr-witnesses")
        self.assertEqual(verdicts.count(), 2)
        self.assertIn("3 新增失败", verdicts.first.inner_text())
        self.assertIn("3 保持通过", verdicts.last.inner_text())
        self.assertIn("2 已修好", verdicts.first.inner_text())
        self.assertTrue(page.evaluate("document.documentElement.scrollWidth<=innerWidth+1"))
        page.get_by_label("筛选任务").select_option("broken")
        self.assertEqual(page.locator(".cr-row").count(), 2)
        page.get_by_label("筛选任务").select_option("recovered")
        page.get_by_label("任务范围").select_option("extension")
        self.assertEqual(page.locator(".cr-row").count(), 0)
        self.assertIn("净变化 -1 题", main.inner_text())
        page.get_by_label("对照策略").select_option("reliable")
        page.get_by_label("筛选任务").select_option("comparison_only")
        self.assertIn("org/other", main.inner_text())
        page.get_by_label("搜索任务").fill("Example")
        self.assertEqual(page.locator(".cr-row").count(), 0)
        page.get_by_label("搜索任务").fill("f01")
        self.assertEqual(page.locator(".cr-row").count(), 1)
        # The standalone export must run with its own CSP and without requests.
        payload = sample()
        payload["groups"]["primary"]["rows"][0]["target"] = (
            "</script><script>window.injected=1</script>"
        )
        with TemporaryDirectory() as temp:
            path = Path(temp) / "report.html"
            path.write_text(export.render(payload))
            traffic = []
            page.on("request", lambda req: traffic.append(req.url))
            page.goto(path.as_uri())
            self.assertFalse(page.evaluate("Boolean(window.injected)"))
            self.assertEqual(page.locator(".cr-row").count(), 2)
            page.locator(".cr-demo summary").click()
            walk = page.locator(".cr-demo")
            self.assertIn("ZeroDivisionError", walk.inner_text())
            self.assertEqual(walk.locator(".cr-here span").inner_text(), "A:9")
            self.assertTrue(walk.get_by_role("button", name="下一步").is_disabled())
            walk.get_by_role("button", name="上一步").click()
            self.assertEqual(walk.locator(".cr-here span").inner_text(), "A:5")
            walk.get_by_role("button", name="下一步").click()
            self.assertIn("失败路径的定义", walk.inner_text())
            for key, line in (
                ("match", "A:3"),
                ("loop", "A:7"),
                ("generator", "A:6"),
                ("helper", "B:2"),
                ("recursion", "A:4"),
            ):
                walk.get_by_label("选择场景").select_option(key)
                self.assertEqual(walk.locator(".cr-here span").inner_text(), line)
                self.assertTrue(walk.locator(".cr-bad").count())
                walk.get_by_label("选择输入").select_option("1")
                self.assertEqual(walk.locator(".cr-bad").count(), 0)
                self.assertNotIn("undefined", walk.inner_text())
                self.assertTrue(page.evaluate("document.documentElement.scrollWidth<=innerWidth+1"))
            self.assertIn("递归省略", walk.inner_text())
            self.assertIn("keep", walk.inner_text())
            self.assertEqual(traffic, [path.as_uri()])
            self.assertTrue(page.evaluate("document.documentElement.scrollWidth<=innerWidth+1"))
