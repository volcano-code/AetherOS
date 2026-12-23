"""Synthetic path, edit and replay tests with no inference or external processes."""
import asyncio
from copy import deepcopy
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest
from unittest.mock import patch
from uuid import uuid4

from aetheros.history import function_search, path_agent as agent, path_patch, path_search, path_trace
from aetheros.history.pair_agent import View
from aetheros.history.snapshot import digest
from test_repair_v2 import SMALL, evidence
from test_repair_v4 import PIN, Fake, receipt
from test_ten_agent import turn


def trace_for(parent):
    line = [SMALL.target, "add", 1, 2, "line"]
    return dict(run_id=str(uuid4()), public_sha256=parent["collection_sha256"],
                duration_ms=0, backend=parent["backend_digest"], paths=[[line], [line.copy()]],
                outputs=[e["actual"] for e in parent["examples"]])


def edit(old, new):
    return {"find": old, "replace": new}


def answer(replacement, **fields):
    return dict(cause="Recalculate the total.", edits=[edit("a - b", replacement)], **fields)


class PublicPaths(unittest.TestCase):
    def setUp(self):
        self.parent = receipt(["-1", "1"])
        self.trace = trace_for(self.parent)

    def test_capture_uses_only_public_inputs_and_fixture_files(self):
        case = SimpleNamespace(examples={"public": [([2, 3], 5), ([1, 0], 1)],
                                         "private": [([99, 99], 198)]},
                               script="def call(x): return sum(x)", stubs={"fixture.py": b""})
        for row in self.parent["examples"]:
            row["input"] = "[" + row["input"] + "]"
        values = list(zip(self.trace["outputs"], self.trace["paths"], strict=True))
        meta = dict(run_id=str(uuid4()), duration_ms=1)
        with patch.object(path_trace.runner, "execute", return_value=(values, meta)) as runner:
            trace = path_trace.capture(case, SMALL, self.parent)
            self.assertTrue(path_trace.inspect_trace(SMALL, self.parent, trace, set()))
            _, files, target = runner.call_args.args
            self.assertEqual(target, SMALL.target)
            self.assertEqual(files[target], SMALL.files[target])
            self.assertIn("fixture.py", files)
            self.assertNotIn("src/helper.py", files)
            self.assertNotIn(b"99", files["independent.py"])
            self.parent["examples"].reverse()
            with self.assertRaisesRegex(ValueError, "unexpected public inputs"):
                path_trace.capture(case, SMALL, self.parent)
            runner.assert_called_once()

    def test_failed_path_outranks_lexical_match_unless_reproduction_drifted(self):
        task = View(SMALL.files, SMALL.revision, "difference helper", SMALL.target)
        helper = ["src/helper.py", "difference", 1, 2, "line"]
        self.trace["paths"][1] = [helper]
        hit = path_trace.locate(task, self.parent, self.trace)
        self.assertEqual(hit["selected"]["path"], SMALL.target)
        self.assertTrue(hit["used_trace"])
        self.assertEqual(hit["paths"], [[2], []])
        self.trace["paths"][0].append(helper)
        self.trace["paths"][0].append([SMALL.target, "add", 1, 2, "exception"])
        self.assertEqual(path_trace.locate(task, self.parent, self.trace)["selected"]["symbol"], "add")
        self.trace["outputs"][0] = "unexpected"
        fallback = path_trace.locate(task, self.parent, self.trace)
        self.assertFalse(fallback["consistent"])
        self.assertFalse(fallback["used_trace"])
        self.assertEqual(fallback["paths"], [])
        self.assertEqual(fallback["selected"]["symbol"], "difference")
        flow = agent.plan("Mock", task, self.trace, self.parent, PIN)
        self.assertEqual(next(flow)["stage"], "read")
        with self.assertRaises(StopIteration) as end:
            flow.send(None)
        decision, diff = end.exception.value
        self.assertEqual(decision["status"], "off_scope")
        self.assertIsNone(diff)

    def test_trace_scope_budget_identity_and_collection(self):
        line = self.trace["paths"][0][0]
        seen = set()
        path_trace.inspect_trace(SMALL, self.parent, self.trace, seen)
        with self.assertRaises(ValueError):
            path_trace.inspect_trace(SMALL, self.parent, self.trace, seen)
        for change in [dict(public_sha256="0"*64), dict(duration_ms=True), dict(backend="other"),
                       dict(paths=[[line]*61, []]), dict(outputs=[]),
                       dict(paths=[[["src/absent.py", "add", 1, 2, "line"]], []]),
                       dict(paths=[[[SMALL.target, "add", 2, 1, "line"]], []]),
                       dict(paths=[[[SMALL.target, "add", 1, 2, "return"]], []])]:
            with self.subTest(change=change), self.assertRaises(ValueError):
                path_trace.inspect_trace(SMALL, self.parent, dict(self.trace, **change), set())


