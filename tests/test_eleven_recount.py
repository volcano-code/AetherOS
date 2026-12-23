"""Fabricated paired observations against the published plan, with no inference or test runner."""
from contextlib import redirect_stdout
from copy import deepcopy
import csv
from hashlib import sha256
from io import StringIO
import json
from pathlib import Path
import runpy
import sys
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch
from uuid import uuid4

from aetheros.history import eleven_study

ROOT = Path(__file__).resolve().parents[1]/"docs/evidence/r4-11"
audit = runpy.run_path(str(ROOT/"recount.py"))
stamp = audit["fingerprint"]
PLAN = audit["PLAN"]
KEYS = audit["KEYS"]


def encode(obj):
    return json.dumps(obj, indent=2, ensure_ascii=False).encode()


def sha(raw):
    return sha256(raw).hexdigest()


def signed(turn, **fields):
    turn.update(fields)
    turn["sha256"] = stamp({k: v for k, v in turn.items() if k != "sha256"})
    return turn


def synthetic(plan, arm, spec, kind, trace):
    key = spec["key"]
    controls = plan["controls"][key]
    wrong = [str(i) for i, e in enumerate(controls["public"]["parent"]["examples"], 1) if not e["passed"]]
    path = spec["writable"] if kind != "off_scope" else next(k for k in spec["readable"] if k != spec["writable"])
    cite = dict(path=path, revision=spec["parent"]["commit"], symbol=spec["symbol"],
                start=10, function_start=10, end=19, sha256=stamp(key))
    decision = dict(selected=cite, attempts=[], used_trace=True, consistent=True, paths=[[11] for _ in trace["paths"]],
                    candidates=[cite], static_rank=2)
    events = [dict(stage="read", input_sha256=stamp([key, "read"]), proof=[
        dict(tool=tool, args_sha256=stamp(tool), result_sha256=stamp(key),
             receipt=dict(effect_id=str(uuid4()), action_sha256="sha256:"+stamp(key), elapsed_ns=4))
        for tool in ("search", "read")])]

    def attempt(origin, passed=False, invalid=False):
        n = 1+sum(e["stage"] == "probe" for e in events)
        edits = [dict(at="2", new="return data")]
        if kind == "fix" and origin == "correct":
            edits.append(dict(at="4", new="return data[0]"))
        if origin != "operator":
            reply = dict(edits=edits)
            if origin == "correct" and decision["feedback"]["executed"]:
                reply["bad_row"] = wrong[0]
            turn = signed(dict(model=plan["model"]["arms"][arm][1], version="1.2.3",
                               request_sha256=stamp([key, arm, origin]), elapsed_ms=2, elapsed_ns=1234,
                               finish="length" if invalid else "stop", response="{" if invalid else json.dumps(reply),
                               usage=dict(prompt_tokens=16, completion_tokens=4, total_tokens=20)))
            events.append(dict(stage=origin, input_sha256=stamp([key, origin]), turn=turn))
        if invalid:
            outcome = dict(origin=origin, operation=None, patch_sha256=None, candidate_sha256=None, probe=None,
                           reason="output_truncated", status="invalid")
        else:
            public = dict(controls["public"]["fixed" if passed else "parent"], duration_ms=3, run_id=str(uuid4()))
            pair = dict(candidate_sha256=stamp([key, arm, n]), patch_sha256=stamp([n, arm, key]))
            changes = [dict(at=str(int(e["at"])+9), end=str(int(e["at"])+9), new=e["new"]) for e in edits]
            op = dict(rule="comparison", changes=changes) if origin == "operator" else changes
            outcome = dict(origin=origin, operation=op, probe=n, **pair,
                           reason="public_pass" if passed else "no_effect",
                           status="proposed" if passed else "public_failed")
            slot = dict(case=key, attempt=n, id=f"{key}-public-{n}")
            proposal = dict(scope="public_only", public_sha256=public["collection_sha256"], **pair)
            grant = eleven_study.s.pair_batch.approval(dict(slot=slot, proposal=proposal),
                                                        eleven_study.agent.grant(PLAN, arm))
            request = dict(stage="probe", slot=slot, proposal=proposal, grant=grant)
            events.append(dict(stage="probe", input_sha256=stamp(request), tree="f"*40, grant=grant, public=public))
        decision["attempts"].append(outcome)
        decision.update(reason=outcome["reason"], status=outcome["status"])
        if origin == "edit" and not passed:
            decision["feedback"] = eleven_study.agent.diagnose(
                controls["public"]["parent"], outcome, None if invalid else reply, None if invalid else public)

    if kind == "off_scope":
        decision.update(status=kind, reason=kind)
    elif kind in ("pass", "regression_failed", "independent_failed", "recheck_failed"):
        attempt("edit", passed=True)
    else:
        attempt("edit", invalid=kind == "invalid")
        attempt("correct", passed=kind == "fix", invalid=kind in ("invalid", "operator"))
        if kind == "operator":
            attempt("operator", passed=True)
    return dict(arm=arm, case=key, events=events, trace=deepcopy(trace), decision=decision, elapsed_ms=50)


