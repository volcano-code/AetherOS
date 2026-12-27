"""Reviewers see the difference between a repository check and an independent verdict."""

import json
from unittest.mock import patch
import test_21_views as base
from test_22_views import views

SETUP = """
    const pin="7".repeat(64);
    data.contracts={r:{binding:pin,suite:"tests/unit/test_invoice.py",public:2,independent:3,pytest:"9.2.0"}};
    const piece=(n,failed)=>({status:"completed",total:n,failed,skipped:0});
    const check=(n,bad)=>({before:piece(n,1),after:piece(n,bad?1:0),seal:"d".repeat(64)});
    const row=(id,status,checks,contract=pin)=>job(id,status,"public_pass",{
        recover:true,round:1,contract,native_binding:contract,checks
    });
    const a=check(2,false);
    data.jobs.unshift(row("stage-a1","review",{}),
        row("blocked-a2","independent_failed",{public:a,independent:check(3,true)}),
        row("cleared-a3","verified",{public:a,independent:check(3,false)}),
        row("drift-a4","passed",{public:a},"1".repeat(64)),
        row("waiting-a5","passed",{public:a}));
"""


class DeliveryViews(base.StopViews):
    def test_stop_states_evidence_and_explicit_native_approval(self):
        setup = views("waiting-a5", SETUP).replace(
            "posts.push(body);",
            'posts.push(body);if(body.action==="bundle")return {digest:"7".repeat(64),package:{version:"r4-23.delivery.v1"}};',
        )
        with patch.object(base, "FIXTURE", setup):
            super().test_stop_states_evidence_and_explicit_native_approval()

    def exercise(self, page):
        def btn(label):
            return page.get_by_role("button", name=label, exact=True)

        def pick(name):
            btn("修复记录").click()
            page.locator(".project-row").filter(has_text=name).first.click()
            self.assertTrue(page.evaluate("document.documentElement.scrollWidth<=innerWidth+1"))
            return page.locator("main").inner_text()

        t = pick("stage-a1")
        self.assertIn("公开 2 项", t)
        self.assertIn("独立 3 项", t)
        self.assertTrue(btn("批准公开测试").is_visible())
        self.assertFalse(btn("批准独立验收").count())
        for name, expected in (
            ("blocked-a2", "独立验收未通过"),
            ("cleared-a3", "独立验收通过"),
            ("drift-a4", "配置已变化"),
        ):
            text = pick(name)
            self.assertIn(expected, text)
            self.assertFalse(btn("批准独立验收").count())
            if name != "cleared-a3":
                self.assertFalse(btn("下载补丁").count())
                self.assertFalse(btn("下载交付包").count())
            else:
                with page.expect_download() as download:
                    btn("下载交付包").click()
                self.assertIn("cleared-a3", download.value.suggested_filename)
                self.assertEqual(json.loads(download.value.path().read_text())["digest"], "7" * 64)
                self.assertIn("7" * 64, page.locator("main").inner_text())
                self.assertEqual(page.evaluate("posts.shift().action"), "bundle")
            if name != "drift-a4":
                self.assertNotIn("独立验收尚未执行", text)
        self.assertIn("尚未独立判题", pick("waiting-a5"))
        self.assertFalse(btn("下载补丁").count())
        btn("批准独立验收").click()
        self.assertEqual(
            page.evaluate("posts[0]"), dict(action="accept", id="waiting-a5", binding="waiting-a5")
        )


class IssueOnly(base.StopViews):
    def test_stop_states_evidence_and_explicit_native_approval(self):
        extra = SETUP + 'data.delivery_policy={...policy,version:"R4-23.1"};'
        with patch.object(base, "FIXTURE", views("stage-a1", extra)):
            super().test_stop_states_evidence_and_explicit_native_approval()

    def exercise(self, page):
        mode = page.locator("#project-mode")
        issue = page.locator("#project-issue")
        self.assertEqual(mode.input_value(), "deliver")
        self.assertIn("公开 2 项", page.locator("main").inner_text())
        self.assertFalse(page.locator("#project-examples").is_visible())
        page.select_option("#project-repo", "s")
        self.assertEqual(mode.input_value(), "recover")
        page.fill("#project-examples", "invalid")
        page.select_option("#project-repo", "r")
        self.assertEqual(mode.input_value(), "deliver")
        self.assertTrue(page.evaluate("document.documentElement.scrollWidth<=innerWidth+1"))
        issue.fill("Invoice rounding")
        page.get_by_role("button", name="授权自主定位与修复", exact=True).click()
        sent = page.evaluate("posts[0]")
        self.assertEqual(set(sent), {"action", "repo", "issue", "id", "model"})
        self.assertEqual(sent["action"], "deliver")
        self.assertEqual(sent["issue"], "Invoice rounding")


class StopWork(base.StopViews):
    def test_stop_states_evidence_and_explicit_native_approval(self):
        extra = (
            SETUP
            + """
        const active=row("busy-index","generating",{});
        active.progress={reservation:"b".repeat(32),stage:"index",stage_ms:9800,elapsed_ms:11100,stopping:false};
        const done=row("stopped","cancelled",{});
        done.delivery=true;done.linked=true;
        done.attempts=[{calls:0,tokens:0,elapsed_ms:0,summary:{probes:1,turns:0,steps:[],trials:[],errors:[],lines:[]}}];
        done.timeline=[{stages:[{name:"read",elapsed_ms:1100}],elapsed_ms:1200,waiting_ms:1700,outcome:"cancelled",cache:"warm"}];
        data.jobs.unshift(active,done);data.busy=true;
        """
        )
        with patch.object(base, "FIXTURE", views("busy-index", extra)):
            super().test_stop_states_evidence_and_explicit_native_approval()

    def exercise(self, page):
        def pick(name):
            page.get_by_role("button", name="修复记录", exact=True).click()
            page.locator(".project-row").filter(has_text=name).first.click()
            self.assertTrue(page.evaluate("document.documentElement.scrollWidth<=innerWidth+1"))
            return page.locator("main").inner_text()

        text = pick("stopped")
        self.assertIn("已停止", text)
        self.assertNotIn("undefined", text)
        self.assertIn("未形成完整提案", text)
        self.assertIn("等待审核 1.7 秒", page.locator("main").inner_text())
        self.assertIn("索引与检索", pick("busy-index"))
        page.get_by_role("button", name="停止后续步骤", exact=True).click()
        self.assertEqual(
            page.evaluate("posts[0]"), dict(action="stop", id="busy-index", binding="b" * 32)
        )
