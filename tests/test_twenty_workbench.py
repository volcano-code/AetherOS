"""Exercise the authenticated workbench, durable review and paired CLI boundaries offline."""

from copy import deepcopy
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase, mock
from uuid import uuid4

import test_local_projects as projects
import test_nineteen_policy as prior
import test_sixteen as fixtures
from test_twenty_agent import proposal, BOTH, FIX

from aetheros.approvals import ApprovalError
from aetheros.history import eighteen
from aetheros.workbench import compact_agent, expression_agent, linked_jobs, local_execution
from aetheros.workbench.local_jobs import LocalJobs, public
from scripts import aetheros_nineteen as controls
from scripts import aetheros_twenty as cli


def setUpModule():
    # Never start a real runner if the new action is accidentally routed to an old adapter.
    from unittest import addModuleCleanup

    guard = mock.patch.object(
        linked_jobs.linked_agent,
        "generate",
        side_effect=AssertionError("unexpected legacy transport"),
    )
    guard.start()
    addModuleCleanup(guard.stop)


def paired(compact=False, *, guided=False):
    repo = fixtures.snapshot(fixtures.FILES)
    job = dict(
        id="0" * 32,
        issue="invoice amount",
        model="q8",
        attempts=[],
        expression=True,
        linked=True,
        auto=True,
        round=1,
        citation=dict(symbol="自主定位"),
        examples=json.dumps(prior.INVOICE),
        revision=repo.revision,
        repo=repo.key,
    )
    replies = [prior.DIAG, proposal(("A1", "amount + fee(amount)")), BOTH]
    if compact or guided:
        job["guided" if guided else "compact"] = True
        replies = [
            prior.DIAG,
            dict(expression="return amount + cost(amount)", second="return amount * 3"),
        ]
    with prior.offline(replies) as prompts:
        linked_jobs.generate(job, repo, (eighteen.MODEL, None))
    return repo, job, replies, prompts


