"""Offline R4-08 recount on a synthetic study, including non-passing terminal states."""

from copy import deepcopy
from hashlib import sha256
import importlib.util
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch
from uuid import uuid4

from aetheros.history import study_v3, repair_v2
from aetheros.history.admit_runner import fingerprint


PATH = Path(__file__).resolve().parents[1] / "docs/evidence/r4-08/recount.py"
spec = importlib.util.spec_from_file_location("study_recount", PATH)
audit = importlib.util.module_from_spec(spec)
spec.loader.exec_module(audit)

BACKEND = study_v3.DockerTestBackend(study_v3.PYTEST_IMAGE).digest
PROFILE = dict(model="bge-m3:latest", dimension=1024, scale=10**9, batch=8,
               limit=512, network="none", truncate=False)
HEX = "1" * 64
FILE = "src/package/demo.py"
REF = dict(path=FILE, symbol="start", function_start=10, start=10, end=13,
           revision="a" * 40, sha256=HEX)
ANOTHER = dict(REF, symbol="other", function_start=5, start=5, end=8)
USAGE = dict(prompt_tokens=12, completion_tokens=8, total_tokens=20)


def encode(value):
    return (json.dumps(value, indent=2, ensure_ascii=False) + "\n").encode()


def sha(data):
    return sha256(data).hexdigest()


def tests(failed=None):
    return [dict(run_id=str(uuid4()), suite=s, matched=4 if s != failed else 3,
                 total=4, backend_digest=BACKEND, collection_sha256=HEX, revision=HEX,
                 observed_sha256=HEX, duration_ms=6) for s in ("native", "independent")]


def synthetic_plan():
    cases, controls = [], {}
    for key in ("P1", "P2", "P3"):
        cases.append(dict(key=key, issue=key, writable=FILE, parent=dict(commit="a" * 40), readable={FILE: HEX}))
        controls[key] = dict(parent=[dict(t, matched=2) for t in tests()], fixed=tests())
    model = dict(local=dict(network="none"), paid_calls=0, fallback=False, budget=dict(output_tokens=256))
    return dict(protocol=dict(version="R4-08.1", cases=cases, schedule=audit.SLOTS, backend_digest=BACKEND,
                              encoder=PROFILE.copy(), model=model, edit_budget_b=dict(output_tokens=384)),
                controls=controls)


def index(key):
    binding = dict(profile=PROFILE, parent="a" * 40, files={FILE: HEX}, issue=key)
    data = dict(binding_sha256=fingerprint(binding), encode_ms=5, elapsed_ms=15, calls=2,
                version="0.1.2", input_sha256=HEX, vectors_sha256=HEX, cosines=[4, 5])
    return dict(data, sha256=fingerprint(data))


def bind_menu(matches, key, event):
    menu = [dict(path=row["path"], symbol=row["symbol"], rank=str(i))
            for i, row in enumerate(matches, 1)]
    request = repair_v2._ask("pick", repair_v2.PICK, issue=key, options=menu,
                             reply=dict(action=None, rank=None))
    event["input_sha256"] = fingerprint(request)
    if "turn" in event:
        event["turn"]["prompt_sha256"] = sha(request["goal"].encode())
    return event


def runtime():
    return dict(session_sha256=sha(uuid4().bytes), cleanup_confirmed=True,
                termination_confirmed=True, requests=1)


def turn(stage, **reply):
    text = json.dumps(reply)
    obs = dict(done_reason="stop", elapsed_ns=10, response_sha256=sha(text.encode()),
               ollama_version="0.13.4")
    metrics = dict(usage=USAGE.copy(), provider_ms=15, usage_source="ollama", live_attempts=0,
                   provider_attempts=1, local_inference=obs, estimated_micro_usd=None,
                   price_basis=None, billed_cost=None)
    record = dict(response=text, metrics=metrics, runtime=runtime(), prompt_sha256=HEX)
    return dict(stage=stage, input_sha256=HEX, turn=record)


def error(stage, category, known):
    info = dict(category=category, runtime=runtime(), usage=USAGE.copy() if known else None,
                provider_ms=15 if known else None)
    return dict(stage=stage, input_sha256=HEX, error=info)


