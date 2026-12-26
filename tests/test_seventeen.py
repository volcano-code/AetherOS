"""Offline regression tests. No model weights or real repositories are required."""

import asyncio
import json
from unittest import TestCase, mock
from uuid import uuid4

import test_sixteen as fixtures
from aetheros.approvals import ApprovalError
from aetheros.history import seventeen as trial, seventeen_score as score
from aetheros.workbench import (
    coedit,
    execution_context as ctx,
    linked_jobs,
    long_agent as agent,
    long_edit as edit,
    repair_rules as grammar,
)


def site(text):
    repo = fixtures.snapshot({"sample.py": text.encode()})
    return repo, {"A": repo.index[0][0]}


class LongPatch(TestCase):
    def setUp(self):
        self.repo, self.sites = site(
            "def fee(n):\n    if n < 0:\n        return 0\n    return n * 2\n"
        )

    def test_block_and_separate_line_use_original_coordinates(self):
        edits = [
            dict(at="A:2-3", new="if n <= 0:\n    return 0\nif n == 1:\n    return 2"),
            dict(at="A:4", new="return n * 3"),
        ]
        changes = edit.apply(self.repo, self.sites, edits)
        self.assertEqual(edit.apply(self.repo, self.sites, edits[::-1]), changes)
        modules, diff = edit.render(self.repo, self.sites, changes)
        self.assertIn(b"        return 2\n    return n * 3", modules["sample.py"])
        self.assertIn("-    return n * 2", diff)

    def test_invalid_overlap_and_count(self):
        for at in ("A:1", "A:2-4", "A:3", "A:2", "B:4"):
            with self.subTest(at=at), self.assertRaises(ValueError):
                edit.apply(
                    self.repo,
                    self.sites,
                    [dict(at="A:2-3", new="return 0"), dict(at=at, new="pass")],
                )
        with self.assertRaisesRegex(ValueError, "change_count"):
            edit.apply(self.repo, self.sites, [dict(at="A:4", new="return n")] * 7)
        with self.assertRaisesRegex(ValueError, "edit limit"):
            edit.render(self.repo, self.sites, {"A": "def fee(n):\n" + "    pass\n" * 46})

    def test_real_validator_keeps_callback_and_surroundings(self):
        text = "def choose(values, allowed, other):\n    return list(filter(lambda v: v in allowed, values))\n"
        repo, sites = site(text)
        candidate = text.strip().replace("in allowed", "in allowed or not allowed")
        with self.assertRaisesRegex(ValueError, "protected_effect"):
            coedit.render(repo, sites, {"A": candidate})
        edit.render(repo, sites, {"A": candidate})
        for altered in (
            candidate.replace("not allowed", "not other"),
            candidate.replace("not allowed", "not allowed.pop()"),
            candidate.replace("list(", "tuple("),
            candidate.replace("v in", "other in"),
        ):
            with self.subTest(code=altered), self.assertRaises(ValueError):
                edit.render(repo, sites, {"A": altered})

    def test_frozen_transport_not_modified(self):
        client = agent.transport(trial.MODEL)
        self.assertEqual(client.OPTIONS["num_predict"], 384)
        self.assertEqual(client.LIMIT, 384)
        self.assertEqual(agent.models.transport(trial.MODEL).LIMIT, 96)

    def test_rules_deterministic_with_unicode_and_no_answers(self):
        text = "def total(商品, fee):\n    return 商品 - fee\n"
        options = grammar.generate(text, "total", [])
        self.assertEqual(options, grammar.generate(text, "total", []))
        self.assertIn("arithmetic", {o.family for o in options})
        self.assertTrue(any("商品 + fee" in o.code for o in options))
        payload = json.dumps(["invoice cost", "invoice cost", "unrelated"]).encode()
        self.assertEqual(grammar.lexical(payload)["cosines"], [10**9, 0])


