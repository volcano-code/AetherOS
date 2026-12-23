"""Synthetic paired observations. No repository, model or recorded run is read."""
from collections import Counter
from contextlib import redirect_stderr
from io import StringIO
import json
import os
from pathlib import Path
import re
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

from aetheros import history
from scripts import aetheros_eleven_html as viewer


def public(ok):
    return dict(matched=3 if ok else 2, total=3, examples=[
        dict(input="zero", expected="0", actual="0" if ok else "null", passed=ok),
        dict(input="one", actual="1", expected="1", passed=True),
        dict(input="two", actual="2", expected="2", passed=True)])


def observation(task, arm, choice):
    passed = choice in viewer.ui.SOURCES
    source = choice if passed else "edit" if choice == "independent_failed" else None
    events, attempts = [], []
    origins = {"correct": ["edit", "correct"], "operator": ["edit", "correct", "operator"],
               "off_scope": []}.get(choice, ["edit"])
    reason = "off_scope"
    for i, origin in enumerate(origins, 1):
        change = dict(at=10, end=11, new="return 0" if source == origin else "return None")
        if origin == "operator":
            operation = dict(rule="boundary", changes=[change])
        else:
            operation = [change]
            answer = dict(cause="The zero case was missing.", changes=[change])
            if origin == "correct":
                answer["bad_row"] = 1
            events.append(dict(stage=origin, turn=dict(finish="stop", response=json.dumps(answer))))
        accepted = origin == source
        events.append(dict(stage="probe", public=public(accepted)))
        reason = "public_pass" if accepted else "no_effect"
        attempts.append(dict(origin=origin, operation=operation, probe=i, reason=reason))
    model = 90 if arm == "q8" else 210
    record = dict(case=task["key"], arm=arm, events=events, elapsed_ms=model + 55,
                  decision=dict(attempts=attempts, reason=reason))
    stats = dict(case=task["key"], arm=arm, repository=task["repository"], selected="Count.number",
                 used_trace=bool(origins), located=bool(origins), status="passed" if passed else choice,
                 reason=reason, executed_feedback=len(origins) > 1, source=source, public_runs=len(origins),
                 model_calls=min(2, len(origins)), mcp_calls=1, prompt_tokens=model, completion_tokens=10,
                 total_tokens=model + 10, tracing_ms=22, generation_ms=model + 55, public_ms=17,
                 model_ms=model, grade_ms=3 if source else 0)
    scores = [dict(matched=4, total=4), dict(matched=5 if passed else 4, total=5)]
    grade = dict(after=scores, clean=scores if passed else []) if source else None
    return record, stats, grade


def fixture():
    plan = dict(tasks=[], controls={})
    frozen = dict(rows=[], extra="/home/local/unpublished.json")
    report = dict(rows=[], grades=[], summary=dict(paired=dict(both=1, q8_only=1, r32_only=3, neither=5)))
    choices = {
        "q8": ["edit", "correct", "independent_failed", "public_failed", "off_scope"],
        "r32": ["operator", "independent_failed", "edit", "correct", "edit"],
    }
    for i, key in enumerate(viewer.CASES):
        task = dict(key=key, repository="lab/Core" if i < 4 else "lab/Extra", issue=f"Example number {i}")
        plan["tasks"].append(task)
        plan["controls"][key] = dict(public=dict(parent=public(False)), hidden="private-observations")
        for arm in (["r32", "q8"] if i % 2 else ["q8", "r32"]):
            choice = choices[arm][i] if i < 5 else "public_failed"
            record, stats, grade = observation(task, arm, choice)
            frozen["rows"].append(record)
            report["rows"].append(stats)
            report["grades"].append(grade)
    for arm in viewer.MODELS:
        rows = [r for r in report["rows"] if r["arm"] == arm]
        wins = [r for r in rows if r["status"] == "passed"]
        sources = Counter(r["source"] for r in wins)
        cost = {k: sum(r[k] for r in rows) for k in ("model_calls", "public_runs", "prompt_tokens",
                "completion_tokens", "total_tokens", "tracing_ms", "model_ms", "generation_ms",
                "public_ms", "grade_ms")}
        report["summary"][arm] = dict(tasks=10, passed=len(wins), target_met=len(wins) >= 4,
                                      by_source=dict(sources), model_only=len(wins) - sources["operator"],
                                      traced=sum(r["used_trace"] for r in rows), paid_calls=0,
                                      located=sum(r["located"] for r in rows),
                                      executed=sum(bool(r["public_runs"]) for r in rows),
                                      executed_feedback=sum(r["executed_feedback"] for r in rows),
                                      recovered_after_execution=sum(r["executed_feedback"] for r in wins),
                                      graded=sum(bool(r["source"]) for r in rows), **cost)
    return plan, frozen, report


