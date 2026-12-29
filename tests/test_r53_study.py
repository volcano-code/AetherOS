"""Receipt and denominator invariants for the paired diagnostic study."""

import asyncio
from copy import deepcopy
import json
from tempfile import TemporaryDirectory
from pathlib import Path
import unittest

from aetheros.history import causal_score as score, causal_study as study
from aetheros.history.admit_runner import fingerprint
from aetheros.history.ten_model import decode
from aetheros.workbench import autopilot
from test_r5_edit import fixture
from test_r53_agent import edit, plan, out


class Accounting(unittest.TestCase):
    def setUp(self):
        repo, refs = fixture({"maths.py": "def add(x,y):\n    return x-y\n"})
        self.hit = dict(sites={"A": refs["add"]}, observations=out(1, 2))
        self.ticket = dict(
            issue="sum",
            inputs=[[1, 0], [3, 1]],
            actual=[r["value"] for r in out(1, 2)],
            expected=[r["value"] for r in out(1, 4)],
        )
        ticket = autopilot.Ticket(**self.ticket)
        self.data = dict(tickets={"one": self.ticket})
        self.plan = dict(tasks=["one"], order={"one": ["direct", "causal"]})
        client = study.prior.long_agent.transport(study.MODEL)

        async def issue():
            arms = {}
            trace = study.prior.Witness(lambda *a: out(1, 4))

            async def ask(q):
                body = plan() if q["stage"] == "diagnose" else edit("return x+y")
                text = json.dumps(body)
                t = dict(
                    request_sha256=fingerprint(client.payload(q, study.MODEL.arm)),
                    elapsed_ms=8,
                    elapsed_ns=8000000,
                    model=study.MODEL.pin,
                    version=study.prior.VERSION,
                    response=text,
                    finish="stop",
                    usage=dict(prompt_tokens=12, completion_tokens=7, total_tokens=19),
                )
                t["sha256"] = fingerprint(t)
                return (*decode(q, text, "stop"), t)

            for name in study.ARMS:
                arms[name], _, _ = await study.decide(name, repo, ticket, self.hit, ask, trace)
            return dict(
                key="one",
                ticket=fingerprint(self.ticket),
                hit=fingerprint(self.hit),
                arms=arms,
                calls=trace.close(),
                session=dict(
                    arm=study.MODEL.arm,
                    session_sha256="7" * 64,
                    exited=True,
                    removed=True,
                    version=study.prior.VERSION,
                ),
            )

        self.record = asyncio.run(issue())

    def verify(self, record):
        records = {"one": record}
        batch = dict(
            registration=fingerprint(self.plan), records=records, seal=fingerprint(records)
        )
        score.verify(self.data, self.plan, {"one": self.hit}, batch)

    def test_diagnostics_have_cost_but_never_inflate_the_edit_count(self):
        self.verify(self.record)
        a = self.record["arms"]["causal"]
        t = score.metrics(self.data, {"one": a}, {"one": "hidden_failed"})
        self.assertEqual(
            (t["requests"], t["diagnostics"]["requests"], t["edits"], t["executions"]), (2, 1, 1, 1)
        )
        self.assertEqual((t["public"], t["passed"], t["execution_rate"]), (1, 0, 1))
        self.assertEqual((t["tokens"], t["model_ms"]), (38, 16))
        self.assertEqual(t["corrected_hidden"], 0)

    def test_resealing_does_not_validate_a_forged_turn_or_false_success(self):
        for damage in [
            lambda r: r["calls"].pop(),
            lambda r: r["calls"].append(r["calls"][0]),
            lambda r: r["session"].update(removed=False),
            lambda r: r["arms"]["causal"]["attempts"][0].update(executed=True),
            lambda r: r["arms"]["causal"]["attempts"][0]["turn"].update(elapsed_ms=2),
            lambda r: r["arms"]["causal"]["attempts"].reverse(),
            lambda r: r["arms"]["direct"]["attempts"][-1]["feedback"].update(failed=[1]),
            lambda r: r["arms"]["causal"].update(program=None),
        ]:
            r = deepcopy(self.record)
            damage(r)
            with self.assertRaises(ValueError):
                self.verify(r)

    def test_no_missing_location_rescore_and_no_imputed_values(self):
        a = dict(attempts=[], program=None, modules=None)
        score._arm("causal", a, None, self.ticket, iter([]))
        t = score.metrics(self.data, {"one": a}, {"one": "no_location"})
        self.assertEqual((t["tasks"], t["passed"], t["edits"]), (1, 0, 0))
        self.assertIsNone(t["execution_rate"])
        with self.assertRaises(ValueError):
            score._arm("direct", a, self.hit, self.ticket, iter([]))

    def test_registration_reuses_only_frozen_locations(self):
        for scope in study.POPULATIONS:
            data = study.public(scope)
            hits = study.locations(scope)
            self.assertEqual(list(data["tickets"]), list(hits))
            self.assertEqual(sum(not v for v in hits.values()), 2)
            for value in hits.values():
                if value:
                    self.assertFalse(
                        set(value) & {"arms", "turn", "fixed", "hidden", "tests", "controls"}
                    )
            sample = deepcopy(hits)
            sample["F01"]["observations"][0]["value"] = ["value", "wrong"]
            with self.assertRaisesRegex(ValueError, "evidence mismatch"):
                study.register(data, scope, sample)

    def test_policy_check_does_not_open_any_frozen_or_graded_candidates(self):
        from unittest.mock import patch

        reads = []
        read = study.read

        def inspect(path):
            reads.append(path.name)
            return read(path)

        with (
            patch.object(study, "read", inspect),
            patch.object(study.prior.base, "inputs", side_effect=AssertionError),
        ):
            policy = study.policy()
        self.assertEqual(reads, ["policy.json", "policy.json"])
        self.assertFalse(policy["rule_fallback"])
        self.assertEqual(policy["diagnostic_calls"], dict(direct=0, causal=2))

    def test_inflight_slot_cannot_be_silently_retried(self):
        with TemporaryDirectory() as tmp:
            folder = Path(tmp)
            self.assertIsNone(study.prior.resume(folder, "one", "v1"))
            with self.assertRaises(FileExistsError):
                study.prior.resume(folder, "one", "v1")
            study.prior.finish(folder, "one", self.record)
            self.assertEqual(study.prior.resume(folder, "one", "v1"), self.record)
            with self.assertRaises(ValueError):
                study.prior.resume(folder, "one", "v2")
