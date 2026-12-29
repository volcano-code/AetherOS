"""Panel C reporting, using public historical fixtures only."""

from copy import deepcopy
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch

from aetheros.history import causal_retry_report as display, causal_transfer as trial
from scripts import aetheros_causal_report as page
import test_21_views as views
import test_r53_search_report as earlier
from test_r53_portable import audit


def sample(key):
    # Replay the already published extra attempt as a UI fixture. These
    # examples never participate in the panel C evaluation.
    source = trial.base.EV
    item = trial.read(source / "frozen.json")["records"][key]
    ticket = trial.read(source / "public.json")["tickets"][key]
    prefix = item["arms"]["adaptive"]
    if key == "F09":
        prior = trial.read(source / "followup.json")["records"][key]
        arm = prior["arms"]["additional_rules"]
        extra = dict(
            prefix=trial.fingerprint(prefix),
            session=None,
            diagnosis=prior["diagnosis"],
            calls=prior["calls"],
            row=arm["attempts"][-1],
            program=arm["program"],
            modules=arm["modules"],
        )
    elif key == "F05":
        extra = trial.read(source / "operands.json")[key]
    else:
        assert key == "F04" and prefix["program"]
        extra = dict(
            prefix=trial.fingerprint(prefix),
            session=None,
            diagnosis=None,
            calls=[],
            row=None,
            program=None,
            modules=None,
        )
    rules = item["arms"]["rules"]
    item["extra"] = dict(
        rules_plus=dict(
            prefix=trial.fingerprint(rules),
            session=None,
            diagnosis=dict(probes=[], exception=None),
            calls=[],
            row=None,
            program=None,
            modules=None,
        ),
        adaptive_plus=extra,
    )
    return item, ticket


def panel():
    records, tasks, native, turns = {}, {}, {}, []
    for key in ("F04", "F05", "F09"):
        item, ticket = sample(key)
        arms = item["arms"] | {n: trial._followed(item, ticket, n, set()) for n in trial.EXTEND}
        records[key] = dict(item, arms=arms)
        # Test that a recovered public pass can still fail withheld checks.
        cases = {}
        for name, arm in arms.items():
            passed = "hidden_failed" if key == "F09" else "passed"
            status = (
                passed
                if arm["program"]
                else arm["attempts"][-1]["status"]
                if arm["attempts"]
                else "no_option"
            )
            cases[name] = trial.score.case(arm, status)
        if (extra := item["extra"]["adaptive_plus"]["row"]) and extra["turn"]:
            turns.append(extra["turn"])
        native[key] = {
            n: "no_submission" if not a["program"] else "no_changed_tests" for n, a in arms.items()
        }
        tasks[key] = dict(
            repo="project/fixture",
            target="operation",
            probes=len(item["location"]["probes"]),
            located=True,
            editable=True,
            arms=cases,
        )
    totals = {n: trial.score.metrics([t["arms"][n] for t in tasks.values()]) for n in trial.MODES}
    totals["adaptive_plus"].update(probes=1, extra_edits=2)
    totals["rules_plus"].update(probes=0, extra_edits=0)
    batch = dict(records=records)
    physical = trial.score.costs(
        dict(
            records={
                k: dict(item, arms={n: a for n, a in item["arms"].items() if n not in trial.EXTEND})
                for k, item in records.items()
            }
        )
    )
    delta = trial.score._usage(turns)
    report = dict(
        tasks=tasks,
        totals=totals,
        additional=delta,
        physical={k: physical[k] + v for k, v in delta.items()},
    )
    return batch, report, dict(tasks=native)


class IndependentAudit(TestCase):
    def recount(self, item, ticket, seen=None, sessions=None):
        policy = audit.read(audit.ROOT / "policy.json")
        stats, _ = audit.inspect(item, ticket, policy, audit.SEARCH)
        return audit._additional(
            "adaptive_plus",
            item["arms"]["adaptive"],
            item["extra"]["adaptive_plus"],
            stats["adaptive"],
            ticket,
            policy,
            sessions if sessions is not None else set(),
            seen if seen is not None else set(),
            True,
        )

    def test_prefix_is_reused_once_and_only_edits_count(self):
        for k, extra, edits, executions in [("F04", 0, 1, 1), ("F05", 1, 4, 3), ("F09", 0, 4, 4)]:
            item, ticket = sample(k)
            arm, stats, delta = self.recount(item, ticket)
            self.assertEqual(delta.get("requests", 0), extra)
            self.assertEqual(stats["edits"], edits)
            self.assertEqual(stats["executions"], executions)
            self.assertEqual(stats["corrected_public"], int(k == "F09"))
            self.assertEqual(stats["probes"], int(k == "F09"))
            self.assertEqual(arm, trial._followed(item, ticket, "adaptive_plus", set()))

    def test_inverting_a_mixed_guard_is_distinct_from_skipping_it(self):
        item, ticket = sample("F09")
        extra = item["extra"]["adaptive_plus"]
        fact = extra["diagnosis"]["probes"][0]
        fact["force"] = None
        self.assertTrue(audit._probe(fact, extra["calls"][0], ticket))
        arm = dict(interventions=display.interventions(extra))
        self.assertIn("临时反转条件", display._diagnostics(arm))
        fact["force"] = 0
        with self.assertRaises(ValueError):
            display.interventions(extra)
        with self.assertRaises(ValueError):
            audit._probe(fact, extra["calls"][0], ticket)

    def test_wrong_effects_and_reusing_the_probe_are_detected(self):
        item, ticket = sample("F09")
        for mutate in (
            lambda a: a.update(prefix="x"),
            lambda a: a["calls"].pop(),
            lambda a: a["calls"][0]["observed"][0].update(value=["value", 87]),
            lambda a: a["diagnosis"]["probes"][0].update(repaired=[1]),
            lambda a: a["row"].update(stage="edit"),
            lambda a: a["row"].update(syntax=a["diagnosis"]["probes"][0]["syntax"]),
            lambda a: a["row"].update(origin="written"),
            lambda a: a.update(modules=None),
            lambda a: a["row"].update(diagnostic="x"),
        ):
            other = deepcopy(item)
            mutate(other["extra"]["adaptive_plus"])
            with self.assertRaises(ValueError):
                self.recount(other, ticket)

    def test_extra_inference_receipt_and_session_are_unique(self):
        item, ticket = sample("F05")
        seen, sessions = set(), set()
        self.recount(item, ticket, seen, sessions)
        for a, b in [(seen, set()), (set(), sessions)]:
            with self.assertRaises(ValueError):
                self.recount(item, ticket, a, b)