class AnchorEdits(unittest.TestCase):
    source = (b"def normalize(value):\n    if value is None:\n        return ''\n"
              b"    if not value:\n        return ''\n    return value.upper()\n"
              b"\ndef other(value):\n    return value.upper()\n")

    def setUp(self):
        self.cite = function_search.search({"src/text.py": self.source}, digest(self.source),
                                           "normalize value")[0]

    def test_disjoint_anchors_against_original_and_indent_nested_returns(self):
        first = edit("if value is None:\n    return ''", "if value is None:\n    return None")
        second = edit("value.upper()", "value.strip().lower()")
        third = edit("if not value:\n    return ''", "if not value:\n    empty = ''\n    return empty")
        updated, diff, changes = path_patch.render(self.source, self.cite, [second, third, first])
        self.assertEqual(updated, (
            b"def normalize(value):\n    if value is None:\n        return None\n"
            b"    if not value:\n        empty = ''\n        return empty\n"
            b"    return value.strip().lower()\n\ndef other(value):\n    return value.upper()\n"))
        self.assertEqual([x["at"] for x in changes], ["6", "4", "2"])
        self.assertEqual(path_patch.render(self.source, self.cite, [first, second, third])[:2],
                         (updated, diff))

    def test_reject_entire_edit_set_when_one_anchor_is_invalid(self):
        first = edit("value.upper()", "value.strip()")
        for item, reason in [(edit("return ''", "return None"), "ambiguous_anchor"),
                             (edit("value.strip()", "value.lower()"), "anchor_not_found"),
                             (edit("return value.upper()", "return value"), "overlap"),
                             (edit("if not value:", "if missing:"), "unknown_or_shadowed_name"),
                             (edit("if not value:", "if ("), "compile_error"),
                             (edit("if not value:", "while value:"), "new_iteration")]:
            with self.subTest(reason=reason), self.assertRaisesRegex(ValueError, reason):
                path_patch.render(self.source, self.cite, [first, item])

    def test_failed_line_and_edit_focus_prioritize_alternative_anchors(self):
        source = (b"def segment(data, left, right):\n    if left:\n"
                  b"        return data[left:]\n    return data[:right]\n")
        cite, = function_search.search({"src/segment.py": source}, digest(source), "segment data")

        def order(feedback, focus):
            fixes = path_search.alternatives(source, cite, "segment data", feedback, focus)
            return [info["changes"][0]["at"] for info, _, _ in fixes if info["rule"] == "inclusive_slice"]

        self.assertEqual(order({4}, set()), ["4", "4", "3", "3"])
        self.assertEqual(order({4}, {3}), ["3", "3", "4", "4"])


