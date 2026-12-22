"""Only the preregistration and synthetic slots, never a real evaluation run."""

from hashlib import sha256
import importlib.util
import json
from pathlib import Path
import shutil
import subprocess
import sys
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch
from uuid import uuid4

EVIDENCE = Path(__file__).resolve().parents[1] / "docs/evidence"
SCRIPT = EVIDENCE / "r4-06/replay.py"
spec = importlib.util.spec_from_file_location("portable", SCRIPT)
audit = importlib.util.module_from_spec(spec)
spec.loader.exec_module(audit)
PLAN = (EVIDENCE / "r4-05/protocol.json").read_bytes()


def encode(value):
    return json.dumps(value, indent=2).encode()


def sha(raw):
    return sha256(raw).hexdigest()


def turn(reply, tag):
    response = json.dumps(reply)
    usage = dict(prompt_tokens=20, completion_tokens=2, total_tokens=22)
    return dict(response=response, prompt_sha256="a" * 64,
                metrics=dict(provider_ms=10, usage=usage, usage_source="ollama", provider_attempts=1,
                             live_attempts=0, local_inference=dict(response_sha256=sha(response.encode()))),
                runtime=dict(session_sha256=tag * 64, requests=1, cleanup_confirmed=True,
                             termination_confirmed=True))


def observation(suite, total):
    item = dict(suite=suite, total=total, matched=total, run_id=str(uuid4()), revision="a" * 64,
                observed_sha256="b" * 64, backend_digest="c" * 64, duration_ms=4)
    if suite == "native":
        item["collection_sha256"] = "d" * 64
    return item