class Review(TestCase):
    setUp = projects.LocalProjects.setUp
    send = projects.LocalProjects.send
    wait = projects.LocalProjects.wait

    def submit(self, replies, action="expression"):
        body = dict(
            action=action,
            issue="add_units",
            model="q8",
            repo=self.repo.key,
            examples=json.dumps(prior.QUANTITY),
            id=uuid4().hex,
        )
        with prior.offline(replies):
            self.send(body)
            review = self.wait("review")
        return review, self.service.history()[0][body["id"]]

    def test_api_default_capabilities_and_restart_keep_test_approval_separate(self):
        state = self.send()
        self.assertEqual(state["expression_policy"], expression_agent.descriptor())
        self.assertEqual(state["statement_policy"]["version"], "R4-19")
        with mock.patch.object(
            local_execution, "run_tests", side_effect=[projects.result(1), projects.result()]
        ) as run:
            review, job = self.submit([prior.DIAG, proposal(("A1", "absent_name")), FIX])
            attempt = job["attempts"][0]
            self.assertTrue(job["expression"] and job["linked"] and job["auto"])
            self.assertEqual(job["policy"], "R4-20")
            self.assertEqual(attempt["summary"]["anchors"][0]["role"], "return")
            self.assertEqual(attempt["summary"]["revisions"][0]["error"], "unknown_name")
            self.assertIn("proof", attempt["edits"][0])
            shown = self.send()["jobs"][0]["attempts"][0]
            self.assertNotIn("absent_name", str(shown))
            for hidden in ("code", "edits", "proofs", "events", "turn"):
                self.assertNotIn(hidden, shown)
            self.service = self.app.projects = LocalJobs(self.queue, [self.path])
            self.assertEqual(self.wait("review"), review)
            self.send(dict(review, action="test", binding="old"), status=409)
            self.assertFalse(run.called)
            self.send(dict(review, action="test"))
            self.wait("passed")
            self.send(dict(review, action="test"), status=409)
            self.assertEqual(run.call_count, 2)
            self.assertEqual((self.path / "stock.py").read_text(), "uncommitted\n")

    def test_only_selected_expression_plan_rebuilds_the_approved_modules(self):
        _, job = self.submit([prior.DIAG, FIX])
        self.assertIn(b"current + extra", linked_jobs.candidate(self.repo, job)["stock.py"])
        for key in (
            "proof",
            "new",
            "missing",
            "summary",
            "code",
            "events",
            "origin",
            "policy",
            "diff",
            "flag",
        ):
            forged = deepcopy(job)
            last = forged["attempts"][0]
            if key == "proof":
                last["edits"][0]["proof"]["position"][1] += 1
            elif key == "new":
                last["edits"][0]["new"] = "current * extra"
            elif key == "missing":
                del last["edits"]
            elif key == "summary":
                last["summary"]["anchors"][0]["role"] = "index"
            elif key == "code":
                last["code"]["A"] += " # changed"
            elif key == "events":
                last["events"].pop()
            elif key == "origin":
                last["summary"]["decision"]["origin"] = "grammar"
            elif key == "policy":
                forged["policy"] = "R4-19"
            elif key == "flag":
                del forged["expression"]
            else:
                last["diff"] += "!"
            with self.subTest(key=key), self.assertRaises(ApprovalError):
                linked_jobs.candidate(self.repo, forged)

    def test_fallback_preserves_historical_statement_guard(self):
        _, job = self.submit([prior.DIAG, None, None, None])
        last = job["attempts"][0]
        self.assertEqual(last["summary"]["decision"]["origin"], "grammar")
        self.assertNotIn("edits", last)
        self.assertIn(b"current + extra", linked_jobs.candidate(self.repo, job)["stock.py"])
        last["edits"] = []
        with self.assertRaises(ApprovalError):
            linked_jobs.candidate(self.repo, job)

    def test_edit_timeline_distinguishes_refusal_wrong_result_and_recovery(self):
        _, job = self.submit(
            [
                prior.DIAG,
                dict(expression="private_guess"),
                dict(expression="extra - current"),
                dict(expression="return current + extra"),
            ],
            "compact",
        )
        timeline = public(job)["attempts"][0]["summary"]["steps"]
        self.assertEqual([s["round"] for s in timeline], [1, 2, 3])
        self.assertEqual([s["error"] for s in timeline], ["unknown_name", "wrong_result", None])
        self.assertEqual([s["executed"] for s in timeline], [False, True, True])
        self.assertEqual([s["normalized"] for s in timeline], [False, False, True])
        self.assertEqual([s["anchors"] for s in timeline], [["A1"]] * 3)
        self.assertEqual(timeline[1]["failed"], 1)
        for private in (
            "private_guess",
            "extra - current",
            "actual",
            "expected",
            "proof",
            "request",
            "response",
        ):
            self.assertNotIn(private, str(timeline))
        job["attempts"][0]["summary"]["steps"][0]["executed"] = True
        with self.assertRaises(ApprovalError):
            linked_jobs.candidate(self.repo, job)

    def test_compact_approval_requires_the_original_mode_and_normalized_expression(self):
        state = self.send()
        self.assertEqual(state["compact_policy"], compact_agent.descriptor())
        self.assertIn(state["preferred_policy"], ("expression", "compact", "guided"))
        review, job = self.submit(
            [prior.DIAG, dict(expression="return current + extra")], "compact"
        )
        self.assertTrue(job["compact"] and job["expression"] and job["linked"])
        self.assertEqual(job["attempts"][0]["edits"][0]["new"], "current + extra")
        self.assertEqual(job["policy"], compact_agent.VERSION)
        self.assertIn(b"current + extra", linked_jobs.candidate(self.repo, job)["stock.py"])
        for field in ("expression", "compact", "policy"):
            forged = deepcopy(job)
            del forged[field]
            with self.subTest(field=field), self.assertRaises(ApprovalError):
                linked_jobs.candidate(self.repo, forged)
        self.service = self.app.projects = LocalJobs(self.queue, [self.path])
        with mock.patch.object(
            local_execution, "run_tests", side_effect=[projects.result(1), projects.result()]
        ) as runner:
            self.send(dict(review, action="test"))
            self.wait("passed")
            self.assertEqual(runner.call_count, 2)
            self.assertEqual((self.path / "stock.py").read_text(), "uncommitted\n")

    def test_guided_policy_approval_and_restart(self):
        state = self.send()
        self.assertEqual(state["guided_policy"]["version"], "R4-20.2")
        review, job = self.submit([prior.DIAG, dict(expression="current + extra")], "guided")
        self.assertTrue(job["guided"] and job["expression"] and job["linked"])
        self.assertNotIn("compact", job)
        self.assertEqual(job["policy"], state["guided_policy"]["version"])
        self.service = self.app.projects = LocalJobs(self.queue, [self.path])
        with mock.patch.object(
            local_execution, "run_tests", side_effect=[projects.result(1), projects.result()]
        ) as run:
            self.send(dict(review, action="test"))
            self.wait("passed")
            self.assertEqual(run.call_count, 2)
            self.assertEqual((self.path / "stock.py").read_text(), "uncommitted\n")