def fixture():
    plan_raw = (ROOT/"plan.json").read_bytes()
    plan = json.loads(plan_raw)
    variants = {
        "q8": ("pass", "fix", "operator", "invalid", "regression_failed", "independent_failed",
               "recheck_failed", "public_failed", "off_scope", "invalid"),
        "r32": ("pass", "invalid", "pass", "pass", "pass", "invalid",
                "public_failed", "invalid", "off_scope", "invalid"),
    }
    traces = dict(plan_sha256=PLAN, records={})
    for spec in plan["tasks"]:
        key = spec["key"]
        p = plan["controls"][key]["public"]["parent"]
        file = spec["writable"] if key != "V09" else next(k for k in spec["readable"] if k != spec["writable"])
        line = [file, spec["symbol"].split(".")[-1], 10, 11, "line"]
        traces["records"][key] = dict(run_id=str(uuid4()), duration_ms=7, backend=plan["backend"],
                                      files_sha256=stamp(key), revision=stamp([key]), public_sha256=p["collection_sha256"],
                                      paths=[[line] for _ in p["examples"]], outputs=[e["actual"] for e in p["examples"]])
    frozen = dict(plan_sha256=PLAN, trace_sha256=sha(encode(traces)), rows=[], sessions=[], generation_ms=1000)
    for arm, kinds in variants.items():
        for keys in (KEYS[:6], KEYS[6:]):
            frozen["sessions"].append(dict(arm=arm, session_sha256=stamp([arm, keys]), version="1.2.3",
                                           keys=keys, exited=True, removed=True, elapsed_ms=500))
        for spec, kind in zip(plan["tasks"], kinds, strict=True):
            frozen["rows"].append(synthetic(plan, arm, spec, kind, traces["records"][spec["key"]]))
    batch = sha(encode(frozen))
    grades = []
    for row in frozen["rows"]:
        if row["decision"]["status"] != "proposed":
            grades.append(None)
            continue
        arm, key = row["arm"], row["case"]
        grant = eleven_study.s.pair_batch.approval(eleven_study.final(row), eleven_study.agent.grant(batch, arm))
        kind = variants[arm][KEYS.index(key)]
        checks = plan["controls"][key]["fixed"]
        after = [dict(r, run_id=str(uuid4()), duration_ms=4) for r in checks]
        if kind in ("regression_failed", "independent_failed"):
            after[int(kind == "independent_failed")]["matched"] -= 1
            clean = []
        else:
            clean = [dict(r, run_id=str(uuid4())) for r in after]
            if kind == "recheck_failed":
                clean[0]["observed_sha256"] = "0"*64
        grades.append(dict(grant=grant, tree="f"*40, after=after, clean=clean))
    # The production scorer receives synthetic receipts only. Compare its complete
    # output with the separately implemented standard-library arithmetic.
    report = eleven_study.score(plan, frozen, batch, grades)
    return plan_raw, plan, traces, frozen, report


