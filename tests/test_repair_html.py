"""Synthetic offline export checks. Set AETHEROS_TEST_CHROMIUM for the file:// browser test."""

from base64 import b64encode
from contextlib import redirect_stderr
from copy import deepcopy
from hashlib import sha256
from io import StringIO
import json
import os
from pathlib import Path
import re
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from aetheros.workbench import repair_runs
from scripts import aetheros_repair_html as exporter
from test_repair_runs_web import sample


ATTACK = '</script><img src="x" onerror="window.injected=true"><script>window.injected=true</script>'


class RepairHTMLTests(unittest.TestCase):
    def setUp(self):
        data = sample()
        first = data["cases"][0]
        second = deepcopy(first)
        second.update(key="Q2", title="浮点舍入", repo="example/rounding", issue=ATTACK)
        second["runs"][1].update(selected="round_total", status="invalid", after=[], clean=[])
        data["cases"].append(second)
        data["review"] = {
            "Q1": [dict(label="独立复验", text="开发样本一", note="private-field")],
            "Q2": [dict(label="隔离执行", text="开发样本二", code=ATTACK)],
        }
        data["synthetic"] = [dict(label="替代方案", text="合成样本", code="+return 0")]
        raw = json.dumps(data).encode()
        self.read = self.enterContext(patch.object(repair_runs, "_read", return_value=raw))
        self.enterContext(patch.object(repair_runs, "DATA_SHA256", sha256(raw).hexdigest()))
        self.path = Path(self.enterContext(TemporaryDirectory())) / "离线 回放.html"

    def export(self):
        exporter.main(["--output", str(self.path)])
        return self.path.read_text(encoding="utf-8")

    def test_single_file_uses_pinned_public_projection_and_no_service_actions(self):
        page = self.export()
        self.assertEqual(page, exporter.render())
        self.assertNotIn("private-field", page)
        self.assertNotIn(ATTACK, page)
        self.assertNotRegex(page, r"<(?:script|img|link)\b[^>]*\s(?:src|href)=")
        self.assertNotIn("<form", page)
        self.assertIn("python3 docs/evidence/r4-09/recount.py", page)
        self.assertIn("connect-src 'none'", page)
        raw = page.split('id="replay-data" type="application/json">')[1].split("</script>")[0]
        self.assertEqual(json.loads(raw), repair_runs.replay())
        self.assertNotIn("<", raw)
        script = re.search(r"<script>(.*?)</script>", page, re.S)[1]
        for name in ("fetch(", "requestLive", "recount(", "confirm(", "innerHTML", "/api/"):
            self.assertNotIn(name, script)
        for source in (script, re.search(r"<style>(.*?)</style>", page, re.S)[1]):
            digest = b64encode(sha256(source.encode()).digest()).decode()
            self.assertIn("'sha256-" + digest + "'", page)

    def test_invalid_source_or_existing_destination_fails_without_overwriting(self):
        valid = self.read.return_value
        self.read.return_value = valid + b" "
        with self.assertRaises(SystemExit), redirect_stderr(StringIO()):
            self.export()
        self.assertFalse(self.path.exists())
        self.read.return_value = valid
        self.path.write_bytes(b"existing")
        with self.assertRaises(SystemExit), redirect_stderr(StringIO()):
            self.export()
        self.assertEqual(self.path.read_bytes(), b"existing")

    def test_unexpected_display_boundaries_fail_closed(self):
        with patch.object(exporter, "_asset", return_value="function unknown() {}"):
            with self.assertRaises(SystemExit), redirect_stderr(StringIO()):
                self.export()
        self.assertFalse(self.path.exists())

    @unittest.skipUnless(os.environ.get("AETHEROS_TEST_CHROMIUM"), "optional offline Chromium")
    def test_file_replay_filters_are_local_and_do_not_change_scores(self):
        from playwright.sync_api import sync_playwright

        self.export()
        url = self.path.as_uri()
        with sync_playwright() as playwright:
            browser = playwright.chromium.launch(
                executable_path=os.environ["AETHEROS_TEST_CHROMIUM"],
                args=["--disable-background-networking", "--disable-sync",
                      "--host-resolver-rules=MAP * ~NOTFOUND"],
            )
            self.enter_browser(browser, url)
            browser.close()

    def enter_browser(self, browser, url):
        context = browser.new_context(offline=True, service_workers="block", locale="zh-CN")
        failures = []
        page = context.new_page()
        page.on("pageerror", lambda error: failures.append(str(error)))
        page.on("request", lambda req: failures.append(req.url) if req.url != url else None)
        page.set_default_timeout(4000)
        page.goto(url)
        page.wait_for_selector(".repair-case")
        forbidden = "#recount-repair-runs, .repair-live, #login-form, #repair-runs img, #repair-runs script"
        self.assertEqual(page.locator(forbidden).count(), 0)
        self.assertEqual(page.locator(".repair-totals strong").all_text_contents(), ["0 / 2", "1 / 2"])
        page.click("#offline-note summary")
        self.assertTrue(page.locator("#offline-note code").is_visible())
        for width in (1400, 390, 320):
            page.set_viewport_size({"width": width, "height": 860})
            page.locator(".repair-case").first.click()
            page.click(".repair-issue button")
            self.assertEqual(page.locator(".repair-stage .diff .add").inner_text(), "+return a+b")
            self.assertIn("开发样本一", page.locator(".repair-review").inner_text())
            page.fill("#case-filter", "ROUND_total")
            self.assertEqual(page.locator(".repair-case:visible").count(), 1)
            self.assertIn("开发样本二", page.locator(".repair-review").inner_text())
            self.assertEqual(page.locator(".repair-issue p").inner_text(), ATTACK)
            self.assertEqual(page.locator(forbidden).count(), 0)
            self.assertFalse(page.evaluate("Boolean(window.injected)"))
            self.assertTrue(page.evaluate("document.documentElement.scrollWidth <= innerWidth"))
            page.select_option("#repo-filter", "example/arithmetic")
            self.assertTrue(page.locator("#no-matches").is_visible())
            self.assertTrue(page.locator(".repair-detail").is_hidden())
            self.assertIn("合成样本", page.locator(".repair-synthetic").inner_text())
            page.fill("#case-filter", "")
            self.assertIn("开发样本一", page.locator(".repair-review").inner_text())
            page.click("#clear-filters")
            self.assertEqual(page.locator(".repair-case:visible").count(), 2)
            self.assertEqual(page.locator(".repair-totals strong").all_text_contents(), ["0 / 2", "1 / 2"])
        self.assertFalse(failures, failures)
        context.close()