class Parity(TestCase):
    def test_evaluation_follows_workbench_default_with_an_explicit_primary_override(self):
        for selected in ("expression", "compact", "guided"):
            repo, job, replies, prompts = paired(selected == "compact", guided=selected == "guided")
            with (
                TemporaryDirectory() as tmp,
                prior.offline(replies) as observed,
                mock.patch.object(linked_jobs, "PREFERRED_POLICY", selected),
            ):
                path = Path(tmp) / "public.json"
                path.write_text(json.dumps(dict(issue=job["issue"], examples=prior.INVOICE)))
                events = cli.evaluate(repo, path, Path(tmp) / "result.json")
                self.assertEqual(observed, prompts)
                self.assertEqual(events["arms"]["agent"]["policy"], job["policy"])
            with (
                TemporaryDirectory() as tmp,
                prior.offline(paired(False)[2]),
                mock.patch.object(linked_jobs, "PREFERRED_POLICY", selected),
            ):
                path = Path(tmp) / "public.json"
                path.write_text(json.dumps(dict(issue=job["issue"], examples=prior.INVOICE)))
                events = cli.evaluate(repo, path, Path(tmp) / "primary.json", compact=False)
                self.assertEqual(events["arms"]["agent"]["policy"], "R4-20")

    def test_short_form_replays_the_same_decision_and_smoke_never_swaps_groups(self):
        repo, job, replies, prompts = paired(compact=True)
        self.assertEqual(job["policy"], compact_agent.VERSION)
        with TemporaryDirectory() as tmp, prior.offline(replies) as cli_prompts:
            path = Path(tmp) / "public.json"
            path.write_text(json.dumps(dict(issue=job["issue"], examples=prior.INVOICE)))
            events = cli.evaluate(repo, path, Path(tmp) / "output.json", compact=True)
            self.assertEqual(prompts, cli_prompts)
        job = public(job)
        job["status"] = "passed"
        job["attempts"][0].update(before=projects.result(2), after=projects.result())
        for key in ("before", "after"):
            job["attempts"][0][key].update(
                total=2,
                run=key,
                suite="suite",
                image="local",
                backend="offline",
                skipped=0,
                modules={"orders.py": "a", "fees.py": "b"},
            )
        cli.compare_smoke(job, events, compact=True)
        with self.assertRaises(ValueError):
            cli.compare_smoke(job, events)

    def test_public_ticket_cli_uses_same_prompt_and_decision_as_approval(self):
        repo, job, replies, prompts = paired()
        self.assertEqual(job["status"], "review")
        self.assertEqual(set(linked_jobs.candidate(repo, job)), set(repo.files))
        self.assertEqual(len(public(job)["attempts"][0]["summary"]["anchors"]), 2)
        with TemporaryDirectory() as tmp, prior.offline(replies) as cli_prompts:
            path = Path(tmp) / "task.json"
            path.write_text(json.dumps(dict(issue=job["issue"], examples=prior.INVOICE)))
            output = Path(tmp) / "events.json"
            result = cli.evaluate(repo, path, output, compact=False)
            self.assertEqual(result, json.loads(output.read_bytes()))
            self.assertEqual(prompts, cli_prompts)
            self.assertEqual(result["arms"]["agent"], job["attempts"][0]["summary"]["decision"])
            self.assertNotIn("fee(amount)", str(result))
            with self.assertRaises(ValueError):
                cli.evaluate(repo, path, output)
            path.write_text(json.dumps(dict(issue=job["issue"], examples=[], adapter="unsafe")))
            with self.assertRaises(ValueError):
                cli.evaluate(repo, path, Path(tmp) / "bad.json")

    def test_legacy_evaluation_remains_explicit(self):
        with TemporaryDirectory() as tmp, prior.offline([prior.DIAG, prior.FIX]):
            path = Path(tmp) / "ticket.json"
            path.write_text(json.dumps(dict(issue="add_units", examples=prior.QUANTITY)))
            result = controls.evaluate(fixtures.snapshot(prior.STOCK), path, Path(tmp) / "old.json")
            self.assertEqual(result["arms"]["agent"]["policy"], "R4-19")


