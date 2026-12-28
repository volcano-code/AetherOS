"""An R5 proposal has no test authority and uses a contracted native repository."""

from unittest.mock import patch
import test_21_views as base
from test_22_views import views
from test_23_views import SETUP


class AtomicView(base.StopViews):
    def test_stop_states_evidence_and_explicit_native_approval(self):
        extra = (
            SETUP
            + """
            data.delivery_policy={...policy,version:"R4-23.6"};
            data.atomic_policy={...policy,version:"R5-01.1"};
        """
        )
        with patch.object(base, "FIXTURE", views("stage-a1", extra)):
            super().test_stop_states_evidence_and_explicit_native_approval()

    def exercise(self, page):
        mode = page.locator("#project-mode")
        self.assertEqual(mode.input_value(), "deliver")
        self.assertEqual(mode.locator('option[value="compose"]').count(), 1)
        mode.select_option("compose")
        self.assertIn("跨文件", page.locator("main").inner_text())
        self.assertFalse(page.locator("#project-examples").is_visible())
        page.select_option("#project-repo", "s")
        self.assertTrue(mode.locator('option[value="compose"]').is_disabled())
        self.assertNotEqual(mode.input_value(), "compose")
        page.select_option("#project-repo", "r")
        mode.select_option("compose")
        self.assertTrue(page.evaluate("document.documentElement.scrollWidth<=innerWidth+1"))
        page.fill("#project-issue", "Invoice rounding")
        page.get_by_role("button", name="授权自主定位与修复", exact=True).click()
        sent = page.evaluate("posts[0]")
        self.assertEqual(set(sent), {"action", "repo", "issue", "id", "model"})
        self.assertEqual(sent["action"], "compose")
