"""Compare distinct independent panels without pooling scores or sharing model costs."""

import json
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch

from aetheros.history import causal_search_study as search, causal_retry_report as display
from scripts import aetheros_causal_report as page
import test_21_views as views
import test_r53_summary as prior
import test_r53_search_study as trials


def sample():
    data = prior.example()
    test = trials.Blind()
    test.setUp()
    sample = test.entry()
    test.verify(sample)
    test2 = test.entry(miss=True)
    test2["location"].update(
        ambiguous=True, matches=[0], probes=[{"matched": True}], unseen_peers=2
    )
    batch = dict(records={"F01": sample, "F02": test2})
    tasks = {}
    native = dict(tasks={})
    for k, entry in batch["records"].items():
        located = k == "F01"
        outcomes = {
            name: search.score.case(
                arm,
                ("hidden_failed" if name == "guided" else "passed") if located else "no_location",
            )
            for name, arm in entry["arms"].items()
        }
        tasks[k] = dict(
            repo="example/toy",
            target="add",
            located=located,
            editable=located,
            probes=3,
            reproduced=located,
            arms=outcomes,
            secret="Private answer",
        )
        native["tasks"][k] = {n: "passed" if located else "no_submission" for n in search.MODES}
    report = dict(
        tasks=tasks,
        totals={
            name: search.score.metrics([r["arms"][name] for r in tasks.values()])
            for name in search.MODES
        },
        physical=search.score.costs(batch),
        paired={n: search.paired(tasks, n) for n in ["rules", "guided"]},
    )
    view = display.fresh(batch, report, native, modes=search.MODES)
    return dict(data, search=view)


class Results(TestCase):
    def test_analytic_surface_is_a_projection(self):
        full = sample()
        new = full["search"]
        self.assertEqual(new["summary"]["adaptive"]["rule_passes"], 1)
        self.assertEqual(new["summary"]["adaptive"]["written_passes"], 0)
        self.assertEqual(new["paired"]["guided"]["adaptive_only"], ["F01"])
        self.assertEqual(new["paired"]["rules"]["both"], ["F01"])
        self.assertEqual(new["physical"]["reused"], 0)
        for tag in [
            "Private answer",
            "request_sha256",
            "observed",
            "turn",
            "patch",
            "diagnose",
            "other=expr",
        ]:
            self.assertNotIn(tag, json.dumps(new))
        txt = display.markdown(full, expression=True)
        self.assertIn("独立组 B F02", txt)
        self.assertIn("已复现，位置不唯一，另有 2 个同名位置未探测", txt)
        self.assertIn("至少一次匹配父版行为 2 题，其中 1 题因位置不唯一停止", txt)
        self.assertNotIn("共享初稿", txt)
        self.assertNotIn("按序尝试", txt)
        self.assertIn("仅表达式编辑与纠错通过的题号为 F01", txt)
        for label in ["反例纠错", "独立组 B"]:
            self.assertNotIn(label, display.markdown(full, independent=True).split("\n")[0])
        self.assertEqual(full["search"]["summary"]["adaptive"]["tasks"], 2)
        self.assertEqual(full["holdout"]["summary"]["guided"]["tasks"], 1)

    def test_registry_check_before_opening_grades(self):
        with (
            patch.object(search, "inputs", return_value=(1, 2)),
            patch.object(search, "read", return_value={}) as read,
            patch.object(search, "validate", side_effect=ValueError("unsealed")),
        ):
            with self.assertRaisesRegex(ValueError, "unsealed"):
                display.independent(expression=True)
            read.assert_called_once_with(search.EV / "frozen.json")


class OfflineView(views.StopViews):
    def setUp(self):
        self.doc = page.render(sample())

    def exercise(self, browser):
        browser.set_default_timeout(3800)
        with TemporaryDirectory() as root:
            path = Path(root) / "report.html"
            path.write_text(self.doc)
            requests = []
            browser.on("request", lambda req: requests.append(req.url))
            browser.goto(path.as_uri())
            version = browser.get_by_label("评测轮次")
            self.assertEqual(version.input_value(), "search")
            self.assertEqual(browser.get_by_label("对照策略").input_value(), "guided")
            self.assertEqual(browser.locator(".cr-ladder button").count(), 4)
            self.assertEqual(browser.locator(".cr-ladder .cr-on").count(), 4)
            self.assertEqual(browser.locator(".cr-row").count(), 2)
            for label in ["命中目标", "执行修改", "公开全过", "保留全过"]:
                button = browser.get_by_role("button", name=f"查看新版{label}的 1 题")
                button.click()
                self.assertEqual(browser.locator(".cr-row").count(), 1)
                self.assertIn("F01", browser.locator(".cr-row").inner_text())
                self.assertEqual(button.get_attribute("aria-pressed"), "true")
                button.click()
            browser.get_by_label("筛选任务").select_option("miss")
            self.assertIn("F02", browser.locator(".cr-row").inner_text())
            browser.locator(".cr-row summary").click()
            self.assertIn("另有 2 个同名位置未探测", browser.locator(".cr-row").inner_text())
            browser.get_by_label("筛选任务").select_option("rule")
            browser.locator(".cr-row summary").click()
            main = browser.locator("main").inner_text()
            self.assertIn("规则选取", main)
            self.assertIn("仅新版通过", main)
            for tag in ["undefined", "NaN", "Infinity", "共用初稿", "物理开销", "Private answer"]:
                self.assertNotIn(tag, main)
            browser.get_by_label("对照策略").select_option("rules")
            self.assertIn("两者通过", browser.locator(".cr-row").inner_text())
            self.assertTrue(browser.evaluate("document.documentElement.scrollWidth<=innerWidth+1"))
            version.select_option("holdout")
            self.assertEqual(browser.locator(".cr-row").count(), 1)
            self.assertEqual(browser.locator(".cr-ladder").count(), 0)
            version.select_option("search")
            self.assertEqual(browser.locator(".cr-row").count(), 2)
            self.assertEqual(requests, [path.as_uri()])