class PortableAuditTests(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.protocol = PLAN
        self.supplement = False
        self.plan = json.loads(PLAN)
        self.slots = self.plan["schedule"]
        self.logs = [dict(slot=slot, status="missing") for slot in self.slots]
        self.logs[0].update(status="unknown", partial={"fixed.started": "3" * 64})
        self.grades = [None] * 10
        self.task = self.plan["tasks"][0]
        self.frozen = dict(policy=self.plan, results=self.logs)

    def report(self):
        batch = sha(encode(self.frozen))
        rows = audit.derive(self.plan, self.frozen, batch, self.grades, supplement=self.supplement)
        repositories = [t["repo"] for t in self.plan["tasks"]]
        groups = {repositories[0]: rows[:4], repositories[2]: rows[4:8], repositories[4]: rows[8:]}
        stats = dict(audit.summary(rows), pilot=False,
                     by_repo={name: audit.summary(group) for name, group in groups.items()})
        return dict(batch_sha256=batch, grades=self.grades, rows=rows, summary=stats)

    def write(self, report=None):
        payload = (self.protocol, encode(self.frozen), encode(report or self.report()))
        checksums = []
        for name, data in zip(audit.FILES, payload, strict=True):
            (self.root / name).write_bytes(data)
            checksums.append(f"{sha(data)}  {name}\n")
        index = "".join(checksums).encode()
        (self.root / "SHA256SUMS").write_bytes(index)
        return sha(index)

    def test_interruption_keeps_five_pairs_and_no_fabricated_usage(self):
        pin = self.write()
        result = audit.check(self.root, index_sha256=pin)
        self.assertEqual(result["fixed_grid"], dict(both=0, only_A=0, only_B=0, neither=5))
        self.assertEqual(result["valid_pairs"], 0)
        self.assertEqual(result["arms"]["A"]["statuses"], dict(unknown=1, missing=4))
        self.assertEqual(result["arms"]["B"]["statuses"], dict(missing=5))
        for stats in result["arms"].values():
            for field in ("calls", "tokens", "elapsed_ms"):
                self.assertIsNone(stats[field])
                self.assertIsNone(stats["observed"][field])
                self.assertEqual(len(stats["missing"][field]), 5)
        shutil.copyfile(SCRIPT, self.root / "replay.py")
        cli = subprocess.check_output([sys.executable, "-IB", "replay.py", "--index-sha256", pin],
                                      cwd=self.root, env={})
        self.assertEqual(json.loads(cli), result)

    def test_rejects_wrong_pin_duplicate_entry_or_edited_protocol(self):
        self.write()
        with self.assertRaises(ValueError):
            audit.check(self.root, "f" * 64)
        index = self.root / "SHA256SUMS"
        original = index.read_text()
        index.write_text(original + original.splitlines()[0] + "\n")
        with self.assertRaises(ValueError):
            audit.check(self.root)
        (self.root / "protocol.json").write_bytes(PLAN + b" ")
        index.write_text(original.replace(sha(PLAN), sha(PLAN + b" ")))
        with self.assertRaises(ValueError):
            audit.check(self.root)

    def test_rejects_rewritten_metrics_order_or_continuation(self):
        for change in (lambda r: r["summary"]["fixed_grid"].update(neither=0),
                       lambda r: r["summary"]["arms"]["A"].update(tokens=0),
                       lambda r: r["rows"][0].update(applied=0),
                       lambda r: r["rows"].reverse()):
            report = self.report()
            change(report)
            self.write(report)
            with self.assertRaises(ValueError):
                audit.check(self.root)
        self.logs[2].update(status="unknown", partial={})
        with self.assertRaises(ValueError):
            self.report()

    def setup_graded(self):
        task = self.task
        citation = dict(path="src/humanize/lists.py", revision=task["parent"]["commit"], sha256="d"*64)
        decision = dict(status="selected", citation=citation, matches=[citation])
        fixed = turn(dict(action="select", rank="1", reason="direct match"), "a")
        editor = turn(dict(action="edit", before="return 1", replacement="return 2"), "b")
        trace = dict(location=fixed, editor=editor, elapsed_ms=55)
        prop = dict(arm="A", location=decision, revision=task["parent"]["commit"],
                    issue_sha256=task["issue_sha256"], trace_sha256=audit.fingerprint(trace),
                    index_revision="e"*64, located=True, status="proposed", evidence_bytes=42,
                    candidate_sha256="c"*64, patch_sha256="d"*64, elapsed_ms=55,
                    calls=2, provider_ms=20, sessions=["a"*64, "b"*64],
                    usage=dict(prompt_tokens=40, completion_tokens=4, total_tokens=44))
        self.logs[0] = dict(slot=self.slots[0], trace=trace, proposal=prop)
        invalid = turn({"action": "not-a-search"}, "c")
        rejected = dict(turns=[invalid], elapsed_ms=31, ledger_sha256=None)
        bad = dict(prop, arm="B", trace_sha256=audit.fingerprint(rejected), status="invalid",
                   location=dict(status="invalid", citation=None, reason="invalid locator output"),
                   patch_sha256=None, candidate_sha256=None, sessions=["c"*64], located=False,
                   calls=1, provider_ms=10, elapsed_ms=31, usage=dict(invalid["metrics"]["usage"]))
        self.logs[1] = dict(slot=self.slots[1], proposal=bad, trace=rejected)
        action = audit.fingerprint(dict(batch=sha(encode(self.frozen)), slot=self.slots[0],
                                        proposal=prop, scope="temporary_git_index_and_isolated_tests"))
        approval = dict(action_sha256=action, by="scripted-evaluation", status="approved")
        receipt = dict(key="H1", parent=task["parent"]["commit"], parent_tree=task["parent"]["tree"],
                       patch_sha256="d"*64, candidate_sha256="c"*64, candidate_tree="e"*40,
                       applied=True, status="passed")
        for phase in ("after", "clean"):
            receipt[phase] = [observation("native", 8), observation("independent", 6)]
        self.grades[0] = dict(approval=approval, receipt=receipt)
        return receipt

    def test_invalid_last_turn_included_and_failed_checks_are_valid_observations(self):
        receipt = self.setup_graded()
        self.write()
        result = audit.check(self.root)
        self.assertEqual(result["arms"]["B"]["observed"], dict(calls=1, tokens=22, elapsed_ms=31))
        self.assertEqual(result["percentage_points"], -20)
        receipt["clean"][0].update(matched=7)
        receipt.update(status="recheck_failed")
        self.write()
        self.assertEqual(audit.check(self.root)["gain"], 0)
        receipt["after"][1].update(matched=5)
        receipt.update(status="independent_failed", clean=[])
        self.write()
        self.assertEqual(audit.check(self.root)["arms"]["A"]["statuses"]["independent_failed"], 1)
        self.grades[0]["receipt"] = None
        self.write()
        a = audit.check(self.root)["arms"]["A"]
        self.assertEqual(a["statuses"]["unknown"], 1)
        self.assertEqual(a["observed"]["tokens"], 44)

    def supplement_fixture(self):
        self.supplement = True
        self.plan.update(version="R4-06.1", supplement={"purpose": "synthetic test"})
        self.plan["metrics"]["interruption"] = "seal_failed_slot_continue_without_retry"
        self.protocol = encode(self.plan)
        for record in self.logs:
            record.update(status="unknown", partial={"failure.json": "e"*64})
        self.setup_graded()
        self.grades[0].update(receipt=None, error="execution_error")

    def test_supplement_requires_both_new_protocol_and_explicit_mode(self):
        self.write()
        with self.assertRaises(ValueError):
            audit.check(self.root, supplement=True)
        self.supplement_fixture()
        index = self.write()
        with self.assertRaises(ValueError):
            audit.check(self.root, index)
        with self.assertRaises(ValueError):
            audit.check(self.root, index, supplement=True)
        with patch.object(audit, "SUPPLEMENT", sha(self.protocol)):
            result = audit.check(self.root, index, supplement=True)
            self.assertEqual(result["arms"]["A"]["statuses"], {"unknown": 5})
            self.assertEqual(result["arms"]["B"]["statuses"], {"invalid": 1, "unknown": 4})
            self.assertEqual(result["arms"]["A"]["observed"]["tokens"], 44)
            self.assertIsNone(result["arms"]["A"]["tokens"])

    def test_supplement_cannot_skip_or_silently_fail(self):
        self.supplement_fixture()
        self.grades[0]["error"] = ""
        with self.assertRaises(ValueError):
            self.report()
        self.grades[0]["error"] = "unrecognized"
        with self.assertRaises(ValueError):
            self.report()
        self.logs[0] = dict(slot=self.slots[0], status="unknown", partial={})
        self.grades[0] = None
        with self.assertRaises(ValueError):
            self.report()
        self.logs[0]["partial"] = {"failure.json": "a"*64}
        self.assertEqual(self.report()["rows"][1]["status"], "invalid")
        self.logs[-1] = dict(slot=self.slots[-1], status="missing")
        with self.assertRaises(ValueError):
            self.report()

    def test_search_read_select_and_edit_abstention_are_separate(self):
        task = dict(self.task, issue_sha256=sha(b"synthetic"))
        cite = dict(path="src/humanize/lists.py", revision=task["parent"]["commit"], sha256="1"*64)
        hits = [dict(cite, rank=1)]
        turns = [turn(dict(action="search", query="synthetic"), "a"),
                 turn(dict(action="read", rank="1.0"), "b"),
                 turn(dict(action="select", reason="synthetic"), "c")]
        steps = [dict(action=action, turn=t, system_sha256=sha(self.plan["prompts"][key].encode()))
                 for action, t, key in zip(("search", "read", "select"), turns,
                                           ("query", "rank", "select"), strict=True)]
        steps[0].update(mcp={}, matches=hits)
        steps[1].update(mcp={}, citation=cite, rank=1)
        loc = dict(mode="local_read_only", paid_calls=0, index_revision="f"*64, issue="synthetic",
                   model=self.plan["model"], mcp_image=self.plan["mcp_image"], steps=steps,
                   usage=audit.totals(turns), citation=cite, status="selected")
        stop = turn(dict(action="stop", before="", replacement=""), "d")
        trace = dict(location=loc, editor=stop, elapsed_ms=75)
        prop = dict(arm="B", revision=cite["revision"], index_revision=loc["index_revision"],
                    issue_sha256=task["issue_sha256"], trace_sha256=audit.fingerprint(trace),
                    location=dict(status="selected", citation=cite, matches=hits),
                    status="stopped", located=True, patch_sha256=None, candidate_sha256=None,
                    elapsed_ms=75, usage=audit.totals(turns + [stop]), evidence_bytes=40,
                    provider_ms=40, calls=4, sessions=[tag*64 for tag in "abcd"])
        record = dict(slot=self.slots[1], trace=trace, proposal=prop)
        usage = audit.proposal(record, task, self.plan, set(), {})
        self.assertEqual(usage, dict(calls=4, tokens=88, elapsed_ms=75))
        steps[1]["rank"] = 2
        prop["trace_sha256"] = audit.fingerprint(trace)
        with self.assertRaises(ValueError):
            audit.proposal(record, task, self.plan, set(), {})

    def test_altered_turn_receipt_or_reused_test_cannot_pass(self):
        receipt = self.setup_graded()
        report = self.report()
        pristine = receipt["clean"][1].copy()
        for changes in (dict(observed_sha256="a"*64), dict(matched=5),
                      dict(run_id=receipt["after"][1]["run_id"]), dict(total=6.0)):
            receipt["clean"][1] = dict(pristine, **changes)
            self.write(report)
            with self.assertRaises(ValueError):
                audit.check(self.root)
        receipt["clean"][1] = pristine
        self.logs[1]["proposal"]["calls"] = 0
        with self.assertRaises(ValueError):
            self.report()


if __name__ == "__main__":
    unittest.main()