class TransferView(TestCase):
    def test_filterable_diagnosis_has_no_example_text_or_turns(self):
        v = display.transfer_view(*panel())
        s = v["summary"]["adaptive_plus"]
        self.assertEqual((s["extra_edits"], s["extra_executed"], s["extra_passed"]), (2, 2, 0))
        self.assertEqual((s["branch_probes"], s["probes"]), (1, 24))
        self.assertEqual(v["physical"]["reused"], v["summary"]["adaptive"]["requests"])
        self.assertEqual(v["paired"]["adaptive"]["both"], ["F04"])
        self.assertEqual(v["paired"]["adaptive"]["adaptive_plus_only"], [])
        case = v["rows"][-1]["arms"]["adaptive_plus"]
        self.assertEqual(case["interventions"][0]["error_at"], "A:8")
        self.assertTrue(case["added"] and case["retry"])
        for label in (
            "expected",
            "actual",
            "calls",
            "session",
            "response",
            "request_sha256",
            "counterexample",
            "experiment",
            "syntax",
            "patch",
            "observed",
        ):
            self.assertNotIn('"' + label + '"', json.dumps(v))
        md = display.markdown(dict(transfer=v), extended=True)
        self.assertIn("临时进入分支", md)
        self.assertIn("独立组 C F09", md)
        self.assertIn("模型原三轮", md)
        self.assertNotIn("不复用模型答案", md)

    def test_no_extra_request_inflation_or_double_count(self):
        batch, report, native = panel()
        for k in ("requests", "tokens", "model_ms"):
            bad = deepcopy(report)
            bad["physical"][k] += 1
            with self.assertRaises(ValueError):
                display.transfer_view(batch, bad, native)

    def test_read_answers_only_after_validation(self):
        with (
            patch.object(trial, "inputs", return_value=(1, 2)),
            patch.object(trial, "read", return_value={}) as read,
            patch.object(trial, "validate", side_effect=ValueError("unsealed")),
        ):
            with self.assertRaisesRegex(ValueError, "unsealed"):
                display.transfer()
            read.assert_called_once_with(trial.EV / "frozen.json")


class TransferBrowser(views.StopViews):
    def setUp(self):
        self.doc = page.render(dict(earlier.sample(), transfer=display.transfer_view(*panel())))

    def exercise(self, browser):
        browser.set_default_timeout(3600)
        with TemporaryDirectory() as root:
            path = Path(root) / "report.html"
            path.write_text(self.doc)
            requests = []
            browser.on("request", lambda req: requests.append(req.url))
            browser.goto(path.as_uri())
            versions = browser.get_by_label("评测轮次")
            self.assertEqual(versions.input_value(), "transfer")
            control = browser.get_by_label("对照策略")
            self.assertEqual(control.input_value(), "adaptive")
            options = browser.get_by_label("筛选任务")
            rows = browser.locator(".cr-row")
            for key, n in [("added", 2), ("new_pass", 0), ("probed", 1)]:
                options.select_option(key)
                self.assertEqual(rows.count(), n)
            rows.locator("summary").click()
            self.assertIn("异常转到 A:8", rows.inner_text())
            self.assertIn("追加编辑", rows.inner_text())
            self.assertEqual(rows.locator(".cr-measures").count(), 1)
            self.assertEqual(rows.locator(".cr-trace").first.locator("ol li").count(), 4)
            for other in ("rules_plus", "rules", "guided", "adaptive"):
                control.select_option(other)
                for s in ("NaN", "undefined", "Infinity"):
                    self.assertNotIn(s, browser.locator("main").inner_text())
            self.assertTrue(browser.evaluate("document.documentElement.scrollWidth<=innerWidth+1"))
            versions.select_option("search")
            self.assertEqual(rows.count(), 2)
            self.assertEqual(requests, [path.as_uri()])