class Feedback(TestCase):
    setUp = fixtures.LinkedTests.setUp

    def test_long_receipt_and_truncated_reply_are_distinguished(self):
        profile = trial.MODEL
        client = agent.transport(profile)
        prompt = agent.prompt(
            self.ticket,
            {"observations": self.trace("", "", [])},
            {"A": "def fee(n):\n    return n * 2"},
            "inspect_branch",
            {},
            [],
        )
        data = {"edits": [dict(at="A:2", new="if n < 0:\n    return 0\nreturn n * 3")]}
        for finish in ("stop", "length"):
            raw = dict(
                manifest=profile.pin,
                version="1.2.3",
                elapsed_ns=1000,
                response=dict(
                    model=profile.name,
                    done=True,
                    done_reason=finish,
                    prompt_eval_count=90,
                    eval_count=160 if finish == "stop" else 384,
                    message=dict(role="assistant", content=json.dumps(data)),
                ),
            )
            receipt = client.inspect(raw, prompt, raw["version"], 10, profile.arm)
            response = client.verify(prompt, receipt, profile.arm)
            self.assertEqual(
                response, (data, None) if finish == "stop" else (None, "output_truncated")
            )
            with self.assertRaises(ValueError):
                client.verify(dict(prompt, context="changed"), receipt, profile.arm)

    @staticmethod
    def trace(text, driver, rows):
        value = 8 if "* 3" in text else 6 if "+" in text else -2
        return [dict(value=["value", value], events=[[2, "line", ""]])]

    def test_second_revision_after_syntax_and_execution_failures(self):
        answers = iter(
            [
                dict(tool="inspect_callee"),
                dict(edits=[dict(at="A:2", new="return amount +")]),
                dict(edits=fixtures.EDITS[:1]),
                dict(edits=fixtures.EDITS),
            ]
        )
        prompts = []

        async def ask(p):
            prompts.append(p)
            return next(answers), None, {}

        location = ctx.locate(self.repo, self.ticket, fixtures.fake_encoder, self.trace)
        result, changes = asyncio.run(
            agent.solve(self.repo, self.ticket, location, ask, self.trace, lambda *_: [])
        )
        self.assertEqual(result["status"], "public_pass")
        self.assertEqual(result["runs"], 2)
        self.assertEqual(set(changes), {"A", "B"})
        self.assertIn("compile_error", prompts[2]["context"])
        self.assertIn("failed_rows", prompts[3]["context"])
        self.assertIn('["value", 6]', prompts[3]["context"])

    def test_no_model_baseline_and_truncation_fallback(self):
        prompts = []

        async def ask(p):
            prompts.append(p)
            return None, "output_truncated", {}

        encode = mock.Mock(side_effect=fixtures.fake_encoder)
        audit, _ = asyncio.run(
            trial.pair(self.repo, self.ticket, ask, lambda *_: [], self.trace, encode)
        )
        self.assertEqual(encode.call_count, 1)
        self.assertEqual(len(prompts), 4)
        self.assertIn("incomplete", prompts[-1]["system"])
        for name, a in audit["arms"].items():
            if name != "agent":
                self.assertFalse(a["turns"])
            self.assertGreater(a["runs"], 0)
            self.assertLessEqual(a["runs"], 6)
            self.assertTrue(all(item["origin"] == "grammar" for item in a["attempts"]))


class Workbench(TestCase):
    setUp = fixtures.ReviewTests.setUp
    send = fixtures.ReviewTests.send
    wait = fixtures.ReviewTests.wait

    def test_review_bound_to_extended_mode(self):
        (repo,) = self.service.repos.values()
        cite = repo.index[0][0]
        source = edit.source(repo, cite)
        changes = {"A": source.replace(" - ", " + ")}
        self.assertNotEqual(changes["A"], source)
        audit = dict(sites={"A": cite}, attempts=[], turns=[], rejected=[], status="public_pass")
        response = (dict(probes=[{}], search={}), audit, changes)
        req = dict(
            action="extended",
            id=uuid4().hex,
            model="q8",
            repo=repo.key,
            issue="stock",
            examples="[]",
        )
        with (
            mock.patch.object(agent, "generate", return_value=response),
            mock.patch.object(
                agent.autopilot.engine,
                "run_tests",
                side_effect=[fixtures.projects.result(1), fixtures.projects.result()],
            ) as tests,
        ):
            self.send(req)
            review = self.wait("review")
            self.assertFalse(tests.called)
            job = self.service.history()[0][req["id"]]
            self.assertTrue(job["extended"])
            with self.assertRaises(ApprovalError):
                linked_jobs.candidate(repo, dict(job, extended=False))
            self.send(dict(review, action="test"))
            self.wait("passed")


class Grading(TestCase):
    def test_each_arm_uses_its_own_location_and_hidden_observations(self):
        task = trial.tasks()[0]
        cite = dict(
            path=task["path"],
            revision=task["parent"],
            symbol=task["symbol"],
            start=task["lines"][0],
        )
        hit = dict(choice=0, probes=[dict(sites=dict(A=cite))])
        arms = {
            name: dict(status="public_pass", selected=0, attempts=[dict(origin="grammar")])
            for name in ("pure", "agent", "rules")
        }
        audit = dict(
            location=hit,
            pure_location=dict(choice=0, probes=[dict(sites=dict(A=dict(cite, path="wrong.py")))]),
            arms=arms,
        )
        ctrl = dict(hidden=[0], after=[["value", 3]])
        with mock.patch.object(
            score, "observe", side_effect=[[["value", 4]], [["value", 3]]]
        ) as observe:
            result = score.grade(task, ctrl, audit, dict.fromkeys(arms, "program"))
            self.assertEqual(observe.call_count, 2)
        self.assertEqual(
            [a["status"] for a in result["arms"].values()],
            ["wrong_location", "hidden_failed", "passed"],
        )


