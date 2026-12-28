"""The offline report must be generated from the sealed receipts and work without scripts."""

import os
import unittest
from scripts import aetheros_atomic_report as report


class EvidencePage(unittest.TestCase):
    def test_freshness(self):
        page = report.render()
        self.assertEqual(page, (report.score.EV / "report.html").read_text())
        self.assertEqual(page.count("<details "), 24)
        self.assertNotIn("<script", page)

    @unittest.skipUnless(os.environ.get("AETHEROS_TEST_CHROMIUM"), "no local browser")
    def test_keyboard_filters(self):
        from playwright.sync_api import sync_playwright

        with sync_playwright() as pw:
            browser = pw.chromium.launch(
                executable_path=os.environ["AETHEROS_TEST_CHROMIUM"],
                args=["--disable-background-networking", "--disable-sync"],
            )
            try:
                for width in (360, 1440):
                    page = browser.new_page(
                        offline=True,
                        java_script_enabled=False,
                        viewport=dict(width=width, height=920),
                    )
                    page.set_content((report.score.EV / "report.html").read_text())
                    self.assertEqual(page.locator("details:visible").count(), 24)
                    page.locator("#blocked").check()
                    self.assertEqual(page.locator("details:visible").count(), 4)
                    page.locator("#missing").check()
                    self.assertEqual(page.locator("details:visible").count(), 4)
                    page.locator("#all").check()
                    page.locator("summary").first.click()
                    self.assertTrue(page.locator("details[open] pre").first.is_visible())
                    self.assertTrue(
                        page.evaluate("document.documentElement.scrollWidth<=innerWidth+1")
                    )
                    page.close()
            finally:
                browser.close()
