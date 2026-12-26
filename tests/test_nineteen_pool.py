"""Candidate preflight uses local committed objects, never imports or runs their contents."""

import json
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase, mock

from aetheros.history import nineteen_pool as pool
from aetheros.history.admit_runner import fingerprint
from aetheros.workbench.local_repository import git


class BlindPool(TestCase):
    def setUp(self):
        self.temp = self.enterContext(TemporaryDirectory())
        self.base = Path(self.temp)
        self.path = self.base / "fixture"
        self.path.mkdir()
        self.slug = "example/fixture"
        git(self.path, "init", "--template=", "-q")
        git(self.path, "remote", "add", "origin", "https://github.com/example/fixture.git")
        (self.path / "tests").mkdir()
        (self.path / "tests/test_calc.py").write_text("def test_original():\n    assert True\n")
        self.old = self.commit("sample", "-", "baseline")
        self.fixed = self.commit("sample", "+", "fix invoice value when item counts differ (#981)")
        self.roots = {self.slug: self.path}
        self.tips = {self.slug: self.fixed}

    def commit(self, name, op, title, extra=""):
        (self.path / "calc.py").write_text(
            f'raise RuntimeError("must not import")\ndef {name}(a, b):\n    return a {op} b\n'
            + extra
        )
        git(self.path, "add", ".")
        git(
            self.path,
            "-c",
            "user.name=fixture",
            "-c",
            "user.email=fixture@example.invalid",
            "commit",
            "-qm",
            title,
        )
        sha = git(self.path, "rev-parse", "HEAD").decode().strip()
        git(self.path, "update-ref", "refs/remotes/origin/main", sha)
        git(self.path, "symbolic-ref", "refs/remotes/origin/HEAD", "refs/remotes/origin/main")
        return sha

    def scan(self, prior=None):
        return pool.select(self.roots, self.tips, prior or pool.Exclusions())

    def test_no_checkout_or_execution_and_only_distinct_changed_stable_symbols(self):
        (self.path / "calc.py").write_text("malformed working file\n")
        with mock.patch("aetheros.workbench.grounded_revision.decide", side_effect=AssertionError):
            rows = self.scan()
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]["parent"], self.old)
        self.assertEqual(rows[0]["fixed"], self.fixed)
        self.assertEqual(rows[0]["symbol"], "sample")
        self.assertEqual(rows[0]["role"], "native")
        self.assertEqual((self.path / "calc.py").read_text(), "malformed working file\n")
        self.assertEqual(git(self.path, "rev-parse", "HEAD").decode().strip(), self.fixed)

    def test_history_parent_fixed_prefix_symbol_patch_issue_and_title_are_disjoint(self):
        (row,) = self.scan()
        for attr, value in [
            ("commits", self.old[:7]),
            ("commits", self.fixed[:7]),
            ("symbols", "sample"),
            ("patches", row["change_sha256"]),
            ("issues", (self.slug, 981)),
        ]:
            with self.subTest(attr=attr):
                seen = pool.Exclusions()
                getattr(seen, attr).add(value)
                self.assertEqual(self.scan(seen), [])
        prior = pool.Exclusions()
        prior.titles.append(pool.words("Fix: invoice value when item counts differ (#22)"))
        self.assertEqual(self.scan(prior), [])

    def test_copied_change_is_not_a_second_defect_under_new_name(self):
        self.commit("other", "-", "independent baseline")
        self.tips[self.slug] = self.commit("other", "+", "fix cargo pricing after adjustment")
        self.assertEqual(len(self.scan()), 1)

    def test_no_doc_only_or_new_definition_and_limit_to_one_target_per_fix(self):
        self.tips[self.slug] = self.commit(
            "other", "*", "fix unrelated calculations", "def another():\n    return 1\n"
        )
        self.tips[self.slug] = self.commit(
            "other", "*", "fix unrelated documentation", "def another():\n    return 1\n# x\n"
        )
        self.tips[self.slug] = self.commit(
            "other",
            "-",
            "fix inconsistent values in several functions",
            "def another():\n    return 2\n",
        )
        rows = self.scan()
        self.assertEqual({x["fixed"] for x in rows}, {self.fixed, self.tips[self.slug]})
        self.assertEqual(len(rows), 2)
        self.assertTrue(next(x for x in rows if x["fixed"] != self.fixed)["scope_review"])

    def test_multi_file_fix_keeps_a_single_stable_target_matching_title(self):
        pricing = self.path / "pricing.py"
        pricing.write_text("def discount(amount):\n    return amount * 4\n")
        self.commit("change", "-", "new baseline")
        pricing.write_text("def discount(amount):\n    return amount * 3\n")
        self.tips[self.slug] = self.commit("change", "/", "fix discount pricing calculation")
        recent = [x for x in self.scan() if x["fixed"] == self.tips[self.slug]]
        self.assertEqual(len(recent), 1)
        self.assertEqual(recent[0]["symbol"], "discount")
        self.assertTrue(recent[0]["scope_review"])
        prior = pool.Exclusions(symbols={"discount"})
        alternate = [x for x in self.scan(prior) if x["fixed"] == self.tips[self.slug]]
        self.assertEqual([x["symbol"] for x in alternate], ["change"])

    def test_native_lead_distinguishes_test_reference_from_simple_test_presence(self):
        self.assertFalse(self.scan()[0]["test_reference"])
        (self.path / "tests/test_calc.py").write_text("from calc import subtotal\n")
        self.commit("subtotal", "-", "new calculator")
        revision = self.commit("subtotal", "*", "fix incorrect subtotal when units differ")
        self.tips[self.slug] = revision
        candidates = [x for x in self.scan() if x["fixed"] == revision]
        self.assertTrue(candidates[0]["test_reference"])

    def test_nonpublic_root_and_unanchored_tip_cannot_enter_snapshot(self):
        bad = {self.slug: "0" * 40}
        with self.assertRaises(ValueError):
            pool.select(self.roots, bad, pool.Exclusions())
        git(self.path, "remote", "set-url", "origin", "https://github.com/another/fork.git")
        with self.assertRaises(ValueError):
            self.scan()

    def test_partial_clone_is_skipped_before_reading_any_candidate_blob(self):
        git(self.path, "config", "remote.origin.promisor", "true")
        with mock.patch.object(
            pool, "functions_at", side_effect=AssertionError("lazy object read")
        ):
            self.assertEqual(self.scan(), [])

    def test_split_public_commitment_and_private_reverification(self):
        rows = self.scan()
        root = self.base / "private"
        summary = pool.seal(root, self.tips, rows, "b" * 64)
        self.assertEqual(summary["candidates"], 1)
        self.assertEqual(summary["eligible_for_blind_test"], 0)
        self.assertEqual(summary["shortfall"]["registered"], 35)
        self.assertEqual(summary["shortfall"]["native"], 5)
        self.assertEqual(summary["shortfall"]["controlled"], 24)
        for value in (self.fixed, self.old, "sample", "invoice", "calc.py", str(self.path)):
            self.assertNotIn(value, json.dumps(summary))
        roster = (root / "roster.json").read_text()
        for value in (self.fixed, "sample", "invoice", "calc.py"):
            self.assertNotIn(value, roster)
        self.assertEqual((root.stat().st_mode & 0o777), 0o700)
        self.assertEqual((root / "references.json").stat().st_mode & 0o777, 0o600)
        with self.assertRaises(FileExistsError):
            pool.seal(root, self.tips, rows, "b" * 64)
        pool.verify(root, summary, self.roots, pool.Exclusions(), "b" * 64)
        git(self.path, "update-ref", "refs/remotes/origin/main", self.old)
        with self.assertRaises(ValueError):
            pool.verify(root, summary, self.roots, pool.Exclusions(), "b" * 64)
        git(self.path, "update-ref", "refs/remotes/origin/main", self.fixed)
        with self.assertRaises(ValueError):
            pool.verify(root, summary, self.roots, pool.Exclusions(), "c" * 64)
        (root / "references.json").write_text("[]")
        with self.assertRaises(ValueError):
            pool.verify(root, summary, self.roots, pool.Exclusions(), "b" * 64)

    def test_cloned_roles_reused_or_missing_bindings_rejected_before_seal(self):
        (row,) = self.scan()
        with self.assertRaises(ValueError):
            pool.seal(self.base / "new", self.tips, [row, dict(row, role="controlled")], "b" * 64)
        with self.assertRaises(ValueError):
            pool.seal(self.base / "again", {}, [row], "b" * 64)
        self.assertEqual(fingerprint(self.scan()), fingerprint([row]))

    def test_fix_in_commit_description_is_included_and_pure_refactors_remain_excluded(self):
        title = "normalize line counts\n\nCorrect incorrect invoice totals when values include discounts"
        git(
            self.path,
            "-c",
            "user.name=fixture",
            "-c",
            "user.email=fixture@example.invalid",
            "commit",
            "--amend",
            "-qm",
            title,
        )
        revision = git(self.path, "rev-parse", "HEAD").decode().strip()
        git(self.path, "update-ref", "refs/remotes/origin/main", revision)
        self.tips[self.slug] = revision
        self.assertEqual(len(self.scan()), 1)
        self.tips[self.slug] = self.commit(
            "sample", "*", "refactor: fix formatting in numeric helpers"
        )
        self.assertEqual(len(self.scan()), 1)

    def test_allocation_preserves_scarce_repository_and_reports_real_capacity(self):
        options = []
        for slug, n in [("abc", 28), ("def", 10), ("ghi", 6), ("jkl", 1)]:
            for i in range(n):
                options.append(
                    (dict(repo=slug, test_change=i == 0, scope_review=False, case=str(i)), True)
                )
        rows = pool.allocate(options)
        summary = pool.summarize(rows)
        self.assertEqual(sum(summary["by_source"]["native"].values()), 6)
        self.assertGreaterEqual(len(summary["by_source"]["native"]), 3)
        self.assertEqual(summary["by_source"]["controlled"]["jkl"], 1)
        self.assertGreaterEqual(summary["candidates"], 36)
        # Scarce repos must not be disguised by surplus samples from a single project.
        self.assertEqual(
            summary["shortfall"]["controlled"],
            24 - sum(min(v, 8) for v in summary["by_source"]["controlled"].values()),
        )

    def test_reserve_has_no_optimistic_credit_for_unadmitted_or_altered_rows(self):
        rows = self.scan()
        summary = pool.seal(self.base / "local", self.tips, rows, "c" * 64)
        pool.check_public(summary, "c" * 64)
        for bad in (
            dict(summary, eligible_for_blind_test=1),
            dict(summary, candidates=12),
            dict(summary, shortfall={}),
            dict(summary, references_sha256="false"),
            dict(summary, symbol="sample"),
            dict(summary, by_source={"controlled": {}, "native": {"sample": True}}),
        ):
            with self.assertRaises(ValueError):
                pool.check_public(bad, "c" * 64)