class Interface(TestCase):
    def test_offline_mode_budget_and_request(self):
        import os
        from pathlib import Path

        if not os.environ.get("AETHEROS_TEST_CHROMIUM"):
            self.skipTest("optional offline Chromium")
        from playwright.sync_api import sync_playwright

        static = Path(__file__).resolve().parents[1] / "aetheros/approvals/static"
        script = (
            (static / "projects.js")
            .read_text()
            .replace("export function render", "function render")
        )
        with sync_playwright() as pw:
            browser = pw.chromium.launch(
                executable_path=os.environ["AETHEROS_TEST_CHROMIUM"],
                args=[
                    "--disable-background-networking",
                    "--disable-sync",
                    "--host-resolver-rules=MAP * ~NOTFOUND",
                ],
            )
            try:
                page = browser.new_page(offline=True)
                page.set_content('<meta charset="utf-8"><main></main>')
                page.add_style_tag(path=str(static / "projects.css"))
                page.add_script_tag(content=script)
                page.evaluate("""() => {
                    const el=(tag,cls="",value="")=>{
                        const node=document.createElement(tag);
                        node.className=cls;node.textContent=value;return node;
                    };
                    window.crypto.randomUUID=()=>"0123456789abcdef".repeat(2);
                    render(document.querySelector("main"),{enabled:true,models:[{id:"q8",ready:true}],
                        repositories:[{id:"snap",name:"billing",files:2,functions:2,tests:1,framework:"pytest",revision:"abcd"}]},
                        {el,request:body=>{window.sent=body;return new Promise(()=>{});}});
                }""")
                mode = page.locator("#project-mode")
                self.assertEqual(mode.input_value(), "extended")
                for width, selection, budget, limit in [
                    (1440, "linked", 96, 4),
                    (390, "auto", 96, 4),
                    (1440, "statement", 384, 6),
                    (390, "statement", 384, 6),
                    (390, "extended", 384, 6),
                ]:
                    page.set_viewport_size(dict(width=width, height=860))
                    mode.select_option(selection)
                    content = page.locator("main").inner_text()
                    self.assertIn(f"{budget} 个输出 token", content)
                    self.assertIn(f"最多 {limit} 个候选", content)
                    if selection == "statement":
                        self.assertIn("排除已尝试的策略", content)
                page.fill("#project-issue", "invoice")
                page.get_by_role("button", name="授权自主定位与修复").click()
                self.assertEqual(page.evaluate("window.sent.action"), "extended")
                # A server advertising the shared policy must use it on first submission.
                from aetheros.workbench.grounded_revision import descriptor

                page.evaluate(
                    """policy => {
                    const el=(tag,cls="",value="")=>{
                        const node=document.createElement(tag);
                        node.className=cls;node.textContent=value;return node;
                    };
                    window.sent=null;
                    render(document.querySelector("main"),{enabled:true,models:[{id:"q8",ready:true}],
                        statement_policy:policy,
                        repositories:[{id:"snap",name:"billing",files:2,functions:2,tests:1,framework:"pytest",revision:"abcd"}]},
                        {el,request:body=>{window.sent=body;return new Promise(()=>{});}});
                }""",
                    descriptor(),
                )
                self.assertEqual(mode.input_value(), "statement")
                self.assertIn("R4-19", page.locator("main").inner_text())
                page.fill("#project-issue", "invoice")
                page.get_by_role("button", name="授权自主定位与修复").click()
                self.assertEqual(page.evaluate("window.sent.action"), "statement")
                # Open the exported paired smoke through the same history view as a saved job.
                job = json.loads(
                    (static.parents[2] / "docs/evidence/r4-19/workbench.json").read_bytes()
                )
                page.evaluate(
                    """([policy,job]) => {
                    const el=(tag,cls="",value="")=>{
                        const node=document.createElement(tag);
                        node.className=cls;node.textContent=value;return node;
                    };
                    const data={enabled:true,models:[{id:"q8",ready:true}],jobs:[job],
                        statement_policy:policy,
                        repositories:[{id:job.repo,name:"billing",files:2,functions:2,tests:1,
                          framework:"pytest",revision:job.revision}]};
                    render(document.querySelector("main"),data,
                        {el,request:async()=>data,fold:(_,node)=>node,diff:text=>el("pre","",text)});
                }""",
                    [descriptor(), job],
                )
                page.get_by_role("button", name="修复记录", exact=True).click()
                page.locator(".project-row").click()
                for width in (390, 1440):
                    page.set_viewport_size(dict(width=width, height=860))
                    detail = page.locator("main").inner_text()
                    self.assertIn("R4-19 · 诊断 1 次 · 编辑 1 次", detail)
                    self.assertIn("模型补丁执行 1 次 · 规则补丁执行 0 次", detail)
                    self.assertIn("候选来源 · 模型编辑", detail)
                    self.assertIn("原版 0/2 → 候选 2/2", detail)
                    self.assertIn("尚未独立判题", detail)
            finally:
                browser.close()
