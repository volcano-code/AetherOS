"""A newly frozen comparison may only read public inputs until the final row is sealed."""

import asyncio
from copy import deepcopy
import json
import unittest
from unittest.mock import patch

from aetheros.history import causal_search_study as s
from aetheros.history.admit_runner import fingerprint
from aetheros.history.ten_model import decode
from test_r53_agent import edit, out
from test_r53_search import draft
import test_r53_experiment as experiment


class Blind(unittest.TestCase):
    def setUp(self):
        st = experiment.Paired()
        st.setUp()
        st.hit["matched"] = True
        st.plan.update(scope="blind", order={"one": list(s.MODES)})
        self.st = st

    def entry(self, miss=False):
        st = self.st

        async def model(q):
            data = (
                draft("x*y")
                if "expr" in q["schema"]["properties"]["fix"]["properties"]
                else edit("return x+y")
            )
            raw = json.dumps(data)
            turn = dict(
                request_sha256=fingerprint(st.client.payload(q, s.MODEL.arm)),
                elapsed_ms=9,
                elapsed_ns=9000000,
                model=s.MODEL.pin,
                version=s.prior.VERSION,
                response=raw,
                finish="stop",
                usage=dict(prompt_tokens=12, completion_tokens=8, total_tokens=20),
            )
            turn["sha256"] = fingerprint(turn)
            return (*decode(q, raw, "stop"), turn)

        trace = s.prior.Witness(lambda code, *_: out(0, 3) if "*" in code else out(1, 4))
        hit = st.hit if not miss else None
        arms, costs, programs, files = asyncio.run(
            s.compare(list(s.MODES), st.repo, st.ticket, hit, st.client, model, trace)
        )
        self.assertEqual(set(programs), set(files))
        return dict(
            key="one",
            ticket=fingerprint(st.data["tickets"]["one"]),
            location=dict(choice=0, probes=[hit]) if hit else dict(choice=None, probes=[]),
            editable=bool(hit),
            hit=fingerprint(hit),
            encoder=dict(
                profile=fingerprint(s.prior.vector_index.profile()),
                query=s.digest(st.ticket.issue.encode()),
            ),
            search_calls=[],
            arms=arms,
            calls=trace.close(),
            ledger=costs,
            session=dict(
                arm=s.MODEL.arm,
                session_sha256="f" * 64,
                exited=True,
                removed=True,
                version=s.prior.VERSION,
            )
            if hit
            else None,
        )

    def verify(self, e):
        records = {"one": e}
        batch = dict(
            registration=fingerprint(self.st.plan), records=records, seal=fingerprint(records)
        )
        s.validate(self.st.data, self.st.plan, batch)
        return batch

    def test_miss_stays_in_the_denominator_but_needs_no_model(self):
        e = self.entry(True)
        self.verify(e)
        self.assertFalse(e["calls"])
        self.assertEqual(len(e["arms"]), 3)
        self.assertEqual(e["ledger"], [])

    def test_rules_old_and_new_have_independent_probes_and_distinct_authors(self):
        entry = self.entry()
        batch = self.verify(entry)
        self.assertEqual(len(entry["calls"]), 4)
        self.assertEqual(s.score.costs(batch)["requests"], 2)
        self.assertEqual(
            [r["origin"] for r in entry["arms"]["adaptive"]["attempts"]], ["written", "rule"]
        )
        self.assertEqual(entry["arms"]["guided"]["attempts"][0]["origin"], "written")
        self.assertEqual(entry["arms"]["rules"]["attempts"][0]["origin"], "rule")

    def test_resealing_cannot_hide_a_failed_probe_or_modification_of_authorship(self):
        base = self.entry()
        for change in (
            lambda e: e["calls"].pop(),
            lambda e: e["ledger"].reverse(),
            lambda e: e["arms"].pop("rules"),
            lambda e: e["arms"]["adaptive"]["attempts"][1].update(continued="f" * 64),
            lambda e: e["session"].update(removed=False),
            lambda e: e["arms"]["adaptive"]["attempts"][1].update(origin="written"),
            lambda e: e["arms"]["adaptive"]["attempts"][0].update(status="public_pass"),
            lambda e: e["encoder"].update(query="a" * 64),
            lambda e: e["location"]["probes"][0]["observations"][0].update(value=["value", True]),
            lambda e: e["calls"][0].update(observed=out(9, 9)),
        ):
            e = deepcopy(base)
            change(e)
            with self.assertRaises(ValueError):
                self.verify(e)

    def test_new_public_commitment_and_locations_must_be_unique(self):
        source = s.read(s.old.EV / "public.json")
        for key in ("issue", "parent", "commitment"):
            copy = deepcopy(source)
            copy["commitment"] = "f" * 64
            for i, t in enumerate(copy["tickets"].values()):
                t.update(parent=f"{i + 20:040x}", issue=f"changed public description {i}")
            if key == "commitment":
                copy[key] = source[key]
            else:
                copy["tickets"]["F01"][key] = source["tickets"]["F01"][key]
            with self.assertRaisesRegex(ValueError, "overlap|reused"):
                s.register(copy)

    def test_generation_refuses_to_run_with_labels_visible(self):
        with patch.object(s, "EV", s.old.EV):
            with self.assertRaisesRegex(ValueError, "already public"):
                asyncio.run(s.generate({}, {}, {}, None))
