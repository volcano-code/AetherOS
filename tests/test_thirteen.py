"""Exercise the R4-13 editor, isolation boundary and scoring without a model or Docker."""
from copy import deepcopy
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import AsyncMock, patch

from aetheros.history import thirteen as run, thirteen_score as score
from aetheros.history.thirteen_oracle import split
from aetheros.history.thirteen_cases import Case
from aetheros.workbench import anchored, local_execution
from aetheros.workbench.local_repository import Repository, functions

SOURCE = b'K = 1\n\ndef total(a, b):\n    """Sum."""\n    # signed\n    return a - b\n'
REV = "b"*40
KEY = "test.py"
CITE = list(functions(KEY, SOURCE, REV))[0][0]
OK = dict(at="4", new="return a + b")


def item():
    return run.Problem("sum", SOURCE, CITE, [[1, ["value", 2], ["value", 0]],
                                            [2, ["value", 3], ["value", 3]]], "")


def receipt(prompt, edits):
    data = dict(request_sha256=run.fingerprint(run.eleven_model.payload(prompt, run.ARM)),
                elapsed_ms=7, elapsed_ns=6500000, version="0.13.4", model=run.eleven_model.PROFILES[run.ARM][1],
                finish="stop", response=json.dumps(dict(edits=edits)),
                usage=dict(prompt_tokens=35, completion_tokens=21, total_tokens=56))
    data["sha256"] = run.fingerprint(data)
    return data


class EditorTests(unittest.TestCase):
    def test_relative_anchors_exclude_header_comments_docstring(self):
        p = item().prompt(None)
        edits = p["schema"]["properties"]["edits"]
        self.assertEqual(edits["items"]["properties"]["at"]["enum"], ["4"])
        self.assertNotIn("K = 1", p["context"])
        for bad in ("1", "2", "3", "6", "4-5"):
            turn = receipt(p, [dict(OK, at=bad)])
            self.assertEqual(anchored.response(p, turn, run.ARM)[1], "invalid_reply")

    def test_strip_label_and_comment_preserves_string(self):
        raw = dict(at="7", new="7|# why\nreturn '''ok\n#literal\n'''")
        self.assertEqual(anchored.clean(raw)["new"], "return '''ok\n#literal\n'''")
        self.assertEqual(anchored.clean(dict(at="7", new="4|a"))["new"], "4|a")

    def test_duplicate_and_empty(self):
        p = item().prompt(None)
        for edits, error in (([], "change_count"), ([OK, OK], "duplicate")):
            self.assertEqual(anchored.response(p, receipt(p, edits), run.ARM)[1], error)

    def test_stale_citation(self):
        with self.assertRaises(ValueError):
            anchored.request("sum", SOURCE.replace(b"-", b"*"), CITE)

    def test_guard_and_duplicate_module(self):
        task = item()
        p = task.prompt(None)
        seen = set()
        for new in ["import sys", "return missing", "return a - b"]:
            attempt, code = run.candidate(task, p, receipt(p, [dict(OK, new=new)]), seen)
            self.assertIsNone(code)
            self.assertTrue(attempt["error"])
        self.assertFalse(seen)
        _, good = run.candidate(task, p, receipt(p, [OK]), seen)
        self.assertIn("return a + b", good)
        attempt, other = run.candidate(task, p, receipt(p, [OK]), seen)
        self.assertIsNone(other)
        self.assertEqual(attempt["error"], "duplicate")

    def test_workbench_new_proposals_are_guarded(self):
        repo = Repository("r", REV, {KEY: SOURCE}, [], [])
        job = dict(issue="sum", citation=CITE, model=run.ARM)
        prompt = anchored.request("sum", SOURCE, CITE)
        turn = receipt(prompt, [dict(OK, new="4|return a + b")])
        with patch.object(local_execution, "read", return_value=[]), patch.object(
                local_execution, "infer", new=AsyncMock(return_value=turn)) as model:
            result = local_execution.propose(repo, job)
        model.assert_awaited_once_with(prompt, run.ARM)
        self.assertEqual(result["edits"], [OK])
        self.assertEqual(result["editor"], "anchored-v1")
        self.assertIn(b"return a + b", local_execution.render(repo, CITE, result["edits"])[0])


