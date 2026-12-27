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
