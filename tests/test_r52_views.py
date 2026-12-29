"""Desktop and narrow workbench. The new mode alone accepts optional reproducers."""

from unittest.mock import patch
import test_21_views as base
from test_22_views import views
from test_23_views import SETUP


class ReliableView(base.StopViews):
    def test_stop_states_evidence_and_explicit_native_approval(self):
        extra = (
            SETUP
            + """
            data.delivery_policy={...policy,version:"R4-23.6"};
            data.atomic_policy={...policy,version:"R5-01.2"};
            data.reliable_policy={...policy,version:"R5-02.1",executions:3,edits:3,probes:8};
            data.scoped_policy={...data.reliable_policy,version:"R5-02.2"};
        """
        )
        with patch.object(base, "FIXTURE", views("stage-a1", extra)):
            super().test_stop_states_evidence_and_explicit_native_approval()

    def exercise(self, page):
        mode = page.locator("#project-mode")
        self.assertEqual(mode.input_value(), "deliver")
        mode.select_option("scoped")
        self.assertIn("变量", page.locator("main").inner_text())
        self.assertTrue(page.locator("#project-examples").is_visible())
        option = mode.locator('option[value="reliable"]')
        self.assertEqual(option.count(), 1)
        mode.select_option("reliable")
        self.assertIn("以原函数", page.locator("main").inner_text())
        self.assertTrue(page.locator("#project-examples").is_visible())
        page.select_option("#project-repo", "s")
        self.assertTrue(option.is_disabled())
        self.assertNotEqual(mode.input_value(), "reliable")
        page.select_option("#project-repo", "r")
        mode.select_option("reliable")
        page.fill("#project-issue", "adding units")
        sample = '[{"args":[2,1],"actual":1,"expected":3}]'
        for value, message in [
            ('[{"args":[1]}]', "期望值"),
            ('[{"args":[],"expected":2,"actual":1,"actual_error":"TypeError"}]', "只能填写"),
            ('[{"args":[],"actual_error":"not valid","expected":2}]', "异常名"),
            ('[{"args":[1],"actual":0,"expected":1},{"args":[],"expected":2}]', "或全部省略"),
            ('[{"args":[],"expected":1,"private":true}]', "无法识别"),
            ("[1,2,3,4,5,6,7,8,9]", "最多填写"),
        ]:
            page.fill("#project-examples", value)
            page.get_by_role("button", name="授权自主定位与修复", exact=True).click()
            self.assertIn(message, page.locator("main").inner_text())
            self.assertEqual(page.evaluate("posts.length"), 0)
            self.assertEqual(page.evaluate("document.activeElement.id"), "project-examples")
        page.fill("#project-examples", sample)
        self.assertTrue(page.evaluate("document.documentElement.scrollWidth<=innerWidth+1"))
        mode.select_option("compose")
        self.assertFalse(page.locator("#project-examples").is_visible())
        mode.select_option("reliable")
        page.get_by_role("button", name="授权自主定位与修复", exact=True).click()
        sent = page.evaluate("posts[0]")
        self.assertEqual(set(sent), {"action", "repo", "issue", "id", "model", "examples"})
        self.assertEqual(sent["action"], "reliable")
        self.assertEqual(sent["examples"], sample)
