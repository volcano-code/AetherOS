"""Compare causal recovery modes without spending extra execution slots or hiding shared requests."""

import asyncio
from copy import deepcopy
import json
import unittest
from unittest.mock import patch

from aetheros.history import causal_retry_study as study, causal_retry_score as score
from aetheros.history.admit_runner import fingerprint
from aetheros.history.ten_model import decode
from aetheros.workbench import autopilot
from test_r5_edit import fixture
from test_r53_agent import edit, out


class Paired(unittest.TestCase):
    def setUp(self):
        self.repo, refs = fixture({"maths.py": "def add(x,y):\n    return x-y\n"})
        self.hit = dict(sites={"A": refs["add"]}, observations=out(1, 2))
        self.data = dict(
            tickets={
                "one": dict(
                    issue="sum",
                    inputs=[[1, 0], [3, 1]],
                    actual=[x["value"] for x in out(1, 2)],
                    expected=[x["value"] for x in out(1, 4)],
                )
            }
        )
        self.ticket = autopilot.Ticket(**self.data["tickets"]["one"])
        self.plan = dict(tasks=["one"], scope="primary", order={"one": list(study.MODES)})
        self.client = study.prior.long_agent.transport(study.MODEL)

    def run_trial(self, hit=True):
        stages = []

        async def ask(q):
            stages.append(q["stage"])
            answer = (
                dict(pick="M1", prediction="all")
                if q["stage"] == "reconsider"
                else edit("return x*y")
            )
            text = json.dumps(answer)
            t = dict(
                request_sha256=fingerprint(self.client.payload(q, study.MODEL.arm)),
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

        target = self.hit if hit else None
        trace = study.prior.Witness(lambda code, *_: out(0, 3) if "*" in code else out(1, 4))
        arms, ledger, _, _ = asyncio.run(
            study.compare(
                self.plan["order"]["one"], self.repo, self.ticket, target, self.client, ask, trace
            )
        )
        row = dict(
            key="one",
            ticket=fingerprint(self.data["tickets"]["one"]),
            hit=fingerprint(target),
            arms=arms,
            ledger=ledger,
            calls=trace.close(),
            session=dict(
                arm=study.MODEL.arm,
                session_sha256="7" * 64,
                exited=True,
                removed=True,
                version=study.prior.VERSION,
            )
            if hit
            else None,
        )
        self.assertEqual(stages, ["edit", "reconsider"] if hit else [])
        return row

    def seal(self, row, hit=True):
        records = {"one": row}
        batch = dict(
            registration=fingerprint(self.plan), records=records, seal=fingerprint(records)
        )
        score.verify(self.data, self.plan, {"one": self.hit if hit else None}, batch)
        return batch

    def test_routing_has_cost_and_rules_do_not_claim_model_authorship(self):
        row = self.run_trial()
        batch = self.seal(row)
        self.assertEqual(
            score.costs(batch), dict(requests=2, tokens=38, completion=14, model_ms=16, reused=1)
        )
        self.assertEqual(len(row["calls"]), 5)
        for name, origin, requests in (
            ("rules", "rule", 0),
            ("ordered", "rule", 1),
            ("guided", "selected", 2),
        ):
            x = score.case(row["arms"][name], "passed")
            self.assertEqual((x["origin"], x["requests"]), (origin, requests))
            self.assertIs(x["corrected_hidden"], name != "rules")
            self.assertEqual(x["written"], int(name != "rules"))
            self.assertEqual(x["written_runs"], int(name != "rules"))
            self.assertEqual(x["routes"], int(name == "guided"))
        self.assertFalse(score.case(row["arms"]["guided"], "hidden_failed")["corrected_hidden"])

    def test_replay_checks_every_payload_and_builds_the_submitted_modules(self):
        batch = self.seal(self.run_trial())

        def run():
            with patch.object(
                study.prior.base.protocol, "inputs", return_value=(self.repo, self.ticket)
            ):
                return asyncio.run(score.replay(self.data, self.plan, {"one": self.hit}, batch, {}))

        programs, modules = run()
        self.assertEqual(len(programs), 3)
        self.assertEqual(set(programs), set(modules))
        self.assertEqual(programs["one", "rules"], programs["one", "guided"])
        self.ticket = autopilot.Ticket(**dict(self.data["tickets"]["one"], issue="different"))
        with self.assertRaises(ValueError):
            run()

    def test_reseal_cannot_hide_attribution_errors_or_incomplete_records(self):
        row = self.run_trial()
        for damage in [
            lambda x: x["calls"].pop(),
            lambda x: x["session"].update(exited=False),
            lambda x: x["ledger"].pop(),
            lambda x: x["ledger"][1].update(reused=False),
            lambda x: x["arms"]["guided"]["attempts"][1]["route"].update(pick="write"),
            lambda x: x["arms"]["guided"]["attempts"][1]["route"].update(outcome="none"),
            lambda x: x["arms"]["guided"]["attempts"][1]["route"]["turn"].update(elapsed_ms=0),
            lambda x: x["arms"]["guided"]["attempts"][1].update(origin="written"),
            lambda x: x["arms"]["rules"]["attempts"][0].update(origin="selected"),
            lambda x: x["arms"]["ordered"]["attempts"][0]["feedback"].update(repaired=[1]),
            lambda x: x["arms"]["guided"].update(modules=None),
            lambda x: x["arms"]["ordered"]["attempts"].pop(0),
        ]:
            copy = deepcopy(row)
            damage(copy)
            with self.assertRaises(ValueError):
                self.seal(copy)

    def test_unlocated_tasks_get_no_calls_and_remain_in_the_denominator(self):
        row = self.run_trial(False)
        self.seal(row, False)
        for arm in row["arms"].values():
            case = score.case(arm, "no_location")
            stats = score.metrics([case])
            self.assertEqual((stats["tasks"], stats["passed"], stats["edits"]), (1, 0, 0))
            self.assertIsNone(stats["execution_rate"])
            self.assertIsNone(stats["written_rate"])

    def test_all_arms_are_paired_and_model_order_alternates(self):
        for scope in study.st.POPULATIONS:
            _, base, _ = study.st.inputs(scope, check_archive=False)
            plan = study.register(base)
            self.assertEqual(plan["tasks"], base["tasks"])
            self.assertEqual(
                list(plan["order"].values())[:2],
                [["rules", "ordered", "guided"], ["rules", "guided", "ordered"]],
            )