class ProjectMenu(TestCase):
    def test_capability_gated_defaults_and_approved_anchor_details(self):
        import os

        if not os.environ.get("AETHEROS_TEST_CHROMIUM"):
            self.skipTest("optional offline Chromium")
        from playwright.sync_api import sync_playwright

        static = Path(__file__).resolve().parents[1] / "aetheros/approvals/static"
        script = (
            (static / "projects.js")
            .read_text()
            .replace("export function render", "function render")
        )
        _, job, _, _ = paired()
        with sync_playwright() as service:
            browser = service.chromium.launch(
                executable_path=os.environ["AETHEROS_TEST_CHROMIUM"],
                args=[
                    "--disable-background-networking",
                    "--disable-sync",
                    "--host-resolver-rules=MAP * ~NOTFOUND",
                ],
            )
            try:
                for width, preferred in (
                    (390, "expression"),
                    (390, "compact"),
                    (1440, "compact"),
                    (390, "guided"),
                    (1440, "guided"),
                    (1440, None),
                ):
                    page = browser.new_page(offline=True, viewport=dict(width=width, height=920))
                    errors = []
                    page.on("pageerror", lambda e: errors.append(str(e)))
                    page.set_content(
                        '<meta charset="utf-8"><style>*{box-sizing:border-box}body{margin:0}</style><main></main>'
                    )
                    page.add_style_tag(path=str(static / "projects.css"))
                    page.add_script_tag(content=script)
                    page.evaluate(
                        """([policy,job,preferred])=>{
                       const el=(tag,cls="",value="")=>{
                           const node=document.createElement(tag);
                           node.className=cls;node.textContent=value;return node;
                       };
                       window.crypto.randomUUID=()=>"0123456789abcdef".repeat(2);
                       const data={enabled:true,models:[{id:"q8",ready:true}],jobs:[job],
                           statement_policy:{...policy,version:"R4-19"},expression_policy:policy,
                           repositories:[{id:job.repo,name:"billing",files:2,functions:2,tests:1,
                           framework:"pytest",revision:job.revision}]};
                       if(preferred){
                           data.preferred_policy=preferred;
                           data.compact_policy={...policy,version:"R4-20.1"};
                           data.guided_policy={...policy,version:"R4-20.2"};
                       }
                       render(document.querySelector("main"),data,
                          {el,fold:(_,node)=>node,diff:s=>el("pre","",s),request:async body=>{
                              if(body){window.sent=body;return job;}
                              return data;
                          }});
                    }""",
                        [expression_agent.descriptor(), public(job), preferred],
                    )
                    mode = page.locator("#project-mode")
                    self.assertEqual(mode.input_value(), preferred or "expression")
                    if preferred:
                        self.assertEqual(mode.locator('option[value="compact"]').count(), 1)
                        mode.select_option("guided")
                        self.assertIn("R4-20.2", page.locator("main").inner_text())
                        self.assertIn("约束", page.locator("main").inner_text())
                        mode.select_option("compact")
                        self.assertIn("R4-20.1", page.locator("main").inner_text())
                        self.assertIn("填空", page.locator("main").inner_text())
                    else:
                        self.assertEqual(mode.locator('option[value="compact"]').count(), 0)
                    for action, version in [("statement", "R4-19"), ("expression", "R4-20")]:
                        mode.select_option(action)
                        content = page.locator("main").inner_text()
                        self.assertIn(version, content)
                        self.assertIn("最多 6 个候选", content)
                    self.assertIn("表达式", content)
                    if preferred:
                        mode.select_option(preferred)
                    page.fill("#project-issue", "invoice")
                    page.get_by_role("button", name="授权自主定位与修复").click()
                    self.assertEqual(page.evaluate("window.sent.action"), preferred or "expression")
                    page.get_by_role("button", name="修复记录", exact=True).click()
                    page.locator(".project-row").click()
                    content = page.locator("main").inner_text()
                    for label in (
                        "表达式修复记录",
                        "R4-20 · 诊断 1 次 · 编辑 2 次",
                        "模型补丁执行 1 次",
                        "编辑 1 · A1 · 未执行",
                        "编辑 2 · A1 + B1 · 公开样例通过",
                        "A1",
                        "B1",
                        "返回值",
                        "改变了受保护的操作",
                        "保留受保护的调用和写操作",
                        "候选来源 · 模型编辑",
                    ):
                        self.assertIn(label, content)
                    self.assertNotIn("undefined", content)
                    self.assertFalse(errors)
                    self.assertTrue(
                        page.evaluate("document.documentElement.scrollWidth <= innerWidth + 1")
                    )
                    page.close()
            finally:
                browser.close()


