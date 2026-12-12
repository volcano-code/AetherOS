"""Exercise the regression runner with local test outcomes and the real public evidence."""

from contextlib import redirect_stderr, redirect_stdout
from hashlib import sha256
from io import StringIO
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

from scripts import aetheros_release_checks as cli
from scripts import verify_retrieval_evidence as evidence

EXTENDED = ("--include-retrieval",)


class _Example(unittest.TestCase):
    # Explicit runner inputs. Discovery only picks up methods prefixed with test_.
    def ok(self):
        print("PRIVATE_OUTPUT")
        print("PRIVATE_WARNING", file=sys.stderr)

    def noisy_child(self):
        subprocess.run([sys.executable, "-I", "-c",
                        "import os; os.write(1,b'PRIVATE_OUT'); os.write(2,b'PRIVATE_ERR')"],
                       check=True)

    def skip(self):
        self.skipTest("PRIVATE_SKIP")

    def fail_check(self):
        self.fail("PRIVATE_DETAILS")

    @unittest.expectedFailure
    def known_issue(self):
        self.fail("PRIVATE_FAILURE")


class ReleaseChecks(unittest.TestCase):
    def setUp(self):
        self.source = {"commit": "a" * 40, "dirty": False, "hermes_gitlink": cli.EXPECTED_HERMES_SHA}
        self.identify = self.enterContext(patch.object(cli, "source", return_value=self.source))

    def invoke(self, *names, expected=1, argv=()):
        ids = tuple(f"{__name__}._Example.{name}" for name in names)
        stream = StringIO()
        with patch.object(cli, "CASES", ids), redirect_stdout(stream), redirect_stderr(stream):
            self.assertEqual(cli.main(argv), expected)
        self.assertNotIn("PRIVATE", stream.getvalue())
        self.assertNotIn(str(cli.ROOT), stream.getvalue())
        result = json.loads(stream.getvalue())
        self.assertEqual(result["status"], "failed" if expected else "passed")
        self.assertEqual([c["id"] for c in result["checks"]], list(ids))
        return result

    def test_only_allowlisted_metadata_and_recomputed_evidence_are_published(self):
        result = self.invoke("ok", expected=0)
        self.assertEqual(result["source"], self.source)
        self.assertEqual(result["batch"]["sha256"], sha256(cli.PUBLIC.read_bytes()).hexdigest())
        self.assertEqual(result["batch"]["started"], 10)
        self.assertEqual(result["batch"]["final_passed"], 8)
        self.assertEqual(result["batch"]["development_misses"], 1)

    def test_skip_expected_failure_missing_or_failed_case_cannot_pass_alone(self):
        for name in ("skip", "known_issue", "missing", "fail_check"):
            with self.subTest(name=name):
                result = self.invoke(name, "ok")
                self.assertNotEqual(result["checks"][0]["status"], "passed")
                self.assertEqual(result["checks"][1]["status"], "passed")

    def test_child_output_cannot_contaminate_the_report_or_stderr(self):
        code = """
import sys
sys.path[:0] = [".", "tests"]
from test_release_checks import cli
cli.CASES = ("test_release_checks._Example.noisy_child",)
cli.source = lambda: None
raise SystemExit(cli.main([]))
"""
        child = subprocess.run([sys.executable, "-I", "-c", code], cwd=cli.ROOT,
                               capture_output=True, timeout=15)
        self.assertEqual(child.returncode, 1)  # missing provenance
        self.assertEqual(child.stderr, b"")
        self.assertEqual(json.loads(child.stdout)["checks"][0]["status"], "passed")

    def test_empty_and_duplicate_selection_cannot_inflate_success(self):
        self.invoke()
        self.invoke("ok", "ok")

    def test_dirty_tree_wrong_pin_commit_change_or_unknown_source_blocks_release(self):
        for key, value in (("dirty", True), ("hermes_gitlink", "b" * 40)):
            with self.subTest(key=key):
                self.identify.return_value = {**self.source, key: value}
                self.invoke("ok")
        self.identify.side_effect = [self.source, dict(self.source, commit="d" * 40)]
        self.invoke("ok")
        self.identify.side_effect = OSError("PRIVATE_GIT_ERROR")
        self.invoke("ok")

    def test_inconsistent_public_summary_cannot_pass_or_escape_to_stdout(self):
        record = json.loads(cli.PUBLIC.read_bytes())
        record["summary"]["final_passed"] = "PRIVATE_INVALID_RESULT"
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "report.json"
            path.write_text(json.dumps(record))
            with patch.object(cli, "PUBLIC", path):
                self.assertEqual(self.invoke("ok")["batch"], {"status": "failed"})

    def test_v1_does_not_open_retrieval(self):
        with patch.object(evidence, "verify_retrieval", side_effect=RuntimeError) as verify:
            result = self.invoke("ok", expected=0)
        verify.assert_not_called()
        self.assertEqual(result["version"], 1)
        self.assertEqual(result["scope"], "offline_release_checks")
        self.assertEqual(set(result), {"version", "scope", "python", "source", "source_stable",
                                      "checks", "batch", "status"})

    def test_extended_report(self):
        old = self.invoke("ok", expected=0)
        result = self.invoke("ok", expected=0, argv=EXTENDED)
        retrieval = result.pop("retrieval")
        self.assertEqual(result, dict(old, version=2))
        self.assertEqual(retrieval["matched"], 106)
        self.assertEqual(retrieval["status"], "passed")
        self.assertEqual(retrieval["commit"], "ca91164e61106fdb2b3991e6a3146d23bba6c24d")
        self.assertNotEqual(retrieval["commit"], result["source"]["commit"])

    def test_extended_failure_is_closed(self):
        with tempfile.TemporaryDirectory() as empty, patch.object(evidence, "EVIDENCE", Path(empty)):
            result = self.invoke("ok", argv=EXTENDED)
            self.assertEqual(result["retrieval"], {"status": "failed"})
            self.assertEqual(result["batch"]["status"], "passed")
        for error in (RuntimeError, SystemExit):
            with self.subTest(error=error), patch.object(
                evidence, "verify_retrieval", side_effect=error("PRIVATE_CHECK")
            ):
                result = self.invoke("ok", argv=EXTENDED)
                self.assertEqual(result["retrieval"], {"status": "failed"})

        with patch.object(cli, "PUBLIC", cli.ROOT / "PRIVATE_MISSING"):
            result = self.invoke("ok", argv=EXTENDED)
            self.assertEqual(result["retrieval"]["status"], "passed")
            self.assertEqual(result["batch"]["status"], "failed")
        self.invoke("skip", argv=EXTENDED)
        self.identify.return_value = dict(self.source, dirty=True)
        self.invoke("ok", argv=EXTENDED)
        self.identify.side_effect = [self.source, dict(self.source, commit="d" * 40)]
        self.assertFalse(self.invoke("ok", argv=EXTENDED)["source_stable"])

    def test_extended_verification_is_inside_output_and_source_fences(self):
        def change_after_read(folder):
            print("PRIVATE_UNTRUSTED_DATA")
            self.identify.return_value = dict(self.source, dirty=True)
            return {"status": "failed"}

        with patch.object(evidence, "verify_retrieval", side_effect=change_after_read):
            self.assertFalse(self.invoke("ok", argv=EXTENDED)["source_stable"])
