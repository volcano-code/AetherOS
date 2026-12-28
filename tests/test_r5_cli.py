"""A pinned operator preview neither executes code nor changes a checkout."""

import io
import json
import unittest
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path
from tempfile import TemporaryDirectory

from scripts import aetheros_atomic_smoke as demo, aetheros_edit as cli


class Preview(unittest.TestCase):
    def setUp(self):
        root = Path(self.enterContext(TemporaryDirectory()))
        self.spec = demo.create(root / "fixture")
        self.edits = root / "edits.json"
        self.edits.write_text(json.dumps(demo.EDITS))
        self.args = [self.spec, "--site", "A=stock.py:3", "--site", "B=helper.py:1"]

    def invoke(self, args, code=0):
        output = io.StringIO()
        with redirect_stdout(output), redirect_stderr(output):
            self.assertEqual(cli.main(args), code)
        return output.getvalue()

    def test_deterministic_parent_and_real_two_file_receipt(self):
        from aetheros.workbench import delivery_bundle, delivery_receipts

        root = demo.EVIDENCE
        doc = delivery_bundle.load(root / "bundle.json")
        replay = delivery_bundle.load(root / "replay.json")
        audit = delivery_receipts.audit(doc, replay, demo.EXPECTED)
        self.assertEqual(self.spec.rpartition("::")[2], audit["revision"])
        self.assertEqual(audit["origin"], "model")
        self.assertEqual(audit["changed"], ["helper.py", "stock.py"])
        self.assertEqual((audit["public"], audit["independent"]), (1, 2))
        patch = self.edits.parent / "model.diff"
        patch.write_text(doc["package"]["patch"])
        self.assertEqual(self.invoke(self.args + ["--patch", str(patch)]), patch.read_text())

    def test_diff_preview_roundtrip_and_anchor_listing(self):
        sites = json.loads(self.invoke(self.args + ["--list"]))
        self.assertEqual(sites["A"]["symbol"], "add_units")
        self.assertIn("2", sites["A"]["anchors"])
        change = self.invoke(self.args + ["--edits", str(self.edits)])
        self.assertEqual(change.count("--- a/"), 2)
        self.edits.write_text(change)
        self.assertEqual(self.invoke(self.args + ["--patch", str(self.edits)]), change)
        self.assertIn("Uncommitted", (self.edits.parent / "fixture/stock.py").read_text())

    def test_invalid_inputs_never_emit_a_partial_result(self):
        for args in (
            self.args[:3],
            [self.spec.split("::")[0], *self.args[1:]],
            self.args + ["--site", "A=helper.py:1"],
        ):
            self.assertNotIn("--- a/", self.invoke(args + ["--edits", str(self.edits)], 2))
        self.edits.write_text('[{"op":"before","op":"after"}]')
        self.assertIn("invalid_input", self.invoke(self.args + ["--edits", str(self.edits)], 2))
        self.edits.write_text(json.dumps([dict(at="B:2", op="replace", new="return (")]))
        self.assertIn("compile_error", self.invoke(self.args + ["--edits", str(self.edits)], 2))
