"""Rehearse a delivered patch using a disposable copy. Never invoke an untrusted patch path."""

from copy import deepcopy
import json
from pathlib import Path
from unittest import TestCase
from unittest.mock import patch

from aetheros.history.admit_runner import fingerprint
from aetheros.workbench import native_partition as part
import test_23_agent as agent
from test_23_acceptance import run


class Bundle(TestCase):
    setUp = agent.Agent.setUp
    attach = agent.Agent.attach
    restart = agent.Agent.restart
    body = agent.Agent.body
    send = agent.Agent.send
    wait = agent.Agent.wait
    operate = agent.Agent.operate

    def delivery(self):
        self.attach()
        self.before = {f.name: f.read_bytes() for f in self.path.iterdir() if f.is_file()}
        with agent.prior.offline([agent.DIAG, agent.GOOD]):
            self.send(self.body())
            review = self.wait("review")
        request = dict(review, action="bundle")
        self.send(request, status=409)
        self.operate(review, "test", "passed")
        self.send(request, status=409)
        self.operate(review, "accept", "verified")
        self.restart()
        self.send(dict(request, binding="a" * 64), status=409)
        self.doc = self.send(request)
        self.assertEqual(self.doc, self.send(request))
        self.assertEqual(self.doc["digest"], fingerprint(self.doc["package"]))
        self.assertNotIn("prompt", json.dumps(self.doc))
        self.assertNotIn("uncommitted", json.dumps(self.doc))
        self.assertNotIn("private", json.dumps(self.doc))
        self.spec = str(self.path) + "::" + self.repo.revision

    @staticmethod
    def run_check(p, s, k):
        return run(p, s, k, [0] if s == p.parent else [])

    def test_repeatable_export_and_exact_reverse(self):
        self.delivery()
        from aetheros.workbench import delivery_bundle as bundle

        with patch.object(part, "run", side_effect=self.run_check) as worker:
            record = bundle.rehearse(self.spec, (), self.doc, self.doc["digest"])
            self.assertEqual(record["status"], "verified")
            self.assertEqual(worker.call_count, 4)
            self.assertEqual(record["original"], record["restored"])
            self.assertNotEqual(record["original"], record["applied"])
            self.assertEqual(record["digest"], self.doc["digest"])
            self.assertEqual(record["original"], self.contract.plan.description["original"])
            self.assertEqual(record["changed"], ["stock.py"])
            self.assertNotIn(str(self.path), json.dumps(record))
        self.assertEqual(
            self.before, {f.name: f.read_bytes() for f in self.path.iterdir() if f.is_file()}
        )

    def test_rehearse_same_objects_under_a_different_directory_name(self):
        from shutil import copytree
        from aetheros.workbench import acceptance, delivery_bundle as bundle, delivery_receipts

        self.delivery()
        copy = copytree(self.path, self.path.with_name("different-name"))
        spec = str(copy) + "::" + self.repo.revision
        plan = self.contract.plan
        other = part.plan_for(spec, self.repo.revision, plan.description["suite"], ())
        self.assertNotEqual(other.description["repo"], plan.description["repo"])
        # Normal approvals must still bind the actual checkout.
        with self.assertRaises(ValueError):
            acceptance.Contract(other, self.contract.record)
        with patch.object(part, "run", side_effect=self.run_check) as worker:
            record = bundle.rehearse(spec, (), self.doc, self.doc["digest"])
            self.assertEqual(worker.call_count, 4)
            self.assertTrue(
                delivery_receipts.audit(self.doc, record, self.doc["digest"])["rehearsed"]
            )
        self.assertEqual((copy / "stock.py").read_text(), "uncommitted\n")
        with patch.object(part, "run") as worker:
            for key in ("original", "comparison", "tests", "dependency_digest", "reference"):
                doc = deepcopy(self.doc)
                doc["package"]["contract"]["plan"][key] = "0" * 64
                doc["digest"] = fingerprint(doc["package"])
                with self.subTest(key=key), self.assertRaises(ValueError):
                    bundle.rehearse(spec, (), doc, doc["digest"])
            with self.assertRaises(ValueError):
                bundle.rehearse(str(copy) + "::" + "0" * 40, (), self.doc, self.doc["digest"])
            worker.assert_not_called()

    def test_tampered_bundle_never_reaches_pytest(self):
        self.delivery()
        from aetheros.workbench import delivery_bundle as bundle

        with patch.object(part, "run") as check:
            with self.assertRaises(ValueError):
                bundle.rehearse(self.spec, (), self.doc, "3" * 64)
            for key in ("diff", "path", "stage", "selection", "checks", "baseline", "traversal"):
                doc = deepcopy(self.doc)
                item = doc["package"]
                if key == "diff":
                    item["patch"] = item["patch"].replace("current + extra", "current * extra")
                if key == "path":
                    item["patch"] = item["patch"].replace("stock.py", "tests/test_stock.py")
                if key == "traversal":
                    item["patch"] = item["patch"].replace("stock.py", "../stock.py")
                if key == "stage":
                    item["job"]["status"] = "passed"
                if key == "selection":
                    item["contract"]["public"] = [0, 1, 2]
                if key == "checks":
                    item["job"]["checks"]["public"]["after"]["skipped"] = 1
                if key == "baseline":
                    item["job"]["checks"]["independent"]["before"]["run"] = item["job"]["checks"][
                        "public"
                    ]["before"]["run"]
                doc["digest"] = fingerprint(item)
                with self.subTest(key=key), self.assertRaises((KeyError, ValueError)):
                    bundle.rehearse(self.spec, (), doc, doc["digest"])
            self.assertFalse(check.called)

    def test_reverse_even_if_independent_replay_fails(self):
        self.delivery()
        from aetheros.workbench import delivery_bundle as bundle

        seen = []

        def broken(p, s, k):
            seen.append(len(k))
            if len(seen) == 4:
                raise RuntimeError("lost run")
            return self.run_check(p, s, k)

        with (
            patch.object(part, "run", side_effect=broken),
            patch.object(bundle, "git", wraps=bundle.git) as commands,
        ):
            with self.assertRaises(RuntimeError):
                bundle.rehearse(self.spec, (), self.doc, self.doc["digest"])
        self.assertTrue(
            any("--reverse" in c.args and "--check" not in c.args for c in commands.call_args_list)
        )
        self.assertEqual(
            self.before, {f.name: f.read_bytes() for f in self.path.iterdir() if f.is_file()}
        )

    def test_rehearsal_cli_pins_digest_and_never_overwrites_output(self):
        self.delivery()
        from scripts import aetheros_delivery as cli
        from io import StringIO

        directory = Path(self.path.parent)
        input = directory / "delivery.json"
        input.write_text(json.dumps(self.doc))
        output = directory / "result.json"
        cmd = [
            "rehearse",
            "--repository",
            self.spec,
            "--bundle",
            str(input),
            "--expected",
            self.doc["digest"],
            "--output",
            str(output),
        ]
        with (
            patch.object(part, "run", side_effect=self.run_check) as worker,
            patch("sys.stdout", new_callable=StringIO),
        ):
            self.assertEqual(cli.main(cmd), 0)
            data = output.read_bytes()
            self.assertEqual(json.loads(data)["status"], "verified")
            self.assertEqual(cli.main(cmd), 1)
            self.assertEqual(output.read_bytes(), data)
            self.assertEqual(worker.call_count, 4)

    def test_offline_audit_binds_both_approval_scopes_and_the_fresh_native_runs(self):
        self.delivery()
        from aetheros.workbench import delivery_bundle as bundle
        from aetheros.workbench import delivery_receipts as audit

        with patch.object(part, "run", side_effect=self.run_check):
            replay = bundle.rehearse(self.spec, (), self.doc, self.doc["digest"])
        expected = self.doc["digest"]
        with patch.object(part, "run") as worker:
            meta = audit.audit(self.doc, replay, expected)
            self.assertTrue(meta["rehearsed"])
            self.assertEqual(meta["public"], 2)
            self.assertEqual(meta["independent"], 2)
            self.assertEqual(meta["origin"], "model")
            self.assertFalse(worker.called)
        for change in (
            lambda d, t: t.update(original="0" * 64, restored="0" * 64),
            lambda d, t: t.update(changed=[]),
            lambda d, t: t["runs"]["public"]["after"].update(
                run=t["runs"]["public"]["before"]["run"]
            ),
            lambda d, t: t["runs"]["independent"]["after"].update(failed=1),
            lambda d, t: d["job"]["checks"]["public"].update(at="changed"),
            lambda d, t: d["job"]["checks"]["independent"].update(seal="3" * 64),
            lambda d, t: d["files"]["stock.py"].update(after="4" * 64),
            lambda d, t: d["job"].update(repo="2" * 64),
            lambda d, t: d["proposal"].update(origin="ignored"),
            lambda d, t: d["contract"]["parent"].update(skipped=1),
        ):
            data, test = deepcopy((self.doc, replay))
            change(data["package"], test)
            pin = test["digest"] = data["digest"] = fingerprint(data["package"])
            with self.assertRaises(ValueError):
                audit.audit(data, test, pin)
