"""Synthetic offline rendering. Never require model weights, a checkout or recorded runs."""
from base64 import b64encode
from collections import Counter
from contextlib import redirect_stderr
from hashlib import sha256
from io import StringIO
import json
import os
from pathlib import Path
import re
import sys
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

from aetheros import history
from scripts import aetheros_ten_html as viewer

UNTRUSTED = '</script><img src="remote"><script>window.injected=true</script>'


def observation(good):
    return dict(matched=2 if good else 1, total=2, examples=[
        dict(input="0", expected="zero", actual="zero" if good else "none", passed=good),
        dict(input="3", expected="three", actual="three", passed=True)])


def fixture(transfer=False):
    prefix = "U" if transfer else "T"
    schedule = [f"{prefix}{i:02}" for i in range(1, 11)]
    catalog = dict(schedule=schedule, tasks=[], controls={})
    frozen = dict(generation_ms=1700, rows=[], private="/home/example/private/never.html")
    report = dict(rows=[], grades=[])
    results = ("edit", "correct", "operator", "edit", "independent_failed", "invalid", "off_scope",
               "public_failed", "stopped", "invalid")
    for i, (key, result) in enumerate(zip(schedule, results, strict=True)):
        repo = "demo/Cloud" if i < 6 else "sample/Engine"
        issue = UNTRUSTED if i == 1 else "Preserve the difference between a missing input and a zero."
        catalog["tasks"].append(dict(key=key, repository=repo, issue=issue))
        catalog["controls"][key] = dict(public=dict(parent=observation(False)), private="never-export")
        passed = result in viewer.SOURCES
        source = result if passed else "edit" if result == "independent_failed" else None
        events, attempts = [], []
        origins = {"correct": ["edit", "correct"], "operator": ["edit", "correct", "operator"],
                   "off_scope": [], "stopped": []}.get(result, ["edit"])
        for j, origin in enumerate(origins, 1):
            accepted = source == origin
            why = "public_pass" if accepted else "compile_error" if result == "invalid" else "no_effect"
            change = dict(at="16", end="16", new="return str(value)")
            if origin != "operator":
                answer = dict(cause="The zero was dropped.", changes=[change])
                if j > 1:
                    answer["bad_row"] = "1"
                if i == 5:
                    answer["cause"] = "Trace in /home/example/private/never.html"
                events.append(dict(stage=origin, turn=dict(response=json.dumps(answer), finish="stop")))
            if why != "compile_error":
                events.append(dict(stage="probe", public=observation(accepted)))
            op = dict(rule="comparison", changes=[change]) if origin == "operator" else [change]
            attempts.append(dict(origin=origin, reason=why, operation=op if why != "compile_error" else None,
                                 probe=j if why != "compile_error" else None))
        reason = attempts[-1]["reason"] if attempts else "abstained" if result == "stopped" else result
        decision = dict(attempts=attempts, reason=reason)
        frozen["rows"].append(dict(case=key, decision=decision, events=events))
        report["rows"].append(dict(case=key, repository=repo, selected="Counter.to_text" if i != 9 else None,
                                   status="passed" if passed else result, source=source, reason=reason,
                                   located=i not in (6, 9), model_calls=len(origins)+1, mcp_calls=2,
                                   public_runs=sum(e["stage"] == "probe" for e in events),
                                   total_tokens=815, prompt_tokens=795, completion_tokens=20,
                                   encoding_ms=40, model_ms=77, generation_ms=150, public_ms=31, grade_ms=44))
        scores = [dict(matched=4, total=4), dict(matched=5 if passed else 4, total=5)]
        report["grades"].append(dict(after=scores, clean=scores if passed else []) if source else None)
    hits = Counter(r["source"] for r in report["rows"] if r["status"] == "passed")
    report["summary"] = dict(tasks=10, passed=hits.total(), target_met=True, by_source=dict(hits),
                             model_only=3, located=8, executed=6, graded=5, executed_feedback=2,
                             recovered_after_execution=2, model_calls=22, total_tokens=8150, prompt_tokens=7950,
                             completion_tokens=200, encoding_ms=400, grade_ms=440, paid_calls=0)
    if transfer:
        report["summary"].update(traced=7, tracing_ms=550, encoding_ms=0)
        for index, stats in enumerate(report["rows"]):
            stats.update(used_trace=index < 7, tracing_ms=55, encoding_ms=0)
    else:
        frozen["rows"][8].update(pending=dict(stage="edit", input_sha256="never-export"),
                                  decision=dict(status="interrupted", reason="driver_exit_143", attempts=[]))
        report["rows"][8].update(status="interrupted", reason="driver_exit_143", generation_ms=77)
        report["summary"].update(usage_is_lower_bound=True, pending_requests=1, generation_ms=1427)
        frozen["generation_ms"] = 1427
    return catalog, dict(schedule=schedule), frozen, report


