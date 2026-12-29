"""Only verified, previously published examples may reach the path viewer."""

from pathlib import Path
import json
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch

from aetheros.history import causal_exhibits as show
from scripts import aetheros_causal_report as report
import test_21_views as views
import test_r53_report as first


class Paths(TestCase):
    @classmethod
    def setUpClass(cls):
        cls.cases = {v["key"]: v for v in show.examples()}

    def test_line_and_result_differences_are_separate(self):
        example = self.cases["F04"]
        old, new = (example["variants"][k] for k in ("parent", "candidate"))
        self.assertEqual(old["rows"][0]["path"], new["rows"][0]["path"])
        self.assertEqual(old["rows"][0]["exception"][-1], "IndexError")
        self.assertEqual(new["rows"][0]["result"], ["value", 7])
        self.assertTrue(example["original"])
        self.assertEqual((example["held"], example["total"]), (9, 9))
        self.assertEqual((old["passed"], new["passed"]), (1, 4))

    def test_exception_rewrite_and_branch_probe(self):
        wheel = self.cases["F02"]["variants"]["candidate"]["rows"][0]
        self.assertEqual(
            [s for s in wheel["exception"] if s], ["InvalidVersion", "InvalidWheelFilename"]
        )
        self.assertIn("caught", wheel["edges"])
        self.assertTrue(wheel["ok"])
        number = self.cases["F09"]
        self.assertFalse(number["original"])
        self.assertEqual(number["held"], 7)
        self.assertEqual(number["variants"]["probe"]["rows"][0]["exception"][-1], "TypeError")
        self.assertEqual(number["variants"]["candidate"]["passed"], 4)
        wrappers = self.cases["F03"]["variants"]
        self.assertEqual(wrappers["candidate"]["rows"][2]["path"].count("A:4"), 2)
        self.assertIn("A:5", wrappers["parent"]["marked"])
        self.assertEqual(wrappers["candidate"]["marked"], [])

    def test_disclosed_cases_show_actual_failed_step_and_no_extra_model(self):
        cases = {x["key"]: x for x in show.reviews()}
        self.assertEqual(list(cases), ["C-F01", "C-F04", "C-F08"])
        steps = cases["C-F01"]["variants"]
        self.assertEqual([v["passed"] for v in steps.values()], [1, 3, 4])
        self.assertFalse(steps["partial"]["rows"][0]["ok"])
        self.assertTrue(steps["candidate"]["rows"][0]["ok"])
        row = cases["C-F04"]["variants"]["parent"]["rows"][0]
        self.assertEqual(row["path"][-1], "A:10")
        self.assertIn("A:7", [row["path"][p["index"]] for p in row["links"][-1]["writes"]])
        self.assertIn("模型", cases["C-F08"]["attribution"])
        for group in cases.values():
            self.assertFalse(group["original"])
            self.assertEqual(group["held"], group["total"])
            self.assertEqual(group["variants"]["candidate"]["passed"], 4)
        for name in ("session", "frames", "adapter", "request", "response", "turn"):
            self.assertNotIn('"' + name + '"', json.dumps(cases))

    def test_the_public_projection_contains_no_unreviewed_data(self):
        text = json.dumps(self.cases)
        for k in (
            "session",
            "turn",
            "frames",
            "controls.json",
            "prompt",
            "counterexample",
            "adapter",
            "issue",
            "response",
            "driver",
            "hidden",
        ):
            self.assertNotIn('"' + k + '"', text)
        raw = show.study.read

        def altered(path):
            v = raw(path)
            if path.name == "excerpts.json":
                v["F03"]["parent"]["A"] += "\n    # substituted"
            return v

        with patch.object(show.study, "read", side_effect=altered), self.assertRaises(ValueError):
            show.examples()


class Browser(views.StopViews):
    def exercise(self, browser):
        with TemporaryDirectory() as root:
            p = Path(root) / "exhibit.html"
            p.write_text(report.render(dict(first.sample(), real=show.examples() + show.reviews())))
            traffic = []
            browser.on("request", lambda request: traffic.append(request.url))
            browser.goto(p.as_uri())
            box = browser.locator(".cr-real")
            box.locator("summary").click()
            pick = box.get_by_label("选择真实缺陷")
            source = box.locator(".cr-here")
            live = box.locator(".cr-live")
            check = box.locator(".cr-output")
            candidate = box.locator("button[value=candidate]")
            probe = box.locator("button[value=probe]")
            forward = box.get_by_role("button", name="下一步")
            back = box.get_by_role("button", name="上一步")
            self.assertEqual(pick.input_value(), "F04")
            self.assertIn("IndexError", live.inner_text())
            candidate.click()
            self.assertIn("self.default", source.inner_text())
            self.assertIn("实际 7", check.inner_text())
            self.assertEqual(candidate.get_attribute("aria-pressed"), "true")
            pick.select_option("F09")
            self.assertIn("7/8", box.inner_text())
            probe.click()
            forward.click()
            forward.click()
            self.assertIn("TypeError", live.inner_text())
            self.assertTrue(forward.is_disabled())
            pick.select_option("F03")
            candidate.click()
            box.get_by_label("公开输入", exact=True).select_option("2")
            back.click()
            self.assertIn("出现 3 次", live.inner_text())
            self.assertEqual(candidate.get_attribute("aria-pressed"), "true")
            pick.select_option("F02")
            candidate.click()
            forward.click()
            self.assertIn("InvalidVersion", live.inner_text())
            forward.click()
            forward.click()
            self.assertIn("InvalidWheelFilename", live.inner_text())
            self.assertIn("符合", check.inner_text())
            self.assertEqual(box.locator("[aria-current=step]").count(), 1)
            pick.select_option("C-F01")
            box.locator('button[value="partial"]').click()
            self.assertIn("3/4", box.inner_text())
            self.assertIn("不符", check.inner_text())
            candidate.click()
            self.assertIn("实际 抛出 ValueError", check.inner_text())
            pick.select_option("C-F04")
            forward.click()
            forward.click()
            forward.click()
            self.assertIn("TypeError", live.inner_text())
            box.get_by_role("button", name="可能写入 half_limit", exact=False).click()
            self.assertIn("A:7", live.inner_text())
            pick.select_option("C-F08")
            self.assertIn("模型原稿", box.inner_text())
            self.assertNotIn("undefined", box.inner_text())
            self.assertTrue(browser.evaluate("document.documentElement.scrollWidth<=innerWidth+1"))
            self.assertEqual(traffic, [p.as_uri()])
