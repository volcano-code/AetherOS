"""Synthetic fault, isolated dependencies. No models, Git history or Docker in CI."""

import asyncio
import json
import os
from unittest import TestCase, mock
from uuid import uuid4

import test_local_projects as projects
from aetheros.history import fifteen_score
from aetheros.workbench import autopilot as agent, auto_jobs
from aetheros.workbench.local_repository import Repository, functions


class PublicAgent(TestCase):
    def setUp(self):
        src = b"def add_units(current, extra):\n    return current - extra\n"
        revision = "d" * 40
        self.repo = Repository(
            "shop", revision, {"stock.py": src}, list(functions("stock.py", src, revision)), []
        )
        self.ticket = agent.from_json(
            "add units to stock", [dict(args=[3, 2], expected=5, actual=1)]
        )

    @staticmethod
    def trace(text, driver, rows):
        result = 5 if "+" in text else 6 if "*" in text else 1
        return [dict(events=[[2, "line", ""], [2, "return", ""]], value=["value", result])]

    def run_agent(self, answers, trace=None, ticket=None):
        prompts = []

        async def ask(prompt):
            prompts.append(prompt)
            return answers.pop(0), None, {"index": len(prompts)}

        ticket = ticket or self.ticket
        trace = trace or self.trace
        location = agent.locate(self.repo, ticket, trace)
        result, code = asyncio.run(
            agent.repair(self.repo, ticket, location, trace, lambda *_: [], ask)
        )
        return prompts, result, code

    def test_tool_response_and_failed_execution_drive_revision(self):
        prompts, result, code = self.run_agent(
            [
                dict(tool="compare_paths", line="2"),
                dict(at="2", new="return current * extra"),
                dict(at="2", new="return current + extra"),
            ]
        )
        self.assertEqual([p["stage"] for p in prompts], ["investigate", "edit", "revise"])
        self.assertIn("coverage", prompts[1]["context"])
        self.assertIn('["value", 6]', prompts[2]["context"])
        self.assertIn("current + extra", code)
        self.assertEqual(result["selected"], 1)
        self.assertEqual(result["rank"][0]["at"], 2)

    def test_identical_ast_not_executed_twice(self):
        prompts, result, code = self.run_agent(
            [
                dict(tool="inspect_branch", line="2"),
                dict(at="2", new="return current * extra"),
                dict(at="2", new="return (current*extra)"),
            ]
        )
        self.assertEqual(result["rejected"][-1]["error"], "duplicate_ast")
        self.assertEqual(len([a for a in result["attempts"] if a["origin"] == "model"]), 1)
        self.assertLessEqual(len(result["attempts"]), 4)

    def test_mismatch_abstains_before_inference(self):
        prompts, result, code = self.run_agent([], lambda *_: None)
        self.assertEqual((prompts, result["status"], code), ([], "not_located", None))

    def test_static_no_execution(self):
        _, result, code = self.run_agent(
            [dict(tool="inspect_branch", line="2"), dict(at="2", new="return current + extra")],
            mock.Mock(side_effect=AssertionError),
            agent.from_json("add units", []),
        )
        self.assertEqual(result["status"], "unverified")
        self.assertTrue(code)

    def test_incomplete_cleanup_fatal(self):
        with mock.patch("aetheros.workbench.public_trace.DockerTestBackend.run") as run:
            run.return_value.termination_confirmed = False
            with self.assertRaises(RuntimeError):
                agent.probe("def f(): pass", "return f()", [[]])

    def test_host_only_coder_pin(self):
        with mock.patch.dict(
            os.environ,
            {"AETHEROS_CODER_TAG": "qwen2.5-coder:7b", "AETHEROS_CODER_MANIFEST_SHA256": "1" * 64},
        ):
            profile, _ = auto_jobs.configured()["coder"]
            client = agent.models.transport(profile)
            self.assertEqual(client.LIMIT, 96)
            self.assertEqual(client.PROFILES, {"coder": (profile.name, profile.pin)})
            os.environ["AETHEROS_CODER_TAG"] = "remote"
            with self.assertRaises(ValueError):
                auto_jobs.configured()

    def test_wrong_target_cannot_be_credited(self):
        cite = self.repo.index[0][0]
        self.assertFalse(
            fifteen_score.correct_location(
                dict(path="other.py"), dict(location=dict(choice=0, probes=[dict(cite=cite)]))
            )
        )

    def test_net_gain_includes_losses(self):
        def item(a, b):
            def arm(v):
                return dict(status="passed" if v else "no_pass", origin="model")

            return dict(located=True, arms=dict(rules=arm(a), agent=arm(b)))

        data = dict(a=item(False, True), b=item(True, False), c=item(False, False))
        records = {k: dict(audit=dict(arms=dict(agent=dict(turns=[])))) for k in data}
        self.assertEqual(fifteen_score.summarize(data, dict(records=records))["delta_pp"], 0)


