"""A single pytest item may have subtest reports. Never accept unexplained duplicates."""

from copy import deepcopy
import json
from types import SimpleNamespace
import unittest

from aetheros.workbench import native_probe, native_tests, subtest_events
from scripts import aetheros_causal_subtests as audit


def event(sub=True, status="passed", **params):
    cls = type("SubtestReport", (), {"__module__": "_pytest.subtests"}) if sub else SimpleNamespace
    obj = cls()
    obj.when = "call"
    obj.nodeid = "tests/test_items.py::Case::test_values"
    obj.skipped = status == "skipped"
    obj.outcome = status
    if sub:
        obj.context = SimpleNamespace(msg=None, kwargs=params)
    return obj


def summarize(*events, exit=0):
    capture = subtest_events.adapt(native_probe.Capture)()
    capture.items = [event().nodeid]
    for message in events:
        capture.pytest_runtest_logreport(message)
    raw = dict(vars(capture), exit=exit, pytest="9.2.0")
    return raw, native_tests._summary(raw)


class Subtests(unittest.TestCase):
    def test_no_raw_arguments_or_messages_and_input_identity_is_stable(self):
        a = event(iterable=["unpublished"], k=2)
        a.context.msg = "private diagnostic"
        b = event(k=3, iterable=[])
        root = event(False)
        raw, summary = summarize(a, b, root)
        self.assertEqual((summary["total"], summary["failed"]), (3, 0))
        self.assertNotIn("unpublished", json.dumps(raw))
        self.assertNotIn("private diagnostic", json.dumps(raw))
        self.assertEqual(summarize(b, a, root)[1], summary)
        self.assertNotEqual(
            summarize(event(k=True), root)[1]["suite"], summarize(event(k=1), root)[1]["suite"]
        )

    def test_retain_failures_and_fail_closed_on_missing_or_duplicate_reports(self):
        root = event(False)
        a = event(status="failed", value=1)
        _, summary = summarize(a, root, exit=1)
        self.assertEqual((summary["total"], summary["failed"]), (2, 1))
        self.assertEqual(summarize(event(status="skipped", k=1), root)[1]["status"], "inconclusive")
        for reports in ((root, root), (a, a, root), (a,), (event(value=object()), root)):
            with self.assertRaises((ValueError, TypeError)):
                summarize(*reports, exit=1)
        with self.assertRaises(ValueError):
            summarize(a, root, exit=0)

    def test_supplement_needs_same_sources_and_matching_suite_in_a_separate_environment(self):
        before = native_tests.HARNESS
        runner = audit.adapted()
        self.assertNotEqual(runner.HARNESS, before)
        self.assertEqual(native_tests.HARNESS, before)
        traces = {
            k: dict(environment="official", source=k, backend="locked", image="fixed")
            for k in audit.SIDES
        }
        runs = {
            k: dict(
                v,
                status="completed",
                environment="supplement",
                suite="one",
                pytest="9.2.0",
                total=17,
                failed=int(k == "parent"),
                skipped=0,
            )
            for k, v in traces.items()
        }
        self.assertEqual(set(audit.inspect(runs, traces, "method").values()), {"passed"})
        for change in (
            lambda r: r.pop("rules"),
            lambda r: r["guided"].update(source="reference"),
            lambda r: r["ordered"].update(environment="official"),
            lambda r: r["rules"].update(suite="other"),
            lambda r: r["parent"].update(total=16),
            lambda r: r["reference"].update(skipped=1),
        ):
            bad = deepcopy(runs)
            change(bad)
            with self.assertRaises(ValueError):
                audit.inspect(bad, traces, "method")
        runs["guided"].update(failed=1)
        self.assertEqual(audit.inspect(runs, traces, "method")["guided"], "failed")

    def test_only_augments_known_subtest_events_on_collected_items(self):
        root = event(False)
        self.assertEqual(summarize(root)[1]["total"], 1)
        unknown = event(k=1)
        unknown.nodeid = "uncollected"
        with self.assertRaises(ValueError):
            summarize(unknown, root)
        fake = event(False)
        fake.context = event(k=1).context
        with self.assertRaises(ValueError):
            summarize(fake, root)