class ElevenHTMLTests(unittest.TestCase):
    def setUp(self):
        self.destination = Path(self.enterContext(TemporaryDirectory())) / "双模型 评测.html"
        self.archive = fixture()
        self.checked = Mock(return_value=self.archive)
        self.enterContext(patch.object(history, "eleven_recount", SimpleNamespace(checked=self.checked), create=True))

    def export(self):
        viewer.main(["--output", str(self.destination)])
        self.checked.assert_called_once_with()
        return self.destination.read_text(encoding="utf-8")

    def test_arm_scores_sources_and_feedback_stay_separate(self):
        page = self.export()
        self.assertEqual(page, viewer.render(*self.archive))
        self.assertEqual(page.count('<article id="V'), 10)
        self.assertEqual(page.count('<section class="arm"'), 20)
        for item in ("未达到目标 4 / 10", "已达到目标 4 / 10", "仅模型通过 2/10", "仅模型通过 3/10，未达 40%",
                     "规则辅助 <b>1</b>", "仅 DeepSeek 通过<b>3</b>", "<td>1,000</td><td>2,200</td>",
                     "公开样例 2/3", "引用上次执行的失败样例 1", "L10–11", "return 0",
                     "boundary", "0.090 秒", "0.210 秒", "未进入独立判题"):
            self.assertIn(item, page)
        self.assertNotIn("6 / 20", page)
        pair = page.split('<article id="V02"', 1)[1].split("</article>", 1)[0]
        _, q8, r32 = pair.split('<section class="arm"')
        self.assertIn("模型纠错 · 通过", q8)
        self.assertIn("5/5", q8)
        self.assertIn("独立判题失败", r32)
        self.assertIn("4/5", r32)
        self.assertNotIn("5/5", r32)
        self.assertIn("未执行", r32)

    def test_mismatched_incomplete_or_miscounted_pairs_fail_closed(self):
        for change in ("missing", "duplicate", "reversed", "score", "paired"):
            with self.subTest(change):
                plan, frozen, report = fixture()
                if change == "missing":
                    for group in (frozen["rows"], report["rows"], report["grades"]):
                        group.pop()
                elif change == "duplicate":
                    for group in (frozen["rows"], report["rows"], report["grades"]):
                        group[1] = group[0]
                elif change == "reversed":
                    report["rows"].reverse()
                elif change == "score":
                    report["summary"]["q8"]["passed"] += 1
                else:
                    report["summary"]["paired"]["both"] += 1
                with self.assertRaises(ValueError):
                    viewer.render(plan, frozen, report)

    def test_no_overwrite_or_output_when_verification_fails(self):
        self.destination.write_bytes(b"original")
        with self.assertRaises(SystemExit), redirect_stderr(StringIO()):
            viewer.main(["--output", str(self.destination)])
        self.assertEqual(self.destination.read_bytes(), b"original")
        self.destination.unlink()
        self.checked.side_effect = ValueError("bad archive")
        with self.assertRaises(SystemExit), redirect_stderr(StringIO()):
            viewer.main(["--output", str(self.destination)])
        self.assertFalse(self.destination.exists())

    def test_escaped_public_fields_no_secrets_or_external_assets(self):
        plan, frozen, _ = self.archive
        markup = '</script><img src="external"><script>window.injected=true</script>'
        plan["tasks"][0]["issue"] = markup
        row = frozen["rows"][0]
        row["decision"]["attempts"][0]["operation"][0]["new"] = "use /home/private/test"
        row["events"][0]["turn"]["response"] = json.dumps(dict(cause="api_key=private-value"))
        page = self.export()
        for fragment in (markup, "/home/", "private-value", "private-observations", "unpublished",
                         "fetch(", "innerHTML", "http://", "https://"):
            self.assertNotIn(fragment, page)
        self.assertIn("&lt;/script&gt;", page)
        self.assertIn("connect-src 'none'", page)
        for name in ("style", "script"):
            source, = re.findall(f"<{name}>(.*?)</{name}>", page, flags=re.S)
            self.assertIn(viewer.ui.pin(source), page)

    @unittest.skipUnless(os.environ.get("AETHEROS_TEST_CHROMIUM"), "optional offline Chromium")
    def test_offline_pair_and_text_filters_keep_arm_scores(self):
        from playwright.sync_api import sync_playwright
        self.export()
        with sync_playwright() as pw:
            browser = pw.chromium.launch(
                executable_path=os.environ["AETHEROS_TEST_CHROMIUM"],
                args=["--disable-background-networking", "--disable-sync", "--host-resolver-rules=MAP * ~NOTFOUND"])
            try:
                page = browser.new_page(offline=True, service_workers="block")
                page.set_default_timeout(4000)
                url = self.destination.as_uri()
                errors = []
                page.on("pageerror", lambda error: errors.append(str(error)))
                page.on("request", lambda request: errors.append(request.url) if request.url != url else None)
                page.goto(url)
                page.click(".totals summary")
                for width in (1280, 1021, 760, 320):
                    page.set_viewport_size({"width": width, "height": 840})
                    page.click("#reset")
                    page.fill("#search", "count.number")
                    page.select_option("#pair", "r32_only")
                    self.assertEqual(page.locator(".select:visible").count(), 3)
                    page.select_option("#repo", "lab/Core")
                    page.select_option("#source", "correct")
                    self.assertEqual(page.locator(".select:visible").count(), 1)
                    page.click(".select:visible")
                    self.assertTrue(page.locator("#V04").is_visible())
                    self.assertEqual(page.locator(".arm:visible").count(), 2)
                    self.assertTrue(page.evaluate("document.documentElement.scrollWidth <= innerWidth"))
                    page.fill("#search", "V01")
                    self.assertTrue(page.locator("#empty").is_visible())
                    self.assertEqual(page.locator(".rate strong").all_inner_texts(), ["2 / 10", "4 / 10"])
                self.assertFalse(errors)
            finally:
                browser.close()