class TrialTests(unittest.IsolatedAsyncioTestCase):
    def test_grade_excludes_invalid_and_fails_closed_on_heldout_mismatch(self):
        data = json.loads((run.EVIDENCE/"plan.json").read_bytes())
        turn = receipt(item().prompt(None), [OK])
        invalid = dict(turn=turn, error="compile_error")
        results = {k: [invalid, invalid] for k in run.CASES}
        session = dict(arm="q8", removed=True, exited=True, version=turn["version"], session_sha256="f"*64)
        frozen = dict(plan=run.fingerprint(data), results=results, session=session)
        entry = data["controls"]["F01"]
        correct = [entry["after"][i] for i in entry["public"]]
        results["F01"] = [dict(turn=turn, module="d"*64, error=None, public=correct)]
        hidden = [entry["after"][i] for i in entry["hidden"]]
        grades = dict(frozen=run.fingerprint(frozen), tests={"F01": hidden.copy()})
        report = score.report(data, frozen, grades)
        self.assertEqual(report["totals"]["tasks"], 20)
        self.assertEqual(report["totals"]["passed"], 1)
        self.assertEqual(report["totals"]["calls"], 39)
        self.assertEqual(report["totals"]["executable"], 1)
        grades["tests"]["F01"][0] = ["error", "TypeError"]
        self.assertEqual(score.report(data, frozen, grades)["totals"]["passed"], 0)
        for wrong in ({}, {"F01": hidden, "F02": []}, {"F01": hidden[1:]}):
            with self.assertRaises(ValueError):
                score.report(data, frozen, dict(grades, tests=wrong))

    def test_repeated_output_is_not_a_second_execution(self):
        task = item()
        p = task.prompt(None)
        attempt, _ = run.candidate(task, p, receipt(p, [OK]), set())
        run.compare(task, attempt, [["value", 0], ["value", 3]])
        duplicate = deepcopy(attempt)
        duplicate["turn"] = receipt(task.prompt(run.feedback(attempt)), [OK])
        with self.assertRaises(ValueError):
            score.audit_history(task, [attempt, duplicate])

    def test_disjoint_split_and_no_duplicate_inputs(self):
        before, after = list(range(10)), list(range(10))
        after[:4] = [11, 12, 13, 14]
        pub, held = split(Case("", before, ""), before, after)
        self.assertEqual(pub, [0, 1, 4])
        self.assertEqual(held, [2, 3, 5, 6, 7, 8, 9])
        for rows in [[1]*10, before[:8]]:
            with self.assertRaises(ValueError):
                split(Case("", rows, ""), before, after)
        with self.assertRaises(ValueError):
            split(Case("", before, ""), before, before)

    def test_recorded_tasks_and_protocol(self):
        data = json.loads((run.EVIDENCE/"plan.json").read_bytes())
        run.validate(data)
        self.assertEqual(sum(len(x["hidden"]) for x in data["controls"].values()), 156)
        data["controls"]["F03"]["hidden"].append(0)
        with self.assertRaises(ValueError):
            run.validate(data)

    def test_only_public_checks_are_dispatched(self):
        task = run.tasks()[0]
        entry = dict(parent=dict(source="a"), public=[0], hidden=[1],
                     before=["observed", "private1"], after=["expected", "private2"])
        with patch.object(run, "function", return_value=("def f():\n    pass", entry["parent"])):
            problem = run.problem({"ComfyUI": "."}, task, entry)
        self.assertEqual(len(problem.examples), 1)
        self.assertNotIn("private", str(problem.examples))
        with patch.object(run, "observe") as execute:
            problem.run("candidate")
            self.assertEqual(execute.call_args.args[2], [run.CASES["F01"].rows[0]])

    async def test_execution_recovery_and_no_third_call(self):
        task = item()
        prompts = []

        async def complete(prompt):
            prompts.append(prompt)
            return receipt(prompt, [dict(OK, new="return a * b") if len(prompts) == 1 else OK])

        with TemporaryDirectory() as tmp, patch.object(task, "run", side_effect=[
                [["value", 1], ["value", 1]], [["value", 2], ["value", 3]]]):
            history = await run.solve(task, complete, Path(tmp))
            with self.assertRaises(FileExistsError):
                await run.solve(task, complete, Path(tmp))
        self.assertEqual(len(prompts), 2)
        self.assertIn("failed_checks", prompts[1]["context"])
        self.assertTrue(history[0]["failures"][1]["regression"])
        self.assertIn("return a + b", score.audit_history(task, history))
        for bad in [history[:1], history*2, history[::-1]]:
            with self.assertRaises(ValueError):
                score.audit_history(task, bad)
        forged = deepcopy(history)
        forged[0]["public"][0][1] = 2
        with self.assertRaises(ValueError):
            score.audit_history(task, forged)

    async def test_stop_on_public_success(self):
        task = item()
        complete = AsyncMock(return_value=receipt(task.prompt(None), [OK]))
        with TemporaryDirectory() as tmp, patch.object(task, "run", return_value=[x[1] for x in task.examples]):
            history = await run.solve(task, complete, Path(tmp))
        complete.assert_awaited_once()
        self.assertIsNone(history[0]["error"])
        with self.assertRaises(ValueError):
            score.audit_history(task, history*2)
