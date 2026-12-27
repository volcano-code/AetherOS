"""Real browser, no network. The rehearsal cannot submit a test or download a patch."""

import os
from pathlib import Path
import unittest


@unittest.skipUnless(os.getenv("AETHEROS_TEST_CHROMIUM"), "requires local Chromium")
class EvidenceViews(unittest.TestCase):
    def test_full_rehearsal_and_queryable_matrix(self):
        from playwright.sync_api import sync_playwright
        from aetheros.history import closeout

        static = Path("aetheros/approvals/static")
        data = closeout.collect()
        with sync_playwright() as client:
            b = client.chromium.launch(
                executable_path=os.environ["AETHEROS_TEST_CHROMIUM"],
                args=[
                    "--disable-background-networking",
                    "--disable-sync",
                    "--disable-default-apps",
                ],
            )
            try:
                for width in (360, 1440):
                    with self.subTest(width=width):
                        p = b.new_page(offline=True, viewport={"width": width, "height": 975})
                        p.set_default_timeout(2100)
                        errors = []
                        p.on("pageerror", lambda exc: errors.append(str(exc)))
                        p.on("request", lambda _: errors.append("request"))
                        p.on("download", lambda _: errors.append("download"))
                        p.set_content('<meta charset="utf-8"><main></main>')
                        p.add_style_tag(path=str(static / "evidence.css"))
                        p.add_script_tag(
                            content=(static / "evidence.js")
                            .read_text()
                            .replace("export function ", "function ")
                        )
                        p.evaluate(
                            "(data)=>mountEvidence(document.querySelector('main'), data)", data
                        )

                        def click(label):
                            p.get_by_role("button", name=label, exact=True).click()

                        def text():
                            self.assertTrue(
                                p.evaluate("document.documentElement.scrollWidth<=innerWidth+1")
                            )
                            return p.locator("main").inner_text()

                        click("审批演练")
                        self.assertIn("len(items) < 2", text())
                        click("拒绝提案")
                        self.assertIn("未运行测试", text())
                        click("重新演练")
                        click("查看公开测试")
                        self.assertIn("1 / 1", text())
                        click("查看独立验收")
                        self.assertIn("已拦截交付", text())
                        self.assertNotIn("查看新副本复验", text())
                        click("候选 B")
                        click("查看公开测试")
                        click("查看独立验收")
                        click("查看新副本复验")
                        self.assertIn("已撤回并核对原版", text())
                        click("开发集")
                        self.assertIn("10 / 12", text())
                        click("E07")
                        self.assertIn("受限编辑", text())
                        self.assertIn("B 未过", text())
                        self.assertEqual(p.locator(".ev-segments .current").count(), 3)
                        click("只看失败")
                        self.assertIn("E02", text())
                        self.assertNotIn("E07", p.locator(".ev-tickets").inner_text())
                        click("只看失败")
                        click("E11")
                        self.assertIn("模型独胜", text())
                        click("E09")
                        self.assertIn("没有带来净增", text())
                        click("独立盲测")
                        self.assertIn("0 / 24", text())
                        click("F09")
                        self.assertIn("非法参数", text())
                        click("原生交付")
                        self.assertIn("0 / 6", text())
                        self.assertEqual(p.locator(".ev-case").count(), 6)
                        self.assertIn("未测", text())
                        click("面试自练")
                        self.assertIn("01:30", text())
                        self.assertNotIn("答案核对", text())
                        click("开始计时")
                        click("答完并核对")
                        self.assertIn("单元素", text())
                        click("下一题")
                        self.assertNotIn("答案核对", text())
                        click("B1")
                        click("查看要点")
                        self.assertIn("E11", text())
                        click("再练一次")
                        self.assertNotIn("答案核对", text())
                        click("B2")
                        p.clock.install()
                        click("开始计时")
                        p.clock.fast_forward(91000)
                        self.assertEqual(p.locator("output").inner_text(), "00:00")
                        self.assertIn("计时结束", text())
                        self.assertIn("12/56", text())
                        click("再练一次")
                        click("开始计时")
                        click("开发集")
                        click("面试自练")
                        self.assertFalse(p.get_by_text("答完并核对", exact=True).count())
                        self.assertTrue(
                            p.evaluate("document.documentElement.scrollWidth <= innerWidth + 1")
                        )
                        self.assertFalse(errors)
                        p.close()
            finally:
                b.close()
