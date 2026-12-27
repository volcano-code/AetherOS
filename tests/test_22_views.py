"""Both workbench widths show the actual retry limit and never silently repeat an approval."""

from unittest.mock import patch
import test_21_views as base


def views(name, setup):
    return base.FIXTURE.replace(
        "  const score=",
        f"""
    data.recovery_policy={{...policy,version:"R4-22"}};
    {setup}
    const score=""",
    ).replace("return data.jobs[4];", f"return data.jobs.find(j=>j.id==='{name}');")


class RecoveryViews(base.StopViews):
    def test_stop_states_evidence_and_explicit_native_approval(self):
        setup = """
        const prior=job("failed-first","failed","public_pass",{recover:true,round:1});
        prior.attempts[0].native_receipt="a".repeat(64);
        prior.attempts[0].summary.correction={outcome:"corrected_public",records:[{round:1,broken:[0],regressed:[],passing:[1]},{round:2,broken:[],regressed:[],passing:[0,1]}]};
        data.jobs.unshift(prior,job("failed-again","failed","public_pass",{recover:true,round:2,parent:prior.id}),
           job("unconfirmed","unconfirmed","public_pass",{recover:true,round:1}),
           job("replaced","superseded","public_pass",{recover:true,round:1,successor:"other"}));
        """
        with patch.object(base, "FIXTURE", views("failed-again", setup)):
            super().test_stop_states_evidence_and_explicit_native_approval()

    def exercise(self, page):
        def click(text):
            page.get_by_role("button", name=text, exact=True).click()

        self.assertEqual(page.locator("#project-mode").input_value(), "recover")
        self.assertIn("R4-22", page.locator("main").inner_text())
        for name in ("failed-again", "replaced", "unconfirmed", "failed-first"):
            click("修复记录")
            page.locator(".project-row").filter(has_text=name).first.click()
            retry = page.get_by_role("button", name="根据仓库失败重新提案", exact=True)
            self.assertEqual(retry.count(), int(name == "failed-first"))
            self.assertFalse(page.get_by_role("button", name="批准断网测试").count())
            self.assertTrue(page.evaluate("document.documentElement.scrollWidth <= innerWidth+1"))
        self.assertIn("第 1 次执行", page.locator("main").inner_text())
        self.assertIn("重新批准", page.locator("main").inner_text())
        retry.click()
        self.assertEqual(
            page.evaluate("posts[0]"),
            dict(
                action="revise",
                id="failed-first",
                binding="failed-first",
                proposal="abcdef0123456789" * 2,
            ),
        )