class Recount(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.raw, *cls.docs = fixture()

    def test_paired_statistics_match_and_count_shared_traces_in_each_arm(self):
        self.assertEqual(sha(self.raw), PLAN)
        summary = audit["recount"](*self.docs)
        self.assertEqual(summary["paired"], dict(both=2, q8_only=1, r32_only=2, neither=5))
        q, r = summary["q8"], summary["r32"]
        self.assertEqual((q["passed"], q["model_only"], q["recovered_after_execution"]), (3, 2, 2))
        self.assertEqual((q["target_met"], r["target_met"]), (False, True))
        self.assertEqual((q["generation_ms"], r["generation_ms"]), (500, 500))
        self.assertEqual((q["tracing_ms"], r["tracing_ms"]), (70, 70))
        self.assertTrue(self.docs[-1]["rows"][1]["coordinated"])

    def reject(self, mutation):
        plan, traces, frozen, report = deepcopy(self.docs)
        mutation(traces, frozen, report)
        with self.assertRaises(ValueError):
            audit["recount"](plan, traces, frozen, report)

    def test_pairing_identity_time_and_receipt_ownership(self):
        for mutate in (
            lambda t, f, r: t["records"]["V02"].update(duration_ms=999),
            lambda t, f, r: f["rows"][10]["trace"].update(outputs=[]),
            lambda t, f, r: f["rows"][10]["events"][1].update(input_sha256=stamp("other")),
            lambda t, f, r: f["sessions"][0].update(exited=False),
            lambda t, f, r: f["sessions"][1].update(session_sha256=f["sessions"][0]["session_sha256"]),
            lambda t, f, r: f["sessions"][2].update(keys=["V01"]*6),
            lambda t, f, r: f["sessions"][1].update(elapsed_ms=0),
            lambda t, f, r: f.update(generation_ms=900),
            lambda t, f, r: f["rows"][0]["events"][0]["proof"][0]["receipt"].update(
                effect_id=f["rows"][10]["events"][0]["proof"][0]["receipt"]["effect_id"]),
            lambda t, f, r: signed(f["rows"][0]["events"][1]["turn"], model="0"*64),
            lambda t, f, r: signed(f["rows"][0]["events"][1]["turn"], version="1.1.1"),
            lambda t, f, r: signed(f["rows"][0]["events"][1]["turn"],
                                   usage=dict(prompt_tokens=4000, completion_tokens=200, total_tokens=4200)),
        ):
            with self.subTest(mutation=mutate):
                self.reject(mutate)

    def test_feedback_and_authorizations_cannot_be_swapped(self):
        for mutate in (
            lambda t, f, r: f["rows"][1]["decision"]["feedback"].update(actual=["OK"]*3),
            lambda t, f, r: f["rows"][1]["decision"]["feedback"].update(regressed=["1"]),
            lambda t, f, r: signed(f["rows"][1]["events"][3]["turn"],
                                   response='{"bad_row":"42","edits":[{"at":"2","new":"return data"}]}'),
            lambda t, f, r: f["rows"][1]["decision"]["attempts"][0].update(reason="partial"),
            lambda t, f, r: f["rows"][2]["decision"]["attempts"].extend(
                deepcopy(f["rows"][2]["decision"]["attempts"][2:])*12),
            lambda t, f, r: f["rows"][0]["events"][2].update(grant=f["rows"][10]["events"][2]["grant"]),
            lambda t, f, r: f["rows"][0]["events"][2].update(input_sha256="1"*64),
            lambda t, f, r: r["grades"][0].update(grant=r["grades"][10]["grant"]),
            lambda t, f, r: r["grades"][0].update(tree="0"*40),
            lambda t, f, r: r["grades"][0].update(clean=r["grades"][0]["after"]),
            lambda t, f, r: r["grades"][5].update(clean=r["grades"][0]["clean"]),
            lambda t, f, r: r["rows"][2].update(source="correct"),
            lambda t, f, r: r["summary"]["paired"].update(both=10),
        ):
            with self.subTest(mutation=mutate):
                self.reject(mutate)

    def test_bad_row_and_invalid_responses_are_not_interchangeable(self):
        edits = [{"at": "3", "new": "return 2"}]
        for body, reason in ((dict(edits=edits, bad_row="2"), None),
                             (dict(edits=edits, bad_row="1"), "invalid_reply"),
                             (dict(edits=edits), "invalid_reply")):
            turn = dict(response=json.dumps(body), finish="stop")
            self.assertEqual(audit["answer"](turn, ["2"], 4), (None if reason else edits, reason))

    def test_index_linkage_and_exclusive_csv(self):
        root = Path(self.enterContext(TemporaryDirectory()))
        contents = [self.raw, *map(encode, self.docs[1:])]
        lines = []
        for name, raw in zip(audit["FILES"], contents, strict=True):
            (root/name).write_bytes(raw)
            lines.append(sha(raw)+"  "+name)
        index = root/"SHA256SUMS"
        index.write_text("\n".join(lines)+"\n", encoding="ascii")
        self.assertEqual(audit["checked"](root), (self.docs[0], self.docs[2], self.docs[3]))
        target = root/"out.csv"
        with patch.dict(audit["main"].__globals__, ROOT=root), redirect_stdout(StringIO()), \
                patch.object(sys, "argv", ["recount.py", "--csv", str(target)]):
            audit["main"]()
            with self.assertRaises(FileExistsError):
                audit["main"]()
        with target.open(encoding="utf-8", newline="") as stream:
            self.assertEqual(len(list(csv.DictReader(stream))), 20)
        index.write_text("\n".join(reversed(lines))+"\n", encoding="ascii")
        with self.assertRaises(ValueError):
            audit["checked"](root)
        raw = encode(self.docs[1])+b"\n"
        (root/"traces.json").write_bytes(raw)
        lines[1] = sha(raw)+"  traces.json"
        index.write_text("\n".join(lines)+"\n", encoding="ascii")
        with self.assertRaisesRegex(ValueError, "unbound evidence"):
            audit["checked"](root)
