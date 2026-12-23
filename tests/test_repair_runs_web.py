"""Exercise the authenticated read-only repair replay without running a model."""

import asyncio
from copy import deepcopy
from hashlib import sha256
import json
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

from aetheros.approvals import ApprovalError
from aetheros.approvals.web import ApprovalWebApp
from aetheros.workbench import repair_runs, repair_view
from test_approval_web import Inbox, ORIGIN, exchange


def sample():
    initial = {
        "arm": "A", "label": "首次编辑", "status": "independent_failed",
        "selected": "add", "tokens": 101, "elapsed_ms": 25,
        "steps": [{"label": "初始假设", "text": "尝试取绝对值。"}],
        "after": [
            {"suite": "regression", "matched": 1, "total": 1, "private": "local"},
            {"suite": "independent", "matched": 1, "total": 2},
        ],
        "clean": [],
    }
    final = deepcopy(initial)
    final.update(arm="B", label="最终提交", status="passed", tokens=181, elapsed_ms=90)
    final["steps"] = [
        {"label": "执行反馈", "text": "负数用例未通过。", "prompt": "local"},
        {"label": "替代方案", "text": "保留符号。", "code": "-return abs(a+b)\n+return a+b"},
    ]
    final["after"][1]["matched"] = 2
    final["clean"] = deepcopy(final["after"])
    final["clean"][1].update(duration_ms=90, run_id="local")
    return {
        "version": "R4-09", "index_sha256": "b" * 64,
        "cases": [{"key": "Q1", "repo": "example/arithmetic", "title": "保留符号",
                   "issue": "允许和为负数。", "runs": [initial, final]}],
    }


