"""The local preview never applies a patch. Replay requires a separate commitment."""

from contextlib import asynccontextmanager
from copy import deepcopy
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch

from scripts import aetheros_causal_propose as app
from test_21_vectors import Encoder, snapshot
from test_r53_agent import out

CASE = {
    "issue": "add the order quantities, including returns",
    "examples": [
        {"args": [1, 0], "actual": 1, "expected": 1},
        {"args": [3, 1], "actual": 2, "expected": 4},
    ],
}


class Preview(TestCase):
    def setUp(self):
        folder = TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name)
        self.project = self.root / "source"
        self.project.mkdir()
        self.output = self.root / "preview"
        self.ticket = self.root / "case.json"
        self.ticket.write_text(json.dumps(CASE))
        self.repo = snapshot({"orders.py": "def add(x, y):\n    return x - y\n"})
        self.args = [
            "--source",
            f"{self.project}::{self.repo.revision}",
            "--ticket",
            str(self.ticket),
        ]
        self.enterContext(patch.object(app.Repository, "open", return_value=self.repo))
        vectors = app.prior.vector_index.VectorIndex(encode=Encoder())
        self.vector = self.enterContext(
            patch.object(app.prior.vector_index, "VectorIndex", return_value=vectors)
        )
        self.new_client = app.prior.long_agent.transport
        self.model = self.enterContext(
            patch.object(app.prior.long_agent, "transport", side_effect=AssertionError)
        )

        def observe(program, driver, inputs):
            self.assertEqual(inputs, [[1, 0], [3, 1]])
            return out(1, 4) if "x + y" in program else out(1, 2)

        self.trace = self.enterContext(
            patch.object(app.execution_context, "spectrum", side_effect=observe)
        )

    def create(self):
        return app.run(["propose", *self.args, "--output", str(self.output), "--rules-only"])

    def replay(self, key, execute=False):
        return app.run(
            [
                "verify",
                *self.args,
                "--output",
                str(self.output),
                "--digest",
                key,
                *(["--execute"] if execute else []),
            ]
        )

    def test_semantic_review_is_optional_and_never_overwrites_a_pass(self):
        result = app.run(
            [
                "propose",
                *self.args,
                "--output",
                str(self.output),
                "--rules-only",
                "--refine",
                "--explain",
            ]
        )
        evidence = json.loads((self.output / "evidence.json").read_bytes())
        self.assertEqual(evidence["binding"]["refinement"], app.causal_refine.VERSION)
        self.assertEqual(evidence["binding"]["investigation"], app.causal_investigate.VERSION)
        self.assertEqual(result["status"], "review")
        self.assertIsNone(result["refinement"])
        self.assertEqual(self.replay(result["digest"])["digest"], result["digest"])
        self.assertFalse(self.model.called)

    def test_public_slice_problem_is_repaired_once_and_reverified(self):
        from test_r53_refine import slicing

        repo, case, hit = slicing()
        self.args[1] = f"{self.project}::{repo.revision}"
        self.ticket.write_text(
            json.dumps(
                dict(
                    issue="Return a slice with integral length.",
                    examples=[
                        dict(args=x, actual_error="TypeError", expected=y[1])
                        for x, y in zip(case.inputs, case.expected)
                    ],
                )
            )
        )

        def observe(program, driver, inputs):
            if "total // 3" in program:
                return out([4], [6])
            return hit["observations"]

        self.trace.side_effect = observe
        with patch.object(app.Repository, "open", return_value=repo):
            result = app.run(
                [
                    "propose",
                    *self.args,
                    "--output",
                    str(self.output),
                    "--rules-only",
                    "--refine",
                    "--explain",
                ]
            )
            self.assertEqual(result["refinement"], "index_type")
            self.assertEqual(result["requests"], 0)
            self.assertEqual(result["status"], "review")
            self.assertIn("A:2", str(result["explanation"]))
            self.assertIn("A:3", str(result["explanation"]))
            self.assertIn("total // 3", (self.output / "proposal.patch").read_text())
            n = self.trace.call_count
            self.assertEqual(self.replay(result["digest"])["digest"], result["digest"])
            self.assertEqual(self.trace.call_count, n)
            self.assertEqual(self.replay(result["digest"], True)["digest"], result["digest"])
            again = app.run(
                [
                    "verify",
                    *self.args,
                    "--output",
                    str(self.output),
                    "--digest",
                    result["digest"],
                    "--path-report",
                ]
            )
            self.assertEqual(again["path_report"]["filename"], "paths.html")
            self.assertFalse(self.model.called)

    def test_branch_mode_is_opt_in_replayed_and_does_not_retry_a_public_pass(self):
        result = app.run(
            [
                "propose",
                *self.args,
                "--output",
                str(self.output),
                "--rules-only",
                "--investigate",
                "--explain",
            ]
        )
        self.assertEqual(result["interventions"], 0)
        self.assertFalse(result["recovery_attempted"])
        self.assertEqual(result["candidate_executions"], 1)
        self.assertNotIn(CASE["issue"], " ".join(result["explanation"]))
        self.assertEqual(self.replay(result["digest"])["status"], "review")
        path = self.output / "evidence.json"
        record = json.loads(path.read_text())
        record["binding"]["investigation"] = "changed"
        path.write_text(json.dumps(record))
        with self.assertRaises(ValueError):
            self.replay(app.fingerprint(record))

    def test_domain_exception_contract_distinct_from_return_values(self):
        newrow = dict(args=["?"], actual_error="LookupError", expected_error="MissingKeyError")
        sample = dict(CASE, examples=[newrow, CASE["examples"][0]])
        t = app.parse(sample)
        self.assertEqual(t.expected[0], ["error", "MissingKeyError"])
        self.assertEqual(t.actual[0], ["error", "LookupError"])
        for row in (
            dict(newrow, expected=None),
            dict(newrow, expected_error="TypeError()"),
            dict(newrow, expected_error=4),
        ):
            with self.assertRaises(ValueError):
                app.parse(dict(CASE, examples=[row]))
        trace = app.explain(dict(location=dict(choice=None, ambiguous=True, unseen_peers=3)))
        self.assertIn("3 个同名", " ".join(trace))

    def test_single_model_draft_is_redecoded_without_reopening_a_session(self):
        client = self.new_client(app.MODEL)
        self.model.side_effect = None
        self.model.return_value = client
        launches = []

        @asynccontextmanager
        async def session(arm):
            launches.append(arm)
            self.assertEqual(arm, app.MODEL.arm)

            async def complete(prompt):
                expr = dict(at="A:2", expr="x + y")
                t = dict(
                    request_sha256=app.fingerprint(client.payload(prompt, arm)),
                    version=app.prior.VERSION,
                    model=app.MODEL.pin,
                    response=json.dumps(dict(fix=expr, other=expr)),
                    finish="stop",
                    elapsed_ms=7,
                    elapsed_ns=7000000,
                    usage=dict(prompt_tokens=12, completion_tokens=7, total_tokens=19),
                )
                t["sha256"] = app.fingerprint(t)
                return t

            cleanup = dict(
                arm=arm,
                session_sha256="2" * 64,
                version=app.prior.VERSION,
                removed=False,
                exited=False,
            )
            yield complete, cleanup
            cleanup.update(removed=True, exited=True)

        with (
            patch.object(client, "session", session),
            patch.object(client, "_mounts", return_value=[]) as mount,
        ):
            record = app.run(["propose", *self.args, "--output", str(self.output)])
            self.assertEqual(
                (record["origin"], record["requests"], record["tokens"]), ("written", 1, 19)
            )
            self.replay(record["digest"])
            p = self.output / "evidence.json"
            evidence = json.loads(p.read_bytes())
            turn = evidence["attempts"][0]["turn"]
            turn.pop("sha256")
            turn["request_sha256"] = "6" * 64
            turn["sha256"] = app.fingerprint(turn)
            p.write_text(json.dumps(evidence))
            with self.assertRaises(ValueError):
                self.replay(app.fingerprint(evidence))
            mount.assert_called_once_with(app.MODEL.arm)
        self.assertEqual(launches, [app.MODEL.arm])

    def test_profile_supports_the_actual_parent_functions(self):
        self.create()
        p = self.output / "evidence.json"
        evidence = json.loads(p.read_bytes())
        evidence["encoder"]["documents"] = "4" * 64
        p.write_text(json.dumps(evidence))
        with self.assertRaises(ValueError):
            self.replay(app.fingerprint(evidence))

    def test_review_only_and_weight_free_replay(self):
        report = self.create()
        self.assertEqual(report["status"], "review")
        self.assertEqual(report["requests"], 0)
        self.assertEqual(report["origin"], "rule")
        self.assertIn("x + y", (self.output / "proposal.patch").read_text())
        self.assertEqual(self.output.stat().st_mode & 0o077, 0)
        self.assertFalse(list(self.project.iterdir()))
        n = self.trace.call_count
        self.assertGreaterEqual(n, 2)
        self.assertEqual(self.replay(report["digest"])["digest"], report["digest"])
        self.assertEqual(self.trace.call_count, n)
        self.replay(report["digest"], True)
        self.assertEqual(self.trace.call_count, 2 * n)
        self.vector.assert_called_once()
        self.model.assert_not_called()

    def test_changed_receipt_target_examples_driver_and_patch_rejected(self):
        key = self.create()["digest"]
        with self.assertRaises(ValueError):
            self.replay("0" * 64)
        self.ticket.write_text(json.dumps(dict(CASE, issue="another issue")))
        with self.assertRaises(ValueError):
            self.replay(key)
        self.ticket.write_text(json.dumps(CASE))
        p = self.output / "evidence.json"
        ev = json.loads(p.read_bytes())
        other = dict(ev, attempts=[])
        p.write_text(json.dumps(other))
        for digest in [key, app.fingerprint(other)]:
            with self.assertRaises(ValueError):
                self.replay(digest)
        p.write_text(json.dumps(ev))
        delta = self.output / "proposal.patch"
        original = delta.read_bytes()
        delta.write_bytes(original + b"\n")
        with self.assertRaises(ValueError):
            self.replay(key)
        delta.unlink()
        copy = self.root / "copy"
        copy.write_bytes(original)
        delta.symlink_to(copy)
        with self.assertRaises(ValueError):
            self.replay(key)

    def test_no_parent_match_means_no_patch_and_no_model(self):
        self.trace.side_effect = lambda *args: out(1, 4)
        report = app.run(["propose", *self.args, "--output", str(self.output)])
        self.assertEqual(report["status"], "not_reproduced")
        self.assertEqual(report["requests"], 0)
        self.replay(report["digest"])
        stray = self.output / "proposal.patch"
        self.assertFalse(stray.exists())
        stray.write_text("unrelated")
        with self.assertRaises(ValueError):
            self.replay(report["digest"])
        self.model.assert_not_called()

    def test_missing_or_unnecessary_witnesses_and_driver_injection(self):
        row = CASE["examples"][1]
        for invalid in [
            dict(CASE, driver="return 0"),
            dict(CASE, examples=[]),
            dict(CASE, examples=[dict(row, expected=2)]),
            dict(CASE, examples=[row, row]),
            dict(CASE, examples=[dict(args=[], expected=0)]),
            dict(CASE, examples=[dict(row, actual_error="ValueError")]),
        ]:
            self.ticket.write_text(json.dumps(invalid))
            with self.assertRaises((ValueError, RuntimeError)):
                self.create()
            self.assertFalse(self.output.exists())
        self.ticket.write_text('{"issue":"a","issue":"b","examples":[]}')
        with self.assertRaises(ValueError):
            self.create()
        valid = deepcopy(CASE)
        del valid["examples"][0]["actual"]
        valid["examples"][0]["actual_error"] = "IndexError"
        self.assertEqual(app.parse(valid).actual[0], ["error", "IndexError"])
        self.vector.assert_not_called()

    def test_no_output_in_repo_and_no_overwrite(self):
        self.output.mkdir()
        with self.assertRaises((ValueError, FileExistsError)):
            self.create()
        for dest in [self.project / "patch", self.project]:
            self.output = dest
            with self.assertRaises(ValueError):
                self.create()
        self.args[1] = str(self.project)
        with self.assertRaises(ValueError):
            self.create()
        self.vector.assert_not_called()

    def test_no_inconclusive_or_forged_trace_as_evidence(self):
        key = self.create()["digest"]
        self.trace.side_effect = lambda *args: None
        with self.assertRaises(ValueError):
            self.replay(key, True)
        p = self.output / "evidence.json"
        ev = json.loads(p.read_bytes())
        ev["calls"][0]["request"] = "0" * 64
        p.write_text(json.dumps(ev))
        with self.assertRaises(ValueError):
            self.replay(app.fingerprint(ev))