class PathAgent(unittest.TestCase):
    def setUp(self):
        self.parent = receipt(["-1", "1"])
        self.trace = trace_for(self.parent)
        self.enterContext(patch.object(agent.evidence_read, "read", side_effect=evidence))
        self.prompts = []

    def collect(self, *answers, case=None):
        seq = iter(answers)

        async def complete(request):
            self.prompts.append(request)
            return turn(request, next(seq))

        with TemporaryDirectory() as folder:
            job = Path(folder)/"job"
            row = asyncio.run(agent.run(case or Fake(), None, self.trace, self.parent, PIN, job, complete))
            saved = json.loads((job/"row.json").read_bytes())
            self.assertEqual(saved, row)
            return saved

    def test_regression_feedback_requires_newly_failing_row_and_original_source(self):
        case = Fake()
        with patch.object(case, "probe", side_effect=[receipt(["5", "error:ValueError"]),
                                                      receipt(["5", "1"])]):
            row = self.collect(answer("a + (b or int(''))"), answer("a + b", bad_row="2"), case=case)
        self.assertEqual([e["stage"] for e in row["events"]], ["read", "edit", "probe", "correct", "probe"])
        first, second = self.prompts
        self.assertEqual(second["schema"]["properties"]["bad_row"]["enum"], ["2"])
        context = second["context"]
        self.assertEqual(context["original"], first["context"]["original"])
        self.assertEqual(context["public"][0]["executed_relative_lines"], [2])
        self.assertEqual(context["failed_attempt"]["reason"], "regression")
        self.assertTrue(context["failed_attempt"]["executed"])
        self.assertIn("b or int", context["failed_attempt"]["previous"])
        self.assertEqual(context["evidence"][1]["actual"], "error:ValueError")
        self.assertEqual(context["evidence"][1]["expected"], "1")
        self.assertNotIn("collection_sha256", str(context))
        wrong = turn(second, answer("a + b", bad_row="1"))
        self.assertEqual(agent.model.verify(second, wrong), (None, "invalid_reply"))
        self.assertEqual(row["decision"]["status"], "proposed")
        self.assertEqual([op["origin"] for op in row["decision"]["attempts"]], ["edit", "correct"])

    def test_rejected_anchor_gets_no_fabricated_execution_feedback(self):
        row = self.collect(dict(cause="bad anchor", edits=[edit("a + b", "a")]), answer("a + b"))
        prompt = self.prompts[-1]
        failure = prompt["context"]["failed_attempt"]
        self.assertFalse(failure["executed"])
        self.assertEqual(failure["reason"], "anchor_not_found")
        self.assertNotIn("evidence", prompt["context"])
        self.assertNotIn("bad_row", prompt["schema"]["properties"])
        self.assertEqual([x["probe"] for x in row["decision"]["attempts"]], [None, 1])

    def test_equivalent_repair_not_reexecuted_operator_finds_alternative(self):
        row = self.collect(answer("a"), answer("(a)", bad_row="1"))
        attempts = row["decision"]["attempts"]
        self.assertEqual(attempts[1]["reason"], "duplicate_ast")
        self.assertIsNone(attempts[1]["probe"])
        self.assertEqual(attempts[-1]["origin"], "operator")
        self.assertEqual(attempts[-1]["status"], "proposed")
        probes = [op["candidate_sha256"] for op in attempts if op["probe"]]
        self.assertEqual(len(set(probes)), len(probes))

    def test_alternative_limit_counts_only_fresh_candidates(self):
        cite = path_trace.locate(SMALL, self.parent, self.trace)["selected"]

        def alternatives(*args):
            for expr in ("(a)", "a + 1", "a + b"):
                module, diff, changes = path_patch.render(SMALL.files[SMALL.target], cite, [edit("a - b", expr)])
                yield dict(rule="synthetic", changes=changes), module, diff

        with patch.object(path_search, "alternatives", alternatives), patch.object(path_search, "LIMIT", 1):
            row = self.collect(answer("a"), answer("b", bad_row="1"))
        attempts = row["decision"]["attempts"]
        self.assertEqual([op["probe"] for op in attempts], [1, 2, 3])
        self.assertEqual(attempts[-1]["operation"]["changes"][0]["new"], "return a + 1")
        self.assertEqual(row["decision"]["status"], "public_failed")

    def test_no_authorization_for_alternatives_from_abstentions(self):
        stop = dict(cause="insufficient evidence", edits=[])
        with patch.object(path_search, "alternatives") as alternatives:
            row = self.collect(stop, stop)
            alternatives.assert_not_called()
        self.assertEqual(row["decision"]["reason"], "abstained")
        self.assertFalse(any(e["stage"] == "probe" for e in row["events"]))

    def test_replay_binds_selection_trace_grant_and_observations(self):
        row = self.collect(answer("a"), answer("a + b", bad_row="1"))
        audit = []
        diff = agent.replay(SMALL, self.parent, PIN, row, set(),
                            lambda req, event, patch: audit.append((req["proposal"]["patch_sha256"], digest(patch))))
        self.assertEqual(len(audit), 2)
        self.assertTrue(all(expected == observed for expected, observed in audit))
        self.assertIn(b"+    return a + b", diff)
        for field in ("paths", "observations", "grant", "prompt", "selected", "extra", "missing", "run_id"):
            bad = deepcopy(row)
            events = bad["events"]
            if field == "paths":
                bad["trace"]["paths"][0] = []
            elif field == "observations":
                events[2]["public"]["examples"][0]["actual"] = "9"
            elif field == "grant":
                events[2]["grant"]["status"] = "denied"
            elif field == "prompt":
                events[3]["input_sha256"] = "0"*64
            elif field == "selected":
                bad["decision"]["selected"]["symbol"] = "difference"
            elif field == "extra":
                events.append(deepcopy(events[-1]))
            elif field == "missing":
                events.pop()
            else:
                events[2]["public"]["run_id"] = bad["trace"]["run_id"]
            with self.subTest(field=field), self.assertRaises(ValueError):
                agent.replay(SMALL, self.parent, PIN, bad, set())
