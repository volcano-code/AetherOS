"""Exercise mobile and desktop layouts of the diagnostic route."""

from unittest.mock import patch
import test_21_views as base
from test_22_views import views
from test_23_views import SETUP


class CausalView(base.StopViews):
    def test_stop_states_evidence_and_explicit_native_approval(self):
        fixture = (
            SETUP
            + """
        data.delivery_policy={...policy,version:"R4-23.6"};
        data.causal_policy={...policy,version:"R5-03.1",diagnostics:2,edits:3,executions:3,probes:8};
        const item=data.jobs[0];
        Object.assign(item,{atomic:true,delivery:true,reliable:true,causal:true,sites:{A:{path:"stock.py",start:19,end:28}}});
        Object.assign(item.attempts[0].summary,{decision:{policy:"R5-03.1",origin:"model",
          counts:{diagnostics:1,edits:1,model_executions:1,rule_executions:0}},steps:[
          {round:1,stage:"diagnose",anchors:["A:4"],result:"diagnosed",tool:"branch",fault:"boundary",
           goal:"number",evidence:{failed:1,stable:1,edges:{true:1},unseen:["false"],controls:[["A:2","body"]],repeated:true,signals:[],definitions:[]},tokens:110,elapsed_ms:3200},
          {round:2,stage:"edit",anchors:["A:4"],executed:true,relationship:"same",
           result:"public_pass",layer:"execution",tokens:150,elapsed_ms:4100}]});
        """
        )
        with patch.object(base, "FIXTURE", views("stage-a1", fixture)):
            super().test_stop_states_evidence_and_explicit_native_approval()

    def exercise(self, page):
        page.set_default_timeout(10000)
        mode = page.locator("#project-mode")
        mode.select_option("causal")
        text = page.locator("main").inner_text()
        self.assertIn("2 次诊断", text)
        self.assertIn("公开复现样例（必填）", text)
        self.assertNotIn("留空仅做静态", text)
        page.fill("#project-issue", "adding units")
        button = page.get_by_role("button", name="授权自主定位与修复", exact=True)
        page.fill("#project-examples", "[]")
        button.click()
        self.assertEqual(page.evaluate("posts.length"), 0)
        self.assertEqual(page.evaluate("document.activeElement.id"), "project-examples")
        sample = '[{"args":[2,1],"actual":1,"expected":3}]'
        page.fill("#project-examples", sample)
        button.click()
        self.assertEqual(page.evaluate("posts[0].action"), "causal")
        self.assertEqual(page.evaluate("posts[0].examples"), sample)
        page.get_by_role("button", name="修复记录", exact=True).click()
        page.locator(".project-row").filter(has_text="stage-a1").first.click()
        text = page.locator("main").inner_text()
        for limit in (
            "边界条件",
            "分支路径",
            "编辑 1",
            "110 token",
            "stock.py L22",
            "期望数值",
            "尚未观察到条件不成立",
            "100.0%",
            "批准公开测试",
        ):
            self.assertIn(limit, text)
        self.assertNotIn("未提供公开样例", text)
        self.assertTrue(page.evaluate("document.documentElement.scrollWidth<=innerWidth+1"))
