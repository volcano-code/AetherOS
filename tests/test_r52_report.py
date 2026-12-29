"""The review page compares independently verified slots without script or network access."""

import json
import os
from pathlib import Path
import unittest

from scripts import aetheros_reliable_report as report


class Fragments(unittest.TestCase):
    def test_show_exact_selected_fields_only(self):
        row = dict(
            executed=True,
            selected="guard",
            turn=dict(
                response=json.dumps(
                    dict(
                        guard=dict(at="A:3", when="n < 0", value="False"),
                        fix=dict(at="A:3", python="unselected"),
                    )
                )
            ),
        )
        self.assertEqual(report.fragment(row), "A:3  when = n < 0\nvalue = False")
        self.assertEqual(report.fragment(dict(row, executed=False)), "")
        quoted = report.counterexample([["</pre>"]], [["value", False]], [["value", 0]])
        self.assertIn("&lt;/pre&gt;", quoted)
        self.assertIn("false", quoted)
        self.assertIn("预期 0", quoted)
        self.assertEqual(quoted.count("</pre>"), 1)

    def test_early_stops_and_rejected_choices_only_count_once(self):
        blocked = dict(error="duplicate_ast")
        rejected = dict(
            executed=False, status="rejected", error="duplicate_ast", candidates=[blocked]
        )
        accepted = dict(
            executed=True, status="public_pass", error=None, candidates=[blocked, dict(error=None)]
        )
        cards = [
            dict(
                arms=("baseline", "reliable"),
                rows=dict(baseline=[], reliable=[rejected, accepted]),
                status=dict(baseline="no_location", reliable="passed"),
            ),
            dict(
                arms=("baseline", "reliable"),
                rows=dict(baseline=[], reliable=[accepted]),
                status=dict(baseline="no_location", reliable="hidden_failed"),
            ),
        ]
        table = report.by_round(cards)
        self.assertEqual(table.count("独立 1"), 1)
        self.assertEqual(table.count("公开 1"), 2)
        self.assertIn("1/2 次", table)
        self.assertIn("1/1 次", table)
        self.assertEqual(table.count("无请求"), 4)
        details = report.alternatives(cards)
        self.assertIn("5 份候选", details)
        self.assertIn("3 份为重复编辑", details)
        self.assertIn("3 次请求中，2 次", details)
        self.assertEqual(report.alternatives([]), "")

    def test_no_request_does_not_become_a_zero_rate(self):
        stats = dict(tasks=1, requests=0, executions=0, coverage=0, public=0, independent=0)
        self.assertIn("无请求", report.row("reliable", stats, current=True))
        self.assertIn("未发请求", report.pair("reliable", [], "no_location"))