class TenHTMLTests(unittest.TestCase):
    def setUp(self):
        self.archive = fixture()
        self.destination = Path(self.enterContext(TemporaryDirectory())) / "离线 十题.html"
        self.checked = Mock(return_value=self.archive)
        self.enterContext(patch.object(history, "ten_recount", SimpleNamespace(checked=self.checked), create=True))

    def export(self):
        viewer.main(["--output", str(self.destination)])
        self.checked.assert_called_once_with()
        return self.destination.read_text(encoding="utf-8")

    def test_summary_and_grade_boundaries(self):
        page = self.export()
        self.assertEqual(page, viewer.render(*self.archive))
        self.assertEqual(page.count('<button class="select"'), 10)
        self.assertIn("已达到目标 4 / 10", page)
        self.assertIn("仅模型通过 3/10", page)
        self.assertIn("模型首编 <b>2</b>", page)
        self.assertIn("模型纠错 <b>1</b>", page)
        self.assertIn("规则辅助 <b>1</b>", page)
        self.assertIn("≥ 8,150 Token", page)
        self.assertIn("0.077 秒", page)
        self.assertIn("引用上次执行的失败样例 1", page)
        self.assertIn("代码无法编译", page)
        failure = page.split('<article id="T05"', 1)[1].split("</article>", 1)[0]
        self.assertIn("独立判题失败", failure)
        self.assertIn("4/5", failure)
        self.assertIn("未执行", failure)
        self.assertNotIn("5/5", failure)

    def test_interrupted_edit_is_unresolved_and_included_in_denominator(self):
        page = self.export()
        self.assertIn("T09 运行中断，仍计入 10 题分母", page)
        self.assertIn("1 次编辑请求无回执", page)
        self.assertIn("累计生成耗时 ≥ 1.427 秒", page)
        self.assertIn('data-result="interrupted"', page)
        interrupted = page.split('<article id="T09"', 1)[1].split("</article>", 1)[0]
        for notice in ("模型首编请求已发出，未收到回执", "≥ 815 Token", "≥ 0.077 秒",
                       "未进入独立判题", "运行进程退出（143）"):
            self.assertIn(notice, interrupted)
        self.archive[3]["summary"]["usage_is_lower_bound"] = False
        with self.assertRaises(ValueError):
            viewer.render(*self.archive)
        self.archive[3]["summary"]["usage_is_lower_bound"] = True
        del self.archive[2]["rows"][8]["pending"]
        with self.assertRaises(ValueError):
            viewer.render(*self.archive)

    def test_transfer_has_separate_export_and_checks_trace_counts(self):
        archive = fixture(transfer=True)
        check = Mock(return_value=archive)
        with patch.dict(sys.modules, {"aetheros.history.path_recount": SimpleNamespace(checked=check)}):
            viewer.main(["--transfer", "--output", str(self.destination)])
        check.assert_called_once_with()
        self.checked.assert_not_called()
        page = self.destination.read_text(encoding="utf-8")
        self.assertEqual(viewer.render(*archive, transfer=True), page)
        self.assertEqual(page.count('<article id="U'), 10)
        for fragment in ("补充批单独计分", "与主批成绩不可合并", "7/10 题使用轨迹辅助定位",
                         "最多两轮模型编辑", "16 个算子备选", "父版轨迹采集 0.550 秒",
                         "定位采用静态检索", "定位采用公开父版执行轨迹与静态检索"):
            self.assertIn(fragment, page)
        for fragment in ("T09", "≥", "检索编码", "无回执"):
            self.assertNotIn(fragment, page)
        with self.assertRaises(ValueError):
            viewer.render(*archive)
        with self.assertRaises(ValueError):
            viewer.render(*self.archive, transfer=True)
        archive[3]["rows"][0]["used_trace"] = False
        with self.assertRaises(ValueError):
            viewer.render(*archive, transfer=True)

    def test_fail_closed_on_drift_and_preexisting_destination(self):
        self.destination.write_text("preserve", encoding="utf-8")
        with redirect_stderr(StringIO()), self.assertRaises(SystemExit):
            viewer.main(["--output", str(self.destination)])
        self.assertEqual(self.destination.read_text(encoding="utf-8"), "preserve")
        self.destination.unlink()
        self.checked.side_effect = ValueError("unverified data")
        with redirect_stderr(StringIO()), self.assertRaises(SystemExit):
            viewer.main(["--output", str(self.destination)])
        self.assertFalse(self.destination.exists())
        self.archive[3]["summary"]["model_only"] += 1
        with self.assertRaises(ValueError):
            viewer.render(*self.archive)
        self.archive[3]["summary"]["model_only"] -= 1
        self.archive[2]["rows"].reverse()
        with self.assertRaises(ValueError):
            viewer.render(*self.archive)

    def test_no_raw_transcripts_external_dependencies_or_injected_markup(self):
        page = self.export()
        for fragment in ("/home/", "never-export", "never.html", UNTRUSTED, "innerHTML", "fetch(", "/api/"):
            self.assertNotIn(fragment, page)
        self.assertIn("&lt;/script&gt;", page)
        self.assertNotRegex(page, r"<(?:script|img|link)\b[^>]*\s(?:src|href)=")
        self.assertIn("connect-src 'none'", page)
        for block in ("style", "script"):
            code, = re.findall(rf"<{block}>(.*?)</{block}>", page, flags=re.S)
            self.assertIn("'sha256-" + b64encode(sha256(code.encode()).digest()).decode() + "'", page)

    @unittest.skipUnless(os.environ.get("AETHEROS_TEST_CHROMIUM"), "optional offline Chromium")
    def test_filter_combinations_are_local_and_do_not_change_scores(self):
        from playwright.sync_api import sync_playwright
        self.export()
        with sync_playwright() as pw:
            browser = pw.chromium.launch(
                executable_path=os.environ["AETHEROS_TEST_CHROMIUM"],
                args=["--disable-background-networking", "--disable-sync", "--host-resolver-rules=MAP * ~NOTFOUND"])
            try:
                page = browser.new_page(offline=True, service_workers="block")
                page.set_default_timeout(4000)
                errors = []
                url = self.destination.as_uri()
                page.on("pageerror", lambda error: errors.append(str(error)))
                page.on("request", lambda request: errors.append(request.url) if request.url != url else None)
                page.goto(url)
                for width in (1280, 861, 760, 320):
                    page.set_viewport_size({"width": width, "height": 840})
                    page.click("#reset")
                    page.select_option("#result", "interrupted")
                    self.assertEqual(page.locator(".select:visible").count(), 1)
                    self.assertTrue(page.locator("#T09").is_visible())
                    page.select_option("#result", "passed")
                    self.assertEqual(page.locator(".select:visible").count(), 4)
                    page.select_option("#result", "correct")
                    self.assertTrue(page.locator("#T02").is_visible())
                    self.assertFalse(page.evaluate("Boolean(window.injected)"))
                    page.select_option("#repo", "sample/Engine")
                    self.assertTrue(page.locator("#empty").is_visible())
                    self.assertEqual(page.locator("article:visible").count(), 0)
                    page.select_option("#result", "failed")
                    self.assertEqual(page.locator(".select:visible").count(), 4)
                    page.locator(".select:visible").nth(1).click()
                    self.assertTrue(page.locator("#T08").is_visible())
                    self.assertEqual(page.locator(".rate strong").inner_text(), "4 / 10")
                    self.assertTrue(page.evaluate("document.documentElement.scrollWidth <= innerWidth"))
                self.assertFalse(errors)
            finally:
                browser.close()
