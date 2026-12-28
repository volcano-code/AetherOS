"""A stop is a promise about the next effect. Cache observations must reflect the route."""

from contextlib import contextmanager
from threading import Event
from time import monotonic, sleep
from unittest import TestCase
from unittest.mock import patch

import test_21_resolution as resolved
import test_21_views as views
import test_26_rule_jobs as rules
import test_local_projects as manual
import test_nineteen_policy as prior
from aetheros.workbench import execution_context, local_execution, local_jobs


class Controls(TestCase):
    setUp = resolved.ResolutionJobs.setUp
    send = resolved.ResolutionJobs.send
    wait = resolved.ResolutionJobs.wait
    submit = resolved.ResolutionJobs.submit
    refresh = resolved.ResolutionJobs.refresh
    body = rules.RuleJobs.body
    generate = manual.LocalProjects.generate

    @contextmanager
    def barrier(self, call):
        entered, release = Event(), Event()

        def hold(*args):
            entered.set()
            if not release.wait(5):
                raise TimeoutError("test release")
            return call(*args)

        try:
            yield entered, hold
        finally:
            release.set()
            deadline = monotonic() + 3
            while self.service.active is not None and monotonic() < deadline:
                sleep(0.005)
            self.assertIsNone(self.service.active)

    def stop(self, entered, *, supported=True):
        self.assertTrue(entered.wait(3))
        job = self.send()["jobs"][0]
        progress = job["progress"]
        request = dict(action="stop", id=job["id"], binding=progress["reservation"])
        self.send(request, status=200 if supported else 409)
        self.assertEqual(self.send()["jobs"][0]["progress"]["stopping"], supported)
        self.assertIs(progress.get("stoppable", True), supported)

    def test_stop_in_final_embedding_batch_prevents_first_probe(self):
        for action in ("locate", "resolve"):
            with self.subTest(action=action):
                self.refresh()
                with (
                    prior.offline([prior.DIAG, dict(expression="current + extra")]) as prompts,
                    patch.object(execution_context, "spectrum", wraps=prior.trace) as probe,
                ):
                    with self.barrier(self.service.vectors.encode) as (entered, hold):
                        with patch.object(self.service.vectors, "encode", side_effect=hold):
                            self.submit(action=action)
                            self.stop(entered)
                    self.wait("cancelled")
                    probe.assert_not_called()
                    self.assertEqual(prompts, [])

    def test_stop_in_diagnosis_prevents_second_turn_and_candidate(self):
        replies = [prior.DIAG, dict(expression="current + extra")]
        with self.barrier(replies.__getitem__) as (entered, hold):

            class Replies:
                def __getitem__(self, index):
                    return hold(index)

            prompts = self.enterContext(prior.offline(Replies()))
            self.submit()
            self.stop(entered)
        self.wait("cancelled")
        self.assertEqual(len(prompts), 1)

    def test_stop_during_public_probe_does_not_read_or_request_diagnosis(self):
        prompts = self.enterContext(prior.offline([prior.DIAG]))
        read = self.enterContext(patch.object(local_execution, "read", return_value=[]))
        with self.barrier(prior.trace) as (entered, hold):
            self.enterContext(patch.object(execution_context, "spectrum", side_effect=hold))
            self.submit()
            self.stop(entered)
        self.wait("cancelled")
        read.assert_not_called()
        self.assertEqual(prompts, [])

    def test_legacy_generation_does_not_acknowledge_an_ineffective_stop(self):
        with self.barrier(manual.proposal) as (entered, hold):
            with patch.object(local_execution, "propose", side_effect=lambda *_: hold()):
                initial = self.send(self.generate())
                self.stop(entered, supported=False)
                self.assertFalse(initial["progress"]["stoppable"])
        self.wait("review")
        self.assertEqual([row["outcome"] for row in self.send()["jobs"][0]["timeline"]], ["review"])

    def test_only_dense_search_can_record_a_memory_hit(self):
        with prior.offline([]):
            for action, expected in (("lexical", None), ("rules", "cold"), ("rules", "memory")):
                with self.subTest(action=action, expected=expected):
                    body = self.body(action)
                    self.send(body)
                    self.wait("review")
                    stored = self.service.history()[0][body["id"]]
                    self.assertEqual(stored["timeline"][0]["cache"], expected)
                    if action == "lexical":
                        # Read-only projection also corrects pre-fix rows, without rewriting history.
                        stored["timeline"][0]["cache"] = "memory"
                        self.assertIsNone(local_jobs.public(stored)["timeline"][0]["cache"])
                        self.assertEqual(stored["timeline"][0]["cache"], "memory")


class ControlsView(views.StopViews):
    def test_stop_states_evidence_and_explicit_native_approval(self):
        fixture = views.FIXTURE.replace(
            "const score=",
            """
            const legacy=job("legacy-job","generating",null,{progress:{
              stoppable:false,stopping:false,stage:"generate",elapsed_ms:10,stage_ms:10}});
            const lexical=job("word-job","review","public_pass",{rules_only:true,model:"lexical",
              timeline:[{outcome:"review",elapsed_ms:10,stages:[],cache:"memory"}]});
            lexical.attempts[0].summary.resolution.model=null;
            data.jobs.unshift(legacy,lexical);
            const score=""",
        )
        with patch.object(views, "FIXTURE", fixture):
            super().test_stop_states_evidence_and_explicit_native_approval()

    def exercise(self, page):
        def pick(name):
            page.get_by_role("button", name="修复记录", exact=True).click()
            page.locator(".project-row").filter(has_text=name).first.click()
            self.assertTrue(page.evaluate("document.documentElement.scrollWidth<=innerWidth+1"))
            return page.locator("main").inner_text()

        text = pick("legacy-job")
        self.assertNotIn("停止后续步骤", text)
        self.assertIn("生成期间无法停止", text)
        text = pick("word-job")
        self.assertIn("未使用向量缓存", text)
        self.assertNotIn("复用同一查询", text)
        self.assertNotIn("命中缓存", text)
