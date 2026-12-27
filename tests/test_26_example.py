"""A new operator can try a controlled, disposable example without generator weights."""

from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase

from aetheros.workbench.local_repository import Repository


class SyntheticExample(TestCase):
    def test_fixture_is_content_pinned_and_uncommitted_note_survives_repository_reads(self):
        from scripts.aetheros_rule_example import create

        with TemporaryDirectory() as tmp:
            for name in ("first", "run 2"):
                root = Path(tmp) / name
                spec = create(root)
                snapshot = Repository.open(spec)
                self.assertEqual(
                    snapshot.files["stock.py"],
                    b"def add_units(current, extra):\n    return current - extra\n",
                )
                self.assertIn("tests/test_stock.py", snapshot.files)
                self.assertNotEqual(snapshot.files["stock.py"], (root / "stock.py").read_bytes())
                self.assertEqual(snapshot.revision, spec.split("::")[-1])
                if name == "first":
                    previous = snapshot.revision
                else:
                    self.assertEqual(snapshot.revision, previous)
                with self.assertRaises(FileExistsError):
                    create(root)

    def test_existing_checkout_is_not_touched(self):
        from scripts.aetheros_rule_example import create

        with TemporaryDirectory() as tmp:
            file = Path(tmp) / "stock.py"
            file.write_text("original")
            with self.assertRaises(FileExistsError):
                create(Path(tmp))
            self.assertEqual(file.read_text(), "original")
            self.assertEqual(list(Path(tmp).iterdir()), [file])