def read():
    proof = []
    for name in ("search", "read"):
        info = dict(effect_id=str(uuid4()), action_sha256="sha256:" + HEX, elapsed_ns=5)
        proof.append(dict(tool=name, args_sha256=HEX, result_sha256=HEX, receipt=info))
    return dict(stage="read", input_sha256=HEX, proof=proof)


def synthetic_row(slot):
    name = slot["id"]
    proposal = dict(matches=[REF], selected=None, reads=[], refusals=[], candidate_sha256=None,
                    patch_sha256=None, status="stopped")
    events = [turn("pick", action="read", rank="1")]
    if name == "P2-A":
        events = [turn("pick", action="stop", rank="0")]
    elif name == "P2-B":
        events = [error("pick", "timeout", False)]
        proposal["status"] = "unknown"
    else:
        proposal.update(selected=REF, reads=[1], status="proposed", candidate_sha256=HEX,
                        patch_sha256=HEX)
        events.extend([read(), turn("inspect", action="edit", rank="1.0", reason="observed")])
        if name == "P1-B":
            proposal.update(refusals=["output_truncated"], matches=[REF, ANOTHER],
                            reads=[1, 2], selected=ANOTHER)
            events[-1] = turn("inspect", action="read", rank="2", reason="check another")
            events.extend([read(), turn("inspect", action="edit", rank="2", reason="now supported"),
                           error("edit", "output_truncated", True)])
        stage = "correct" if name == "P1-B" else "edit"
        if slot["arm"] == "B":
            line = str(proposal["selected"]["end"])
            events.append(turn(stage, action="edit", start=line, end=line, replacement="return 2"))
        else:
            events.append(turn(stage, action="edit", before="1", replacement="2"))
    bind_menu(proposal["matches"], slot["case"], events[0])
    encoded = index(slot["case"]) if slot["arm"] == "B" else None
    return dict(slot=slot, arm=slot["arm"], events=events, proposal=proposal, index=encoded,
                elapsed_ms=100)


def grant(row, batch):
    subject = dict(batch=batch, slot=row["slot"], proposal=row["proposal"],
                   scope="temporary_git_index_and_isolated_tests")
    raw = json.dumps(subject, sort_keys=True, ensure_ascii=False, separators=(",", ":")).encode()
    return dict(status="approved", by="scripted-evaluation", action_sha256=sha(raw))


def grade(row, batch):
    name = row["slot"]["id"]
    if row["proposal"]["status"] != "proposed":
        return None
    runs = tests("independent" if name == "P1-A" else None)
    clean = [] if name == "P1-A" else tests()
    if name == "P3-B":
        clean[0]["observed_sha256"] = "2" * 64
    return dict(grant=grant(row, batch), tree="3" * 40, after=runs, clean=clean)


