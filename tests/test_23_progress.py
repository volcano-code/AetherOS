"""Stage timing is separate from evidence. Stop authority is limited to one active reservation."""

import json
from threading import Event
from time import sleep
import unittest
from unittest.mock import patch
import test_21_vectors as vector
import test_23_agent as agent
from aetheros.workbench import native_partition as native
from test_23_acceptance import run


class Index(unittest.TestCase):
    def test_no_cross_snapshot_or_profile_reuse_and_no_query_on_disk(self):
        from aetheros.workbench.progress import SessionIndex
        from pathlib import Path
        from tempfile import TemporaryDirectory

        with TemporaryDirectory() as tmp:
            encoder = vector.Encoder()
            path = Path(tmp) / "cache"
            cache = SessionIndex(encode=encoder, path=path)
            a = vector.snapshot(vector.FILES, "a")
            b = vector.snapshot(vector.FILES, "b")
            query = "parcel unique private request"
            one = cache.score(a, query)
            warm = cache.score(a, query)
            self.assertEqual(warm["batches"], 0)
            self.assertEqual(warm["cosines"], one["cosines"])
            warm["cosines"].clear()
            self.assertEqual(cache.score(a, query)["cosines"], one["cosines"])
            self.assertEqual(cache.score(a, "another")["batches"], 1)
            self.assertEqual(cache.score(b, query)["misses"], 2)
            cache.namespace = "7" * 64
            self.assertEqual(cache.score(a, query)["misses"], 2)
            a.files["metadata.py"] = b"X = None\n"
            self.assertEqual(cache.score(a, query)["misses"], 2)
            self.assertNotIn(query.encode(), path.read_bytes())

    def test_stop_is_observed_between_embedding_batches(self):
        from aetheros.workbench.progress import SessionIndex, Cancelled

        encoder = vector.Encoder()
        index = SessionIndex(encode=encoder)
        calls = []

        def check():
            calls.append(1)
            if len(calls) > 1:
                raise Cancelled

        index.checkpoint = check
        files = {f"pkg/unit{n}.py": f"def run_{n}():\n    return {n}\n" for n in range(300)}
        with self.assertRaises(Cancelled):
            index.score(vector.snapshot(files), "run")
        from aetheros.workbench.vector_index import CHUNK

        self.assertEqual(len(encoder.seen), CHUNK)
        self.assertEqual(len(index.results), 0)


class Progress(unittest.TestCase):
    setUp = agent.Agent.setUp
    wait = agent.Agent.wait
    send = agent.Agent.send
    attach = agent.Agent.attach
    restart = agent.Agent.restart
    body = agent.Agent.body
    operate = agent.Agent.operate

    def setUpCase(self):
        self.attach()
        with agent.prior.offline([agent.DIAG, agent.GOOD]):
            self.send(self.body())
            return self.wait("review")

    def test_cancel_during_index_does_not_start_generation(self):
        self.attach()
        body = self.body()
        running = Event()
        release = Event()
        encode = self.service.vectors.encode

        def pause(data):
            running.set()
            self.assertTrue(release.wait(5))
            return encode(data)

        with (
            patch.object(self.service.vectors, "encode", side_effect=pause),
            agent.prior.offline([]) as prompts,
        ):
            self.send(body)
            try:
                self.assertTrue(running.wait(3))
                progress = self.send()["jobs"][0]["progress"]
                self.assertEqual(progress["stage"], "index")
                stop = dict(action="stop", id=body["id"], binding=progress["reservation"])
                self.send(dict(stop, binding="other"), status=409)
                self.send(stop)
                self.assertTrue(self.send()["jobs"][0]["progress"]["stopping"])
                self.send(stop, status=409)
            finally:
                release.set()
            self.wait("cancelled")
            self.assertFalse(prompts)
        self.restart()
        job = self.send()["jobs"][0]
        self.assertEqual(job["status"], "cancelled")
        self.assertEqual(job["timeline"][-1]["outcome"], "cancelled")
        self.send(stop, status=409)
        self.send(body, status=409)

    def test_cancel_after_first_container_does_not_execute_candidate_or_keep_approval(self):
        review = self.setUpCase()
        entered, leave = Event(), Event()

        def invoke(p, s, k):
            entered.set()
            self.assertTrue(leave.wait(5))
            return run(p, s, k, [0])

        with patch.object(native, "run", side_effect=invoke) as worker:
            self.send(dict(review, action="test"))
            try:
                self.assertTrue(entered.wait(3))
                job = self.send()["jobs"][0]
                token = job["progress"]["reservation"]
                self.assertNotEqual(token, job["timeline"][0]["reservation"])
                self.send(
                    dict(review, action="stop", binding=job["timeline"][0]["reservation"]),
                    status=409,
                )
                self.send(dict(review, action="stop", binding=token))
            finally:
                leave.set()
            self.wait("cancelled")
            self.assertEqual(worker.call_count, 1)
            for action in ("test", "accept", "bundle"):
                self.send(dict(review, action=action), status=409)

    def test_timeline_restarts_with_service_and_records_waits_and_real_stages(self):
        review = self.setUpCase()
        sleep(0.015)
        self.restart()
        self.operate(review, "test", "passed")
        sleep(0.015)
        self.operate(review, "accept", "verified")
        rows = self.send()["jobs"][0]["timeline"]
        self.assertEqual([r["outcome"] for r in rows], ["review", "passed", "verified"])
        self.assertTrue(all(r["waiting_ms"] >= 10 for r in rows[1:]))
        self.assertEqual(
            [s["name"] for s in rows[0]["stages"]],
            ["queue", "index", "diagnose", "read", "edit", "review"],
        )
        for item in rows:
            self.assertLessEqual(sum(s["elapsed_ms"] for s in item["stages"]), item["elapsed_ms"])
        self.assertEqual(rows[0]["cache"], "cold")
        self.assertNotIn("feedback", json.dumps(rows))
        self.assertIn("container", [s["name"] for s in rows[1]["stages"]])

    def test_timeout_does_not_disappear_from_timeline_or_trigger_retry(self):
        self.attach()
        with patch.object(
            self.service.vectors, "encode", side_effect=TimeoutError("private")
        ) as encode:
            self.send(self.body())
            self.wait("encoder_timeout")
        job = self.send()["jobs"][0]
        self.assertEqual(job["timeline"][0]["outcome"], "encoder_timeout")
        self.assertEqual(encode.call_count, 1)
        self.assertNotIn("private", json.dumps(job))
