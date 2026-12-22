"""Cross-check the standalone R4-09 audit on synthetic trajectories and fresh receipts."""

import csv
import importlib.util
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from uuid import uuid4

from aetheros.history import repair_v4 as agent, study_v4 as study
from aetheros.history.admit_runner import fingerprint
from aetheros.history.repair_v2 import _ask
from aetheros.history.snapshot import digest
from test_pairs_v3_recount import error, read, turn


spec = importlib.util.spec_from_file_location("feedback_audit", study.PUBLIC / "recount.py")
audit = importlib.util.module_from_spec(spec)
spec.loader.exec_module(audit)

HEX = "a" * 64


def fresh(item):
    return dict(item, run_id=str(uuid4()), duration_ms=10)


def fixture(task, plan):
    key = task["key"]
    binding = dict(profile=plan["protocol"]["encoder"], parent=task["parent"]["commit"],
                   issue=task["issue"], files=task["readable"])
    index = dict(binding_sha256=fingerprint(binding), calls=2, elapsed_ms=5, encode_ms=2,
                 version="0.1.1", cosines=[123], input_sha256=HEX, vectors_sha256=HEX)
    index["sha256"] = fingerprint(index)
    ref = dict(path=task["writable"], symbol="example", function_start=1,
               start=1, end=3, revision=task["parent"]["commit"], sha256=HEX)
    menu = [dict(rank="1", path=ref["path"], symbol=ref["symbol"])]
    request = _ask("pick", agent.PICK, issue=task["issue"], options=menu, reply=dict(action=None, rank=None))
    pick = turn("pick", action="read", rank="1") if key != "Q4" else error("pick", "timeout", False)
    pick["input_sha256"] = fingerprint(request)
    events, attempts = [pick], []
    prop = dict(matches=[ref], selected=None, reads=[], attempts=attempts)
    if key == "Q4":
        attempts.append(agent._outcome("unknown", "unknown"))
    else:
        pick["turn"]["prompt_sha256"] = digest(request["goal"].encode())
        prop.update(selected=ref, reads=[1])
        events.extend([read(), turn("inspect", action="edit", rank="1", reason="context")])
        public = plan["controls"][key]["public"]
        for i, stage in enumerate(("edit", "correct"), 1):
            if i == 2:
                events.append(turn("rethink", failed_assumption="wrong", evidence="example", alternative="new"))
            events.append(turn(stage, action="edit", start="2", end="2", replacement=f"return {i}"))
            if key == "Q2" and i == 1:
                attempts.append(agent._outcome("invalid", "no_change"))
                continue
            passed = i == 2 or key == "Q3"
            patch, module = str(i).encode(), f"test {i}".encode()
            request = agent._probe(key, i, audit.PLAN, public["parent"], patch, module)
            result = fresh(public["fixed" if passed else "parent"])
            events.append(dict(stage="probe", grant=request["grant"], input_sha256=fingerprint(request),
                               public=result, tree=str(i)*40))
            attempts.append(agent._outcome("proposed" if passed else "public_failed",
                                           "public_pass" if passed else "no_effect", patch, module))
            if passed:
                break
    clocks = [100 * i for i in range(1, len(events)+1)]
    return dict(case=key, index=index, events=events, clocks=clocks, elapsed_ms=clocks[-1]+10, proposal=prop)


class RecountTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(TemporaryDirectory()))
        raw = (study.PUBLIC / "plan.json").read_bytes()
        self.plan = json.loads(raw)
        (self.root / "plan.json").write_bytes(raw)
        rows = [fixture(task, self.plan) for task in self.plan["protocol"]["cases"]]
        self.frozen = dict(plan_sha256=digest(raw), rows=rows)
        encoded = json.dumps(self.frozen).encode()
        (self.root / "frozen.json").write_bytes(encoded)
        self.batch = digest(encoded)
        grades = []
        for row in rows[:3]:
            fixed = self.plan["controls"][row["case"]]["fixed"]
            after, clean = [fresh(r) for r in fixed], [fresh(r) for r in fixed]
            if row["case"] == "Q2":
                after[1]["matched"] -= 1
                clean = []
            grades.append(dict(grant=study.pair_batch.approval(study._final(row), self.batch),
                               tree=row["events"][-1]["tree"], after=after, clean=clean))
        self.report = study.score(self.plan, self.frozen, self.batch, [*grades, None])
        self.write_report()

    def write_report(self):
        (self.root / "report.json").write_bytes(json.dumps(self.report).encode())
        lines = [f"{digest((self.root / name).read_bytes())}  {name}\n" for name in audit.FILES]
        (self.root / "SHA256SUMS").write_bytes("".join(lines).encode())

    def test_independent_recount_matches_production_and_csv(self):
        self.assertEqual(audit.verify(self.root), (self.plan, self.frozen, self.report))
        summary = self.report["summary"]
        self.assertEqual((summary["first"]["passed"], summary["final"]["passed"]), (1, 2))
        self.assertEqual((summary["feedback"], summary["executed_feedback"], summary["recovered"]), (2, 1, 1))
        path = self.root / "detail.csv"
        audit.export(path, self.report["rows"])
        with path.open(newline="", encoding="utf-8") as stream:
            rows = list(csv.DictReader(stream))
        self.assertEqual([x["final_status"] for x in rows], ["passed", "independent_failed", "passed", "unknown"])
        self.assertEqual(rows[-1]["final_total_tokens"], "")
        self.assertEqual((rows[0]["first_attempts"], rows[0]["final_attempts"]), ("3", "5"))
        with self.assertRaises(FileExistsError):
            audit.export(path, self.report["rows"])

    def test_rejects_drift_even_if_manifest_is_rewritten(self):
        self.report["summary"]["first"]["passed"] += 1
        self.write_report()
        with self.assertRaisesRegex(ValueError, "summary"):
            audit.verify(self.root)
        (self.root / "report.json").write_bytes(b"{}")
        with self.assertRaisesRegex(ValueError, "changed"):
            audit.verify(self.root)
        self.report["batch_sha256"] = HEX
        self.write_report()
        with self.assertRaisesRegex(ValueError, "binding"):
            audit.verify(self.root)

    def test_rejects_reused_tests_and_changes_to_actions_or_usage(self):
        grades = self.report["grades"]
        row = self.frozen["rows"][0]
        events = row["events"]
        for obj, key, value in [
            (events[4]["grant"], "action_sha256", HEX),
            (grades[0]["grant"], "action_sha256", HEX),
            (grades[0], "tree", "9"*40),
            (grades[0]["clean"][0], "run_id", grades[0]["after"][0]["run_id"]),
            (events[0]["turn"]["metrics"]["usage"], "total_tokens", 1),
            (events[4]["public"], "observed_sha256", HEX),
            (row["index"], "vectors_sha256", "0"*64),
            (row, "clocks", [1]*len(events)),
        ]:
            old, obj[key] = obj[key], value
            with self.subTest(key=key), self.assertRaises(ValueError):
                audit.recount(self.plan, self.frozen, self.batch, grades)
            obj[key] = old

    def test_changed_retest_fails_and_unapproved_grades_are_rejected(self):
        grades = self.report["grades"]
        grades[0]["clean"][0]["revision"] = "7"*64
        rows = audit.recount(self.plan, self.frozen, self.batch, grades)
        self.assertEqual(rows[0]["final"]["status"], "recheck_failed")
        grades[-1] = grades[0]
        with self.assertRaisesRegex(ValueError, "unapproved"):
            audit.recount(self.plan, self.frozen, self.batch, grades)