class RepairReplayTests(unittest.TestCase):
    def setUp(self):
        self.inbox = Inbox()
        self.inbox.credentials.guard = Mock()
        self.flows = SimpleNamespace(credentials=self.inbox.credentials)
        self.app = ApprovalWebApp(self.inbox, origin=ORIGIN, workflows=self.flows)
        self.read = self.enterContext(patch.object(repair_runs, "_read"))
        self.enterContext(patch.object(repair_runs, "DATA_SHA256"))
        self.pin(sample())

    def pin(self, data):
        self.read.return_value = json.dumps(data).encode()
        repair_runs.DATA_SHA256 = sha256(self.read.return_value).hexdigest()

    def get(self, path="/api/repair-runs", expected=200, **kwargs):
        status, headers, raw, _ = asyncio.run(exchange(self.app, path=path, **kwargs))
        self.assertEqual(status, expected)
        self.assertIn(b"no-store", headers[b"cache-control"])
        self.assertNotIn(b"local", raw)
        return json.loads(raw)

    def test_read_and_recount_rebuild_both_stages_without_private_fields(self):
        data = sample()
        reuse = deepcopy(data["cases"][0])
        reuse.update(key="Q2", repo="example/reuse")
        first, final = reuse["runs"]
        first.update(deepcopy(final), arm="A", label="首次编辑")
        data["cases"].append(reuse)
        self.pin(data)
        result = self.get()
        self.assertEqual(result["totals"], {
            "A": {"passed": 1, "total": 2, "tokens": 282, "elapsed_ms": 115},
            "B": {"passed": 2, "total": 2, "tokens": 362, "elapsed_ms": 180},
        })
        self.assertEqual(result["data_sha256"], repair_runs.DATA_SHA256)
        self.assertEqual(result["index_sha256"], data["index_sha256"])
        steps = result.pop("cases")[0]["runs"][1]["steps"]
        self.assertIn("+return a+b", steps[1]["code"])
        self.assertEqual(self.get("/api/repair-runs/recount"), result)
        self.assertEqual(self.read.call_count, 2)
        self.assertEqual(self.inbox.credentials.guard.call_count, 2)
        self.assertEqual((self.inbox.decisions, self.inbox.executions), (0, 0))

    def test_unknown_tokens_and_unjudged_stage_are_not_counted_as_success(self):
        data = sample()
        first, final = data["cases"][0]["runs"]
        first.update(tokens=None, after=[], status="invalid")
        final.update(tokens=None, status="recheck_failed", clean=[])
        self.pin(data)
        result = self.get()
        for stage in result["totals"].values():
            self.assertEqual(stage["passed"], 0)
            self.assertIsNone(stage["tokens"])

    def test_judging_and_clean_retest_cannot_reuse_any_run_identifier(self):
        data = sample()
        final = data["cases"][0]["runs"][1]
        rows = final["after"] + final["clean"]
        for i, row in enumerate(rows):
            row["run_id"] = f"run-{i}"
        self.pin(data)
        self.assertEqual(self.get()["totals"]["B"]["passed"], 1)
        for i, j in ((0, 1), (0, 2), (1, 3), (0, 3), (2, 3)):
            with self.subTest(pair=(i, j)):
                rows[j]["run_id"] = rows[i]["run_id"]
                self.pin(data)
                self.get(expected=503)
                self.get("/api/repair-runs/recount", expected=503)
                rows[j]["run_id"] = f"run-{j}"

    def test_review_and_synthetic_steps_are_unscored_public_projections(self):
        data = sample()
        for run in data["cases"][0]["runs"]:
            run.update(status="invalid", after=[], clean=[])
        self.pin(data)
        original = self.get()
        self.assertNotIn("review", original)
        self.assertNotIn("synthetic", original)
        step = dict(label="隔离测试", text="通过", code="+return a+b",
                    status="passed", tokens=1000, private="local")
        for extra in ({"review": {"Q1": [step]}}, {"synthetic": [step]},
                      {"review": {"Q1": [step]}, "synthetic": [step]}):
            self.pin(data | extra)
            current = self.get()
            recount = self.get("/api/repair-runs/recount")
            self.assertEqual(current["cases"], original["cases"])
            self.assertEqual(current["totals"], original["totals"])
            self.assertEqual(current["totals"]["B"]["passed"], 0)
            self.assertEqual(recount["totals"], original["totals"])
            for key in extra:
                self.assertNotIn(key, recount)
                rows = current[key]["Q1"] if key == "review" else current[key]
                self.assertEqual(rows, [dict(label="隔离测试", text="通过", code="+return a+b")])

    def test_rejects_changed_case_binding_or_invalid_supplemental_step(self):
        for extra in ({"review": {"Q2": []}}, {"review": {}}, {"review": {"Q1": ["bad"]}},
                      {"synthetic": [{"label": "", "text": "invalid"}]},
                      {"synthetic": [{"label": "test", "text": "test", "code": 0}]}):
            self.pin(sample() | extra)
            self.get(expected=503)
            self.get("/api/repair-runs/recount", expected=503)

    def test_structure_rejection_is_visible_on_the_correct_attempt(self):
        row = {"proposal": {"matches": [], "selected": None, "attempts": [
            {"reason": "changed_call"}, {"reason": "compile_error"}]},
            "events": [{"stage": "rethink", "turn": {"response": json.dumps({
                "failed_assumption": "原假设", "evidence": "修改调用", "alternative": "修改输入",
            })}}]}
        metrics = dict(status="invalid", elapsed_ms=1, attempts=1, confirmed=1,
                       usage={"total_tokens": 12})
        plan = {"protocol": {"cases": [{"key": "Q1", "repository": "a/b", "issue": "加法"}]},
                "controls": {"Q1": {"public": {"parent": {"examples": []}}}}}
        report = {"rows": [{"first": metrics, "final": metrics}], "grades": [None]}
        view = repair_view.render(plan, {"rows": [row]}, report, "b" * 64)
        self.pin(view)
        first, final = self.get()["cases"][0]["runs"]
        self.assertIn("函数调用", first["steps"][-1]["text"])
        self.assertIn("编译", final["steps"][-1]["text"])
        self.assertIn("原假设", final["steps"][-2]["text"])
        for reason in ("line_range", "invalid_code", "body_only", "scope_change", "duplicate_edit"):
            self.assertRegex(repair_view.REASONS[reason], "[一-鿿]")

    def test_authentication_and_read_only_routes(self):
        for endpoint in ("/api/repair-runs", "/api/repair-runs/recount"):
            self.get(endpoint, token=None, expected=401)
            self.get(endpoint, method="POST", expected=405)
            self.get(endpoint, query=b"file=mine", expected=400)
            self.get(endpoint, body=b"{}", expected=400)
            self.get(endpoint + "/Q1", expected=404)
        self.read.assert_not_called()
        self.inbox.credentials.guard.side_effect = ApprovalError("credential_revoked", 401)
        self.get(expected=401)
        self.app = ApprovalWebApp(self.inbox, origin=ORIGIN)
        self.get(expected=404)
        self.get("/api/repair-runs/recount", expected=404)

    def test_live_execution_requires_separate_host_opt_in_and_an_authorized_case(self):
        endpoint = "/api/repair-live"
        post = {"method": "POST", "body": b'{"case":"Q2"}'}
        self.assertEqual(self.get(endpoint), {"enabled": False})
        self.get(endpoint, token=None, expected=401)
        self.get(endpoint, **post, expected=403)
        live = Mock()
        live.snapshot.return_value = {"enabled": True, "state": "idle"}
        live.submit.return_value = {"enabled": True, "state": "running", "case": "Q2"}
        self.app = ApprovalWebApp(
            self.inbox, origin=ORIGIN, workflows=self.flows, repair_live=live,
        )
        self.get(endpoint, token=None, expected=401, **post)
        self.get(endpoint, headers=[(b"origin", None)], expected=403, **post)
        self.get(endpoint, query=b"file=x", expected=400, **post)
        for bad in (b"null", b"[]", b"{}", b'{"case":1}', b'{"case":"Q02"}',
                    b'{"case":"Q2","path":"src"}', b'{"case":"Q1","case":"Q2"}'):
            self.get(endpoint, method="POST", body=bad, expected=400)
        live.submit.assert_not_called()
        live.snapshot.assert_not_called()
        self.assertEqual(self.get(endpoint), live.snapshot.return_value)
        principal, = live.snapshot.call_args.args
        self.assertEqual(principal.owner_id, "owner:alice")
        self.assertEqual(self.get(endpoint, **post), live.submit.return_value)
        live.submit.assert_called_once_with(principal, {"case": "Q2"})
        self.read.assert_not_called()
        self.inbox.credentials.guard.side_effect = ApprovalError("credential_revoked", 401)
        self.get(endpoint, expected=401, **post)
        live.submit.assert_called_once()
        self.get(endpoint, expected=401)
        self.app = ApprovalWebApp(self.inbox, origin=ORIGIN)
        self.get(endpoint, expected=404)
        self.get(endpoint, expected=404, **post)

    def test_assets_use_the_existing_workbench_boundary(self):
        approval_only = ApprovalWebApp(self.inbox, origin=ORIGIN)
        for path, mime in [("/repair-runs.js", b"text/javascript"), ("/repair-runs.css", b"text/css")]:
            status, headers, raw, _ = asyncio.run(exchange(self.app, path=path, token=None))
            self.assertEqual(status, 200)
            self.assertIn(mime, headers[b"content-type"])
            self.assertIn(b"script-src 'self'", headers[b"content-security-policy"])
            self.assertNotIn(b"innerHTML", raw)
            self.assertEqual(asyncio.run(exchange(approval_only, path=path, token=None))[0], 404)

    def test_changed_bytes_or_missing_record_cannot_be_recounted(self):
        self.get()
        self.read.return_value += b"\n"
        result = self.get("/api/repair-runs/recount", expected=503)
        self.assertEqual(result, {"error": {"code": "repair_replay_unavailable"}})
        self.read.side_effect = FileNotFoundError("local")
        self.get(expected=503)

    def test_even_pinned_inconsistent_records_are_rejected(self):
        for change in [
            lambda d, a, b: d.update(version="R4-08"),
            lambda d, a, b: d["cases"].append(deepcopy(d["cases"][0])),
            lambda d, a, b: a.update(arm="B"),
            lambda d, a, b: b.update(tokens=0),
            lambda d, a, b: b.update(elapsed_ms=-1),
            lambda d, a, b: a.update(status="passed"),
            lambda d, a, b: a.update(status="regression_failed"),
            lambda d, a, b: b["clean"].clear(),
            lambda d, a, b: b["clean"][1].update(output="changed"),
            lambda d, a, b: b["after"][1].update(matched=True),
            lambda d, a, b: b["after"][1].update(suite="regression"),
            lambda d, a, b: b["after"].pop(),
        ]:
            data = sample()
            change(data, *data["cases"][0]["runs"])
            self.pin(data)
            with self.subTest(record=data):
                self.get(expected=503)