class PublishedReview(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.content = (report.EV / "report.html").read_text(encoding="utf-8")

    def test_three_cohorts_include_all_matched_rows_and_keep_loss_explicit(self):
        page = report.render()
        self.assertEqual(page, self.content)
        self.assertNotIn(" \n", page)
        self.assertNotIn("<script", page.lower())
        self.assertNotIn("<iframe", page.lower())
        self.assertIn("F12 中断且未重试", page)
        total = 24 + 23 + len(report.EXTRA_TITLES)
        self.assertEqual(page.count("<details "), total)
        self.assertEqual(page.count("上游修复 ↗"), total)
        self.assertNotIn(str(Path.cwd()), page)
        self.assertIn("目标 60%", page)
        self.assertIn("上游变更测试", page)

    def test_extension_uses_its_own_pair_counts_versions_and_planner_decisions(self):
        summary, cards = report.read_cohort("extension")
        part = report.cohort("extension")
        self.assertNotIn("R5-01", part)
        self.assertIn('class="caveat">F16', part)
        self.assertIn("16 个抛出 TypeError", part)
        self.assertEqual(part.count("这份补丁不能交付"), 2)
        self.assertIn("仅抽取不依赖 pretend", part)
        self.assertIn("R5-02.1", part)
        self.assertIn("R5-02.2", part)
        self.assertEqual({c["arms"] for c in cards}, {report.extension.ARMS})
        data = report.extension.collect()
        self.assertEqual(len(data["rows"]), len(cards))
        self.assertEqual(data["adapted_requests"], summary["adapted_requests"])
        for arm in report.extension.ARMS:
            local = data["summary"][arm]
            for measure in (
                "executions",
                "requests",
                "public",
                "independent",
                "coverage",
                "model_ms",
                "tokens",
            ):
                self.assertEqual(local[measure], summary["totals"][arm][measure])
            self.assertEqual(local["upstream"], sum(c["upstream"][arm] == "passed" for c in cards))
        for field in ('"observations"', '"driver"', '"inputs"', '"turn"', '"response"', '"events"'):
            self.assertNotIn(field, json.dumps(data))
        self.assertEqual(part.count("本轮调整了可用变量和候选位置"), summary["adapted_requests"])
        self.assertEqual(
            part.count("本轮沿用原提示"),
            summary["totals"]["scoped"]["requests"] - summary["adapted_requests"],
        )
        self.assertEqual(
            sum("wins" in report.classes(c) for c in cards),
            summary["totals"]["scoped"]["independent"],
        )
        self.assertNotIn("R5-02.2", report.cohort("blind"))

    def test_shared_slots_exclude_early_stops_and_compare_the_actual_input(self):
        def turn(key, answer):
            return {"turn": {"request_sha256": key, "response": answer}}

        def case(a, b):
            return {"arms": ("reliable", "scoped"), "rows": {"reliable": a, "scoped": b}}

        same, diff, novel = turn("1", "a"), turn("1", "b"), turn("2", "a")
        cards = [case([same, diff], [same]), case([same, same], [diff, novel]), case([], [])]
        self.assertEqual(report.shared_requests(cards), (3, 2, 1))

    def test_aggregates_are_identical_in_desktop_and_report(self):
        data = report.reliable_native.collect()
        archive = report.study.read(report.EV / "blind" / "report.json")
        self.assertEqual(len(data["rows"]), 24)
        for arm, stats in data["summary"].items():
            for k in ("requests", "executions", "public", "independent"):
                self.assertEqual(stats[k], archive["totals"][arm][k])
            self.assertEqual(
                stats["upstream"], sum(r["arms"][arm]["upstream"] == "passed" for r in data["rows"])
            )
        for forbidden in (
            '"observations"',
            '"response"',
            '"inputs"',
            '"parent"',
            '"turn"',
            '"events"',
            '"driver"',
        ):
            self.assertNotIn(forbidden, json.dumps(data))

    @unittest.skipUnless(os.environ.get("AETHEROS_TEST_CHROMIUM"), "requires Chromium")
    def test_keyboard_navigation_filters_and_all_open_details_fit(self):
        from playwright.sync_api import sync_playwright

        with sync_playwright() as pw:
            browser = pw.chromium.launch(
                executable_path=os.environ["AETHEROS_TEST_CHROMIUM"],
                args=["--disable-background-networking", "--disable-sync"],
            )
            try:
                for width in (320, 760, 1360):
                    page = browser.new_page(
                        offline=True,
                        java_script_enabled=False,
                        viewport=dict(width=width, height=880),
                    )
                    page.set_content(self.content)
                    self.assertEqual(page.locator("details:visible").count(), 24)
                    for scope, total in (
                        ("blind", 24),
                        ("extension", len(report.EXTRA_TITLES)),
                        ("dev", 23),
                    ):
                        page.locator("#" + scope).check()
                        section = page.locator("#" + scope + "-page")
                        self.assertTrue(section.is_visible())
                        self.assertEqual(page.locator("details:visible").count(), total)
                        for mode in report.FILTERS:
                            section.locator(f'input[value="{mode}"]').check()
                            count = (
                                total
                                if mode == "all"
                                else section.locator("details." + mode).count()
                            )
                            self.assertEqual(page.locator("details:visible").count(), count)
                        section.locator('input[value="all"]').check()
                        one = section.locator("summary").first
                        one.press("Enter")
                        self.assertTrue(
                            section.locator("details[open] .columns").first.is_visible()
                        )
                        self.assertEqual(section.locator("table").count(), 3)
                        page.evaluate(
                            "document.querySelectorAll('details').forEach(d=>d.open=true)"
                        )
                        self.assertTrue(
                            page.evaluate("document.documentElement.scrollWidth<=innerWidth+1")
                        )
                        self.assertTrue(
                            page.evaluate(
                                "Array.from(document.querySelectorAll('.detail, pre, .matrix, summary')).every(x=>x.scrollWidth<=x.clientWidth+1)"
                            )
                        )
                        page.evaluate(
                            "document.querySelectorAll('details').forEach(d=>d.open=false)"
                        )
                    page.close()
            finally:
                browser.close()
