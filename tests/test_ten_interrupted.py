"""Synthetic T09 evidence only. No checkout, inference, containers or private testing."""
from copy import deepcopy
from pathlib import Path
import runpy
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch
from uuid import uuid4

from aetheros.history import function_search, ten_interrupted as audit
from aetheros.history.admit_runner import fingerprint
from aetheros.history.pilot_batch import save
from test_repair_v2 import SMALL, evidence
from test_repair_v4 import PIN, Fake, receipt
from test_ten_agent import turn


def controls():
    public, suites = {}, {}
    for side in ("parent", "fixed"):
        success = side == "fixed"
        r = receipt(["5" if success else "-1", "1"])
        r["examples"].append(dict(input="1,1", actual="2", expected="2", passed=True))
        r.update(total=3, matched=3 if success else 2,
                 observed_sha256=fingerprint([x["actual"] for x in r["examples"]]))
        public[side] = r
        suites[side] = [dict(r, run_id=str(uuid4()), suite=name, collection_sha256=k*64,
                             total=5, matched=5 if success else 3)
                        for k, name in (("b", "regression"), ("c", "independent"))]
    return dict(public=public, **suites)


class Interrupted(unittest.TestCase):
    def setUp(self):
        hits = function_search.search(SMALL.files, SMALL.revision, SMALL.issue, k=3, hybrid=True)
        self.enterContext(patch.object(audit.agent.search_v3, "replay", return_value=hits))
        self.data = dict(schedule=audit.catalog.KEYS, controls={}, tasks=[])
        self.index = dict(elapsed_ms=9)
        self.cases = []
        rows = []
        for key in audit.catalog.KEYS:
            case = Fake()
            case.key, case.target, case.symbol, case.repository = key, SMALL.target, "add", "test"
            self.cases.append(case)
            self.data["controls"][key] = ctl = controls()
            self.data["tasks"].append(dict(key=key, repository="test", writable=SMALL.target,
                                           readable=list(SMALL.files), parent=dict(commit=SMALL.revision)))
            parent = ctl["public"]["parent"]
            flow = audit.agent.plan(key, SMALL, self.index, parent, PIN)
            locate = next(flow)
            rank = dict(rank="1")
            recorded = turn(locate, rank)
            recorded.update(elapsed_ms=3)
            recorded["sha256"] = fingerprint({k: v for k, v in recorded.items() if k != "sha256"})
            events = [dict(stage="locate", input_sha256=fingerprint(locate), turn=recorded)]
            read = flow.send((rank, None))
            proof = evidence(read["citation"], read["code"], None)
            events.append(dict(stage="read", input_sha256=fingerprint(read), proof=proof))
            edit = flow.send(None)
            row = dict(case=key, index=self.index, events=events)
            if key == "T09":
                pending = dict(stage="edit", input_sha256=fingerprint(edit))
                decision = audit._prefix(SMALL, parent, PIN, self.index, events, pending, set())
                row.update(decision=decision, pending=pending)
                flow.close()
            else:
                abstain = dict(cause="No solution", changes=[])
                events.append(dict(stage="edit", input_sha256=fingerprint(edit), turn=turn(edit, abstain)))
                with self.assertRaises(StopIteration) as stop:
                    flow.send((abstain, None))
                row.update(decision=stop.exception.value[0], elapsed_ms=10)
            rows.append(row)
        self.enterContext(patch.object(audit.catalog, "cohort", return_value=self.cases))
        self.indices = {k: self.index for k in audit.catalog.KEYS}
        self.enterContext(patch.object(audit.s.pair_protocol, "load_checked", return_value=self.indices))
        self.frozen = dict(plan_sha256=PIN, catalog_sha256=audit.study.CATALOG, rows=rows,
                           generation_ms=93, usage_is_lower_bound=True,
                           termination=dict(case="T09", stage="edit", driver_exit=143, session_sha256="c"*64,
                                            version="1.2.3", state_before_removal="running", removed=True),
                           continuation=dict(case="T10", generation_ms=15, session=dict(
                               session_sha256="d"*64, version="1.2.3", exited=True, removed=True)))

    def test_replay_and_accounting_preserve_the_missing_receipt(self):
        original = deepcopy(self.frozen)
        jobs = audit.reconstruct(None, self.data, PIN, self.frozen)
        self.assertEqual(len(jobs), 10)
        self.assertIsNone(jobs[8][2])
        report = audit.score(self.data, self.frozen, "e"*64, [None]*10)
        self.assertEqual(self.frozen, original)
        summary, row = report["summary"], report["rows"][8]
        self.assertEqual(summary["tasks"], 10)
        self.assertEqual(summary["statuses"], dict(stopped=9, interrupted=1))
        self.assertEqual(summary["model_calls"], 19)
        self.assertEqual(summary["pending_requests"], 1)
        self.assertEqual(summary["generation_ms"], 93)
        self.assertIs(summary["usage_is_lower_bound"], True)
        self.assertEqual((row["model_calls"], row["generation_ms"], row["total_tokens"]), (1, 3, 36))
        self.assertFalse(row["public_runs"])
        self.assertIsNone(row["source"])
        with self.assertRaises(ValueError):
            audit.score(self.data, self.frozen, "e"*64, [None]*8+[{}]+[None])

    def test_prefix_tampering_is_rejected(self):
        for field in ("locate", "read", "pending", "decision", "extra", "elapsed", "duplicate"):
            bad = deepcopy(self.frozen)
            row = bad["rows"][8]
            if field == "locate":
                row["events"][0]["turn"]["response"] = "{}"
            if field == "read":
                row["events"][1]["proof"].pop()
            if field == "pending":
                row["pending"]["input_sha256"] = "9"*64
            if field == "decision":
                row["decision"]["reason"] = "abstained"
            if field == "extra":
                row["events"].append(bad["rows"][0]["events"][2])
            if field == "elapsed":
                row["elapsed_ms"] = 3
            if field == "duplicate":
                row["events"][1]["proof"] = bad["rows"][0]["events"][1]["proof"]
            with self.subTest(field=field), self.assertRaises(ValueError):
                audit.reconstruct(None, self.data, PIN, bad)

    def test_session_duration_and_denominator_are_bound(self):
        for field in ("exited", "same", "elapsed", "extra", "skip", "swapped"):
            bad = deepcopy(self.frozen)
            if field == "exited":
                bad["termination"]["exited"] = True
            if field == "same":
                bad["continuation"]["session"]["session_sha256"] = bad["termination"]["session_sha256"]
            if field == "elapsed":
                bad["generation_ms"] = 94
            if field == "extra":
                bad["session"] = bad["continuation"]["session"]
            if field == "skip":
                del bad["rows"][8]
            if field == "swapped":
                bad["rows"].reverse()
            with self.subTest(field=field), self.assertRaises(ValueError):
                audit._validate(bad)

    def test_no_extra_or_unbound_dispatch(self):
        path = Path(self.enterContext(TemporaryDirectory()))
        save(path/"started.json", dict(plan_sha256=PIN, catalog_sha256=audit.study.CATALOG))
        for name in ("termination", "continuation"):
            save(path/(name+".json"), self.frozen[name])
        for row in self.frozen["rows"]:
            job = path / row["case"]
            job.mkdir()
            (job/"02-read").mkdir()
            (job/"02-read/reads.sqlite").touch()
            if row["case"] == "T09":
                save(job/"03-edit.started", row["pending"])
            else:
                save(job/"row.json", row)
            for i, e in enumerate(row["events"], 1):
                name = f"{i:02}-" + e["stage"]
                save(job/(name+".json"), e)
                save(job/(name+".started"), {k: e[k] for k in ("stage", "input_sha256")})
        audit._ledger(path, self.frozen, sealed=False)
        for name in ("T01/04-correct.started", "T09/row.json", "T09/03-edit.json", "grading.json"):
            (path/name).touch()
            with self.subTest(name=name), self.assertRaises(ValueError):
                audit._ledger(path, self.frozen, sealed=False)
            (path/name).unlink()
        (path/"T09/01-locate.started").write_text("{}")
        with self.assertRaises(ValueError):
            audit._ledger(path, self.frozen, sealed=False)

    def test_independent_recount(self):
        report = audit.score(self.data, self.frozen, "e"*64, [None]*10)
        independent = runpy.run_path(str(audit.study.PUBLIC/"recount.py"))
        plan = dict(catalog_sha256=audit.study.CATALOG, schedule=audit.catalog.KEYS,
                    backend=self.data["controls"]["T01"]["public"]["parent"]["backend_digest"],
                    model=audit.agent.model.profile(), limits=audit.study.policy()["limits"])
        frozen = dict(self.frozen, plan_sha256=independent["PLAN"])
        recount = independent["recount"]
        constants = dict(SYMBOLS={k: "add" for k in audit.catalog.KEYS},
                         PENDING_EDIT=frozen["rows"][8]["pending"]["input_sha256"])
        with patch.dict(recount.__globals__, constants):
            self.assertEqual(recount(self.data, self.indices, plan, frozen, report), report["summary"])
            report["summary"]["model_calls"] += 1
            with self.assertRaises(ValueError):
                recount(self.data, self.indices, plan, frozen, report)