class SmokeEvidence(TestCase):
    def test_guided_decision_and_proof_cannot_be_relabelled_as_a_compact_edit(self):
        repo, job, replies, _ = paired(guided=True)
        self.assertEqual(job["policy"], "R4-20.2")
        linked_jobs.rebuild(repo, job)
        for modified in (
            dict(job, compact=True),
            dict(job, guided=False),
            dict(job, expression=False),
        ):
            with self.assertRaises(ApprovalError):
                linked_jobs.rebuild(repo, modified)
        with TemporaryDirectory() as tmp, prior.offline(replies):
            path = Path(tmp) / "public.json"
            path.write_text(json.dumps(dict(issue=job["issue"], examples=prior.INVOICE)))
            result = cli.evaluate(repo, path, Path(tmp) / "evaluation.json", guided=True)
        self.assertEqual(result["arms"]["agent"], job["attempts"][0]["summary"]["decision"])

    def test_a_matching_refusal_is_not_a_successful_smoke(self):
        repo, job, _, _ = paired(compact=True)
        replies = [prior.DIAG, None, None, None]
        job.update(attempts=[], status="generating", examples=json.dumps(prior.INVOICE))
        with prior.offline(replies):
            linked_jobs.generate(job, repo, (eighteen.MODEL, None))
        self.assertEqual(job["status"], "invalid")
        with TemporaryDirectory() as tmp, prior.offline(replies):
            path = Path(tmp) / "public.json"
            path.write_text(json.dumps(dict(issue=job["issue"], examples=prior.INVOICE)))
            cli.evaluate(repo, path, Path(tmp) / "evaluation.json", compact=True)
            (Path(tmp) / "workbench.json").write_text(json.dumps(public(job)))
            evidence = cli.observed_smoke(Path(tmp), True)
            self.assertTrue(evidence["matched"])
            self.assertFalse(evidence["passed"])
            self.assertIsNone(evidence["patch"])
            with self.assertRaises(ValueError):
                cli.observed_smoke(Path(tmp), False)

    def test_observed_cli_patch_matches_approved_two_file_job_not_just_counts(self):
        repo, job, replies, _ = paired()
        with TemporaryDirectory() as tmp, prior.offline(replies):
            path = Path(tmp) / "public.json"
            path.write_text(json.dumps(dict(issue=job["issue"], examples=prior.INVOICE)))
            events = cli.evaluate(repo, path, Path(tmp) / "new.json", compact=False)
        job = public(job)
        job["status"] = "passed"
        attempt = job["attempts"][0]
        attempt["before"] = dict(projects.result(2), image="x", backend="y")
        attempt["after"] = dict(
            projects.result(),
            image="x",
            backend="y",
            modules={"fees.py": "a" * 64, "orders.py": "b" * 64},
        )
        cli.compare_smoke(job, events)
        for kind in (
            "diff",
            "decision",
            "event",
            "tests",
            "scope",
            "policy",
            "role",
            "steps",
            "outcome",
        ):
            a, b = deepcopy(job), deepcopy(events)
            review = a["attempts"][0]
            if kind == "diff":
                review["diff"] += "extra"
            elif kind == "decision":
                b["arms"]["agent"]["prompts"][-1] = "wrong"
            elif kind == "event":
                b["events"]["agent"][-1]["patch"] = "moved"
            elif kind == "tests":
                review["after"]["suite"] = "other"
            elif kind == "scope":
                b["scope"] = "benchmark"
            elif kind == "role":
                review["summary"]["anchors"].pop()
            elif kind == "steps":
                review["summary"]["steps"].pop()
            elif kind == "outcome":
                review["summary"]["steps"][0]["executed"] = True
            else:
                b["arms"]["pure"]["policy"] = "invalid"
            with self.subTest(kind=kind), self.assertRaises(ValueError):
                cli.compare_smoke(a, b)
