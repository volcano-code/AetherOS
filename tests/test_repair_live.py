"""Exercise the opt-in live workbench with synthetic agent events and test receipts."""

from copy import deepcopy
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Event, Thread
from types import SimpleNamespace
import unittest
from unittest.mock import AsyncMock, Mock, patch
from uuid import uuid4

from aetheros.approvals import ApprovalError
from aetheros.workbench import repair_live as live


BINDING = "b" * 64
PATCH = b"synthetic patch"
MODULE = b"return a + b\n"
TREE = "f" * 40


def results():
    # Build receipts for the real grade validator. No Docker methods are dispatched.
    backend = live.study.DockerTestBackend(live.study.PYTEST_IMAGE).digest
    return [
        dict(suite=suite, run_id=str(uuid4()), backend_digest=backend, collection_sha256=label * 64,
             observed_sha256="d" * 64, revision="a" * 64, matched=1, total=1, duration_ms=1)
        for suite, label in (("regression", "1"), ("independent", "2"))
    ]


def turn(stage, **answer):
    return dict(stage=stage, turn=dict(response=json.dumps(answer),
                                        metrics=dict(usage=dict(total_tokens=15))))


def trajectory():
    old = dict(status="invalid", reason="changed_call", patch_sha256=None, candidate_sha256=None)
    final = dict(old, reason="duplicate_edit")
    return dict(case="Q1", reused=0, proposal=dict(attempts=[old, final]), events=[
        dict(stage="read", proof=[{}]),
        turn("edit", action="edit", replacement="wrong"),
        turn("rethink", failed_assumption="错误假设", evidence="验证结果",
             alternative="修改输入", witness="2"),
        dict(stage="read", proof=[{}, {}]),
        turn("correct", action="keyword", keyword="scale", replacement="2"),
    ])


class LiveRepairTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(TemporaryDirectory()))
        for name in ("one", "two"):
            (self.root / name).mkdir()
        self.principal = SimpleNamespace(owner_id="demo:operator")
        self.credentials = Mock()
        self.service = live.RepairLive(self.credentials, self.root)
        self.case = SimpleNamespace(
            key="Q1", directory=lambda root: root / "one", inputs=Mock(return_value="source"),
            apply=Mock(return_value=(TREE, MODULE)), judge_files=Mock(return_value=(b"fixed", None)),
            assess=Mock(side_effect=lambda *_: results()),
        )
        peer = SimpleNamespace(key="Q2", directory=lambda root: root / "two")
        self.enterContext(patch.object(live.study.holdout, "cohort", return_value=[self.case, peer]))
        self.parent = dict(examples=[{"passed": False}])
        plan = dict(controls={"Q1": dict(public={"parent": self.parent}, fixed=results())})
        self.plan = self.enterContext(patch.object(live.study, "approved_plan", return_value=plan))
        self.enterContext(patch.object(live.study, "validate_controls"))
        self.row = trajectory()
        self.patches = [None, None]

        async def simulate(case, repo, parent, approved, path, *, progress):
            for i, event in enumerate(self.row["events"]):
                progress(event, i)
            return self.row

        self.agent = SimpleNamespace(
            binding=Mock(return_value=BINDING), run=AsyncMock(side_effect=simulate),
            replay=Mock(return_value=(self.row["proposal"], self.patches)),
        )
        self.enterContext(patch.object(live, "_agent", return_value=self.agent))
        self.threads = []

        def capture(**kwargs):
            worker = Thread(**kwargs)
            self.threads.append(worker)
            return worker

        self.enterContext(patch.object(live, "Thread", side_effect=capture))

    def run_one(self):
        initial = self.service.submit(self.principal, {"case": "Q1"})
        self.assertEqual(initial["state"], "running")
        self.threads[-1].join(3)
        self.assertFalse(self.threads[-1].is_alive())
        return self.service.snapshot(self.principal)

    def propose(self):
        self.row["proposal"]["attempts"][-1].update(
            status="proposed", reason="public_pass", patch_sha256=live.study.digest(PATCH),
            candidate_sha256=live.study.digest(MODULE),
        )
        self.patches[-1] = PATCH
        self.row["events"].append(dict(stage="probe", tree=TREE, public=dict(
            examples=[dict(passed=True, input="1,2", expected="3", actual="3")], matched=1, total=1,
        )))

    def test_non_operator_revocation_and_invalid_case_never_start(self):
        other = SimpleNamespace(owner_id="not-operator")
        with self.assertRaises(ApprovalError):
            self.service.snapshot(other)
        with self.assertRaises(ApprovalError):
            self.service.submit(other, {"case": "Q1"})
        for body in ({"case": "Q1", "command": "x"}, {"case": "Q9"}, None):
            with self.assertRaises(ApprovalError):
                self.service.submit(self.principal, body)
        self.credentials.guard.side_effect = ApprovalError("revoked", 401)
        with self.assertRaises(ApprovalError):
            self.service.submit(self.principal, {"case": "Q1"})
        self.assertFalse(self.threads)

    def test_setup_failure_allows_retry_and_does_not_leak_host_details(self):
        (self.root / "two").rmdir()
        missing = self.run_one()
        self.assertEqual(missing["status"], "setup_failed")
        self.plan.assert_not_called()
        (self.root / "two").mkdir()
        self.plan.side_effect = ValueError("private host path")
        failed = self.run_one()
        self.assertEqual((failed["state"], failed["status"]), ("failed", "setup_failed"))
        self.assertNotIn("private", str(failed))
        self.agent.run.assert_not_awaited()
        self.plan.side_effect = None
        self.assertEqual(self.run_one()["status"], "invalid")

    def test_thread_creation_failure_can_be_retried(self):
        with patch.object(live, "Thread", side_effect=RuntimeError):
            with self.assertRaises(ApprovalError):
                self.service.submit(self.principal, {"case": "Q1"})
        self.assertEqual(self.service.snapshot(self.principal)["status"], "setup_failed")
        self.assertEqual(self.run_one()["status"], "invalid")

    def test_live_replay_binds_new_strategy_and_interleaves_rejections(self):
        result = self.run_one()
        self.assertEqual((result["state"], result["status"], result["tokens"]),
                         ("failed", "invalid", 45))
        self.agent.binding.assert_called_with(live.PLAN)
        self.plan.assert_called_once_with(self.root, live.study.PUBLIC / "plan.json", live.PLAN)
        self.assertEqual(self.agent.run.await_args.args[:4], (self.case, self.root, self.parent, BINDING))
        self.assertEqual(self.agent.replay.call_args.args[:4], ("Q1", "source", self.parent, BINDING))
        steps = result["steps"]
        self.assertEqual([s["label"] for s in steps], [
            "只读取证", "首次编辑", "本次编辑结论", "复核错误假设", "只读取证", "替代编辑", "本次编辑结论", "独立判题",
        ])
        self.assertIn("函数调用", steps[2]["text"])
        self.assertIn("反例编号  2", steps[3]["code"])
        self.assertIn("scale", steps[5]["code"])
        self.assertIn("重复提交", steps[6]["text"])
        self.assertIn("未执行", steps[7]["text"])
        self.case.apply.assert_not_called()
        self.case.judge_files.assert_not_called()
        self.case.assess.assert_not_called()

    def test_follow_up_read_precedes_keyword_repair_without_separate_rethink(self):
        self.row["events"].pop(2)
        self.row["events"][-1] = turn("correct", line="7", keyword="scale", value="size",
                                     failed_assumption="原先以为入口会自动转发参数")
        result = self.run_one()
        steps = result["steps"]
        self.assertEqual(result["tokens"], 30)
        self.assertEqual([s["label"] for s in steps[2:5]], ["本次编辑结论", "只读取证", "替代编辑"])
        self.assertIn("转发参数", steps[4]["text"])
        self.assertIn("scale", steps[4]["code"])

    def test_single_statement_rethink_quotes_input_instead_of_case_number(self):
        self.row["events"][2] = turn(
            "rethink", failed_assumption="零也被当成缺失值", witness="0", alternative="只检查空值",
        )
        self.row["events"][-1] = turn("correct", replacement="return x if x is not None else 1")
        self.propose()
        result = self.run_one()
        self.assertEqual(result["status"], "passed")
        step = result["steps"][3]
        self.assertIn("反例输入  0", step["code"])
        self.assertNotIn("反例编号", step["code"])
        self.assertIn("只检查空值", step["code"])
        self.assertIn("零也被当成缺失值", step["text"])
        self.assertIn("return x", result["steps"][5]["code"])

    def test_only_public_passing_final_patch_is_graded_and_rechecked(self):
        self.propose()
        result = self.run_one()
        self.assertEqual((result["state"], result["status"]), ("passed", "passed"))
        self.assertEqual(self.case.apply.call_count, 2)
        self.case.apply.assert_called_with(self.root, PATCH, live.study.digest(MODULE))
        self.assertEqual(self.case.assess.call_count, 2)
        self.assertEqual([s["label"] for s in result["steps"][-2:]], ["独立判题", "干净复验"])

    def test_failed_private_judgment_stops_before_recheck(self):
        self.propose()
        failed = results()
        failed[-1]["matched"] = 0
        self.case.assess.side_effect = [failed]
        result = self.run_one()
        self.assertEqual(result["status"], "independent_failed")
        self.case.assess.assert_called_once_with(MODULE, None)

    def test_public_failure_must_not_be_graded_even_if_claimed_as_proposed(self):
        self.propose()
        self.row["events"][-1]["public"]["matched"] = 0
        self.assertEqual(self.run_one()["state"], "unknown")
        self.case.apply.assert_not_called()
        self.case.judge_files.assert_not_called()

    def test_changed_binding_or_replay_cannot_reach_tests(self):
        self.propose()
        self.agent.binding.side_effect = [BINDING, "a" * 64]
        self.assertEqual(self.run_one()["state"], "unknown")
        self.agent.replay.assert_not_called()
        self.case.assess.assert_not_called()

    def test_reused_turns_cannot_be_reported_as_fresh_local_execution(self):
        self.propose()
        self.row["reused"] = 1
        self.assertEqual(self.run_one()["state"], "unknown")
        self.case.assess.assert_not_called()

    def test_mismatched_replay_is_blocked_before_private_judgment(self):
        self.propose()
        self.agent.replay.return_value = ({"attempts": []}, [])
        self.assertEqual(self.run_one()["state"], "unknown")
        self.case.judge_files.assert_not_called()

    def test_running_and_uncertain_jobs_block_duplicate_execution(self):
        started, release = Event(), Event()

        async def interrupt(*args, progress):
            progress(deepcopy(self.row["events"][1]), 1)
            started.set()
            release.wait(3)
            raise RuntimeError("private host path")

        self.agent.run.side_effect = interrupt
        self.service.submit(self.principal, {"case": "Q1"})
        try:
            self.assertTrue(started.wait(2))
            with self.assertRaises(ApprovalError):
                self.service.submit(self.principal, {"case": "Q1"})
        finally:
            release.set()
            self.threads[-1].join(3)
        result = self.service.snapshot(self.principal)
        self.assertEqual(result["state"], "unknown")
        self.assertEqual(result["tokens"], 15)
        self.assertIn("执行结果待核实", result["steps"][-1]["label"])
        self.assertNotIn("private", str(result))
        with self.assertRaises(ApprovalError):
            self.service.submit(self.principal, {"case": "Q1"})
        self.agent.run.assert_awaited_once()