class Workbench(TestCase):
    setUp = projects.LocalProjects.setUp
    send = projects.LocalProjects.send
    wait = projects.LocalProjects.wait

    def request(self):
        return dict(
            self.inquiry,
            action="auto",
            id=uuid4().hex,
            model="q8",
            examples=json.dumps([dict(args=[3, 2], expected=5)]),
        )

    def test_no_code_or_manual_target(self):
        for change in [
            dict(choice="x"),
            dict(driver="pass"),
            dict(model="coder"),
            dict(examples='[{"args":[],"expected":0,"driver":"x"}]'),
            dict(examples="[NaN]"),
        ]:
            self.send(dict(self.request(), **change), status=400)

    def test_approval_and_reconstruction(self):
        cite = self.repo.index[0][0]
        audit = dict(cite=cite, attempts=[], turns=[], rejected=[], status="public_pass")
        code = "def add_units(current, extra):\n    return current + extra"
        with (
            mock.patch.object(
                auto_jobs.guided, "generate", return_value=(dict(probes=[{}]), audit, code)
            ),
            mock.patch.object(
                agent.engine, "run_tests", side_effect=[projects.result(1), projects.result()]
            ) as tests,
        ):
            start = self.send(self.request())
            self.assertNotIn("examples", start)
            review = self.wait("review")
            self.assertFalse(tests.called)
            self.assertNotIn("code", self.send()["jobs"][0]["attempts"][0])
            self.send(dict(review, action="test"))
            self.wait("passed")
            self.assertEqual(tests.call_count, 2)

    def test_no_target_is_terminal(self):
        with mock.patch.object(
            auto_jobs.guided, "generate", return_value=(dict(probes=[]), None, None)
        ):
            self.send(self.request())
            job = self.wait("invalid")
            self.send(dict(job, action="correct"), status=409)
            self.send(dict(job, action="reject"))


class InteractivePolicy(TestCase):
    def test_ambiguous_exceptions_abstain(self):
        t = auto_jobs.ticket(
            "calculate inventory", '[{"args":[1],"expected":1,"actual_error":"AttributeError"}]'
        )
        src = b"def inventory(a):\n    return a.x\ndef calculate(a):\n    return a.y\n"
        repo = Repository(
            "shop",
            "d" * 40,
            {"inventory.py": src},
            list(functions("inventory.py", src, "d" * 40)),
            [],
        )
        decision = auto_jobs.guided.locate(
            repo, t, lambda *_: [dict(value=["error", "AttributeError"])]
        )
        self.assertEqual(len(decision["probes"]), 2)
        self.assertIsNone(decision["choice"])

    def test_validation_failure_changes_anchor(self):
        seen = []

        async def ask(prompt):
            labels = prompt["schema"]["properties"]["at"]["enum"]
            seen.append(labels)
            return dict(at=labels[0], new="return a"), None, {}

        send = auto_jobs.guided.guided_chat(ask)
        for stage in ["edit", "revise"]:
            asyncio.run(
                send(
                    dict(
                        stage=stage,
                        context="",
                        system="",
                        schema=agent.obj(
                            at=dict(type="string", enum=["2", "3"]), new=dict(type="string")
                        ),
                    )
                )
            )
        self.assertEqual(seen, [["2", "3"], ["3"]])

    def test_same_repair_rejected_even_if_invalid(self):
        async def ask(prompt):
            return dict(at="2", new="return invalid"), None, {}

        send = auto_jobs.guided.guided_chat(ask)
        prompt = dict(
            context="",
            system="",
            schema=agent.obj(at=dict(type="string", enum=["2"]), new=dict(type="string")),
        )
        asyncio.run(send(dict(prompt, stage="edit")))
        self.assertEqual(asyncio.run(send(dict(prompt, stage="revise")))[1], "duplicate")