class PairRecount(unittest.TestCase):
    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.plan = synthetic_plan()
        self.pin = sha(encode(self.plan))
        self.enterContext(patch.object(audit, "PLAN", self.pin))
        self.rows = [synthetic_row(slot) for slot in audit.SLOTS]
        self.frozen = dict(plan_sha256=self.pin, rows=self.rows)
        self.batch = sha(encode(self.frozen))
        self.grades = [grade(r, self.batch) for r in self.rows]
        rows = self.recount()
        self.report = dict(batch_sha256=self.batch, grades=self.grades, rows=rows,
                           summary=audit.summarize(rows))

    def recount(self):
        return audit.derive(self.plan, self.frozen, self.batch, self.grades)

    def save(self):
        lines = []
        blobs = [self.plan, self.frozen, self.report]
        for name, data in zip(audit.FILES, blobs, strict=True):
            raw = encode(data)
            (self.root / name).write_bytes(raw)
            lines.append(f"{sha(raw)}  {name}\n")
        manifest = "".join(lines).encode()
        (self.root / "SHA256SUMS").write_bytes(manifest)
        return sha(manifest)

    def test_rebuilds_both_orders_unknown_and_truncated_usage(self):
        summary = audit.check(self.root, self.save())
        official = study_v3.score(self.plan, self.frozen, self.batch, self.grades)
        self.assertEqual(self.report, official)
        self.assertEqual(summary["arms"]["A"]["encoding_ms"], 0)
        self.assertEqual(summary["arms"]["B"]["encoding_ms"], 45)
        self.assertEqual(summary["grid"], dict(A=1, B=1, AB=0, neither=1))
        self.assertEqual(summary["valid_pairs"], 2)
        b = summary["arms"]["B"]
        self.assertFalse(b["complete"])
        self.assertEqual((b["confirmed"], b["attempts"], b["known_tokens"]), (8, 9, 160))
        self.assertEqual((b["corrections"], b["mcp_calls"], b["test_ms"]), (1, 6, 48))
        self.assertEqual(b["statuses"], dict(passed=1, unknown=1, recheck_failed=1))
        self.assertEqual(summary["arms"]["A"]["statuses"],
                         dict(independent_failed=1, stopped=1, passed=1))
        self.assertIsNone(self.report["rows"][2]["provider_ms"])
        self.assertIsNone(self.report["rows"][2]["usage"]["total_tokens"])

    def test_file_index_plan_and_report_are_independently_bound(self):
        self.save()
        with self.assertRaisesRegex(ValueError, "untrusted index"):
            audit.check(self.root, HEX)
        (self.root / "frozen.json").write_bytes(b"{}")
        with self.assertRaisesRegex(ValueError, "frozen.json"):
            audit.check(self.root)
        self.plan["extra"] = 1
        with self.assertRaisesRegex(ValueError, "unregistered"):
            audit.check(self.root, self.save())
        self.plan.pop("extra")
        self.report["summary"]["valid_pairs"] = 3
        with self.assertRaisesRegex(ValueError, "summary"):
            audit.check(self.root, self.save())
        self.report["rows"][0]["confirmed"] = True
        with self.assertRaisesRegex(ValueError, "slot counters"):
            audit.check(self.root, self.save())

    def test_rejects_stage_drift_duplicate_events_and_false_corrections(self):
        row = self.rows[1]
        events = row["events"]
        for target, key, value in (
                (row, "elapsed_ms", 72), (row, "arm", "A"),
                (events[-1], "stage", "edit"), (events[-2]["error"], "category", "timeout"),
                (events[1]["proof"][0], "tool", "read"),
                (events[3], "proof", events[1]["proof"]),
                (events[-2]["error"]["runtime"], "cleanup_confirmed", False),
                (events[0]["turn"]["metrics"]["usage"], "total_tokens", 1),
                (events[0]["turn"]["metrics"], "live_attempts", 1),
                (events[0]["turn"]["metrics"]["local_inference"], "done_reason", "length"),
                (events[-1]["turn"], "runtime", events[0]["turn"]["runtime"]),
                (row["proposal"], "reads", [1, 1])):
            with self.subTest(key=key), patch.dict(target, {key: value}), self.assertRaises(ValueError):
                self.recount()

    def test_grades_need_unique_runs_and_exact_approval(self):
        first, second = self.grades[:2]
        duplicate = deepcopy(second["after"])
        for target, key, value in (
                (second["grant"], "action_sha256", HEX),
                (second["after"][0], "duration_ms", False),
                (second["after"][1], "total", 5),
                (second["after"][0], "collection_sha256", "2" * 64),
                (second, "clean", duplicate), (first, "clean", tests())):
            with self.subTest(key=key), patch.dict(target, {key: value}), self.assertRaises(ValueError):
                self.recount()
        self.grades[2] = first
        with self.assertRaisesRegex(ValueError, "without candidate"):
            self.recount()

    def test_apply_failure_and_missing_read_are_not_test_outcomes(self):
        candidate = self.grades[0]
        candidate.update(tree=None, clean=[], after=[])
        row = self.rows[2]
        picked = bind_menu(row["proposal"]["matches"], "P2", turn("pick", action="read", rank="1"))
        row["events"] = [picked, dict(
            stage="read", input_sha256=HEX, error=dict(category="unconfirmed_read",
                                                     usage=None, provider_ms=None, runtime={}))]
        result = self.recount()
        self.assertEqual(result[0]["status"], "apply_failed")
        self.assertEqual(result[2]["status"], "unknown")
        self.assertEqual((result[2]["attempts"], result[2]["mcp_calls"]), (1, 0))
        self.assertEqual(audit.summarize(result)["valid_pairs"], 1)
        row["events"].append(read())
        with self.assertRaisesRegex(ValueError, "extra event"):
            self.recount()

    def test_no_matches_requires_no_calls_or_consumption(self):
        row = self.rows[3]
        row["proposal"].update(matches=[], status="no_matches")
        with self.assertRaisesRegex(ValueError, "extra event"):
            self.recount()
        row["events"] = []
        missing = self.recount()[3]
        self.assertEqual(missing["attempts"], 0)
        self.assertEqual(missing["usage"], dict.fromkeys(audit.TOKENS))

    def test_encoding_is_required_only_in_b_and_bound_to_the_correct_task(self):
        a, b = self.rows[:2]
        with patch.dict(a, index=b["index"]), self.assertRaises(ValueError):
            self.recount()
        for data in (None, self.rows[2]["index"], dict(b["index"], encode_ms=1)):
            with patch.dict(b, index=data), self.assertRaises(ValueError):
                self.recount()
        for key, bad in (("encode_ms", 16), ("elapsed_ms", 30), ("calls", 3), ("calls", 2.0),
                         ("version", "x"), ("vectors_sha256", ""), ("cosines", [True, 1]),
                         ("cosines", [10**9 + 1]), ("cosines", [])):
            data = dict(b["index"], **{key: bad})
            data.pop("sha256")
            data["sha256"] = fingerprint(data)
            with self.subTest(key=key), patch.dict(b, index=data), self.assertRaises(ValueError):
                self.recount()

    def test_only_compact_edits_may_use_larger_budget(self):
        def usage(output):
            return dict(prompt_tokens=12, completion_tokens=output, total_tokens=output + 12)

        a, b = self.rows[:2]
        events = b["events"]
        for step, output in [(events[-1], 385), (events[0], 257), (a["events"][-1], 257)]:
            with patch.dict(step["turn"]["metrics"], usage=usage(output)), self.assertRaises(ValueError):
                self.recount()
        events[-1]["turn"]["metrics"]["usage"] = usage(384)
        rows = self.recount()
        self.assertEqual(rows[1]["usage"]["total_tokens"], 476)
        self.assertEqual(rows, study_v3.score(self.plan, self.frozen, self.batch, self.grades)["rows"])

    def test_compact_ranges_guard_and_duplicate_correction(self):
        b = self.rows[1]
        events = b["events"]

        def correction(action, start, end, replacement="return 2"):
            events[-1] = turn("correct", action=action, start=start, end=end, replacement=replacement)

        for action, first, last in (("edit", "2", "3"), ("insert", "6", "7"),
                                    ("edit", "7", "6"), ("guard", "1", "1")):
            correction(action, first, last)
            with self.assertRaises(ValueError):
                self.recount()
        correction("guard", "0", "0", "if x: return 1")
        self.assertEqual(self.recount()[1]["status"], "passed")
        events[-2] = turn("edit", action="edit", start="8", end="8", replacement="return 2")
        correction("edit", "8", "8", "    return 2  ")
        b["proposal"].update(status="invalid", patch_sha256=None, candidate_sha256=None,
                             refusals=["protected_effect", "duplicate_edit"])
        self.grades[1] = None
        self.assertEqual(self.recount()[1]["status"], "invalid")
        correction("edit", "8", "8", "return 3")
        with self.assertRaises(ValueError):
            self.recount()

    def test_retrieval_menu_and_proof_are_bound(self):
        row = self.rows[1]
        for change in (dict(input_sha256=HEX),
                       dict(turn=dict(row["events"][0]["turn"], prompt_sha256=HEX))):
            with patch.dict(row["events"][0], change), self.assertRaises(ValueError):
                self.recount()
        with patch.dict(row["proposal"], matches=[ANOTHER, REF]), self.assertRaises(ValueError):
            self.recount()
