"""Desktop and narrow-screen requests must match the user's chosen route."""

from unittest.mock import patch

import test_21_views as base


class WorkbenchModes(base.StopViews):
    def test_stop_states_evidence_and_explicit_native_approval(self):
        fixture = base.FIXTURE.replace(
            "const job=",
            """
            data.rule_policy={...policy,edits:0,diagnostics:0,routes:["lexical","rules"]};
            data.models=[];
            const job=""",
        ).replace(
            "{el,benchmark,",
            """{el,benchmark,
            evidence:async()=>target=>target.append(el("h2","","归档评测")),""",
        )
        with patch.object(base, "FIXTURE", fixture):
            super().test_stop_states_evidence_and_explicit_native_approval()

    def exercise(self, page):
        mode = page.locator("#project-mode")
        model = page.locator("#project-model")
        issue = page.locator("#project-issue")
        examples = page.locator("#project-examples")
        run = page.get_by_role("button", name="授权规则搜索", exact=True)
        self.assertEqual(mode.input_value(), "lexical")
        self.assertTrue(model.is_disabled())
        self.assertTrue(run.is_enabled())
        issue.fill("add_units")
        run.click()
        self.assertIn("实际值", page.locator(".project-notice").inner_text())
        self.assertEqual(page.evaluate("posts"), [])
        mode.select_option("rules")
        self.assertIn("BGE-M3", page.locator(".project-guide").inner_text())
        self.assertTrue(model.is_disabled())
        mode.select_option("resolve")
        self.assertTrue(model.is_enabled())
        self.assertIn("实验", page.locator("main").inner_text())
        self.assertTrue(
            page.get_by_role("button", name="授权自主定位与修复", exact=True).is_disabled()
        )
        mode.select_option("lexical")
        self.assertTrue(page.evaluate("document.documentElement.scrollWidth<=innerWidth+1"))
        examples.fill('[{"args":[3,2],"actual":1,"expected":5}]')
        run.click()
        sent = page.evaluate("posts[0]")
        self.assertEqual(set(sent), {"repo", "issue", "id", "action", "examples"})
        self.assertEqual(sent["action"], "lexical")
        page.get_by_role("button", name="结项评测", exact=True).click()
        page.get_by_text("归档评测", exact=True).wait_for()
        self.assertEqual(len(page.evaluate("posts")), 1)
