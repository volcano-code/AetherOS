"""No external models, network or upstream source needed."""

import asyncio
from dataclasses import replace
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase, mock
from uuid import uuid4

import test_local_projects as projects
from aetheros.approvals import ApprovalError
from aetheros.history.snapshot import digest
from aetheros.workbench import (
    autopilot,
    call_search,
    coedit,
    execution_context as ctx,
    linked_agent as agent,
    linked_jobs,
    local_deployment,
)
from aetheros.workbench.local_repository import Repository, functions, git

FILES = {
    "orders.py": b"from fees import fee as cost\n\ndef invoice(amount):\n    return amount - cost(amount)\n",
    "fees.py": b"def fee(amount):\n    return amount * 2\n",
}
EDITS = [
    dict(at="A:2", new="return amount + cost(amount)"),
    dict(at="B:2", new="return amount * 3"),
]


def snapshot(files):
    return Repository(
        "sample",
        "a" * 40,
        files,
        [c for path, s in files.items() for c in functions(path, s, "a" * 40)],
        [],
    )


def fake_encoder(payload):
    return dict(input_sha256=digest(payload), cosines=[0] * (len(json.loads(payload)) - 1))


class LinkedTests(TestCase):
    def setUp(self):
        self.repo = snapshot(FILES)
        self.sites = ctx.options(self.repo, call_search.graph(self.repo), 0)["sites"]
        self.ticket = autopilot.from_json(
            "Invoice total amount", [dict(args=[2], expected=8, actual=-2)]
        )

    def test_import_alias_and_shadow(self):
        self.assertEqual(call_search.graph(self.repo)[0], [dict(to=1, name="cost", line=4)])
        hidden = snapshot(
            dict(
                FILES,
                **{
                    "orders.py": FILES["orders.py"].replace(
                        b"invoice(amount)", b"invoice(amount,cost)"
                    )
                },
            )
        )
        self.assertFalse(call_search.graph(hidden))

    def test_relative_and_qualified_import(self):
        repo = snapshot(
            {
                "src/shop/order.py": b"from . import fees as f\ndef invoice(n):\n    return f.fee(n)\n",
                "src/shop/fees.py": FILES["fees.py"],
            }
        )
        self.assertEqual(call_search.graph(repo)[0][0]["name"], "f.fee")

    def test_ambiguous_symbol_excluded(self):
        self.assertFalse(
            call_search.graph(snapshot(dict(FILES, **{"src/fees.py": FILES["fees.py"]})))
        )

    def test_reject_mismatched_embedding(self):
        with self.assertRaisesRegex(ValueError, "encoder mismatch"):
            call_search.rank(self.repo, "invoice", lambda payload: fake_encoder(b"[]"))

    def test_dense_rank_used(self):
        def encode(payload):
            self.assertEqual(len(json.loads(payload)), 3)
            return dict(input_sha256=digest(payload), cosines=[-100, 100])

        _, _, record = call_search.rank(self.repo, "invoice", encode)
        self.assertEqual(record["order"], [0, 1])
        self.assertEqual(record["top"][0], 1)

    def test_exception_context(self):
        with mock.patch.object(
            ctx,
            "probe",
            return_value=[
                dict(value=["value", {"__aetheros_observed__": ["KeyError", [[2, {"a": "dict"}]]]}])
            ],
        ):
            result = ctx.spectrum("", "return None", [[1]])
        self.assertEqual(result[0]["value"], ["error", "KeyError"])
        self.assertEqual(result[0]["frames"][0][0], 2)

    def test_atomic_rejection(self):
        for bad in [
            "import os",
            "return missing",
            "return amount.__class__",
            "return eval(amount)",
        ]:
            changes = coedit.apply(self.repo, self.sites, [EDITS[0], dict(at="B:2", new=bad)])
            with self.assertRaises(ValueError):
                coedit.render(self.repo, self.sites, changes)
            self.assertEqual(self.repo.files["orders.py"], FILES["orders.py"])

    def test_anchors_and_stale_sources(self):
        with self.assertRaisesRegex(ValueError, "duplicate_anchor"):
            coedit.apply(self.repo, self.sites, [EDITS[0]] * 2)
        changes = coedit.apply(self.repo, self.sites, EDITS)
        with self.assertRaisesRegex(ValueError, "stale"):
            coedit.render(replace(self.repo, revision="0" * 40), self.sites, changes)

    def test_same_module_offsets(self):
        repo = snapshot(
            {
                "combined.py": FILES["orders.py"]
                .replace(b"from fees import fee as cost", b"")
                .replace(b"cost(", b"fee(")
                + FILES["fees.py"]
            }
        )
        sites = ctx.options(repo, call_search.graph(repo), 0)["sites"]
        edits = [dict(at="A:2", new="n = fee(amount)\nreturn n + amount"), EDITS[1]]
        changes = coedit.apply(repo, sites, edits)
        modules, _ = coedit.render(repo, sites, changes)
        self.assertIn(b"return amount * 3", modules["combined.py"])
        self.assertIn(b"return n + amount", modules["combined.py"])

    def test_leading_with_can_bind_an_unchanged_value(self):
        repo = snapshot(
            {
                "mod.py": b"def load(stream):\n    with stream as fp:\n        data = fp.read()\n    return data\n"
            }
        )
        sites = {"A": repo.index[0][0]}
        changes = coedit.apply(repo, sites, [dict(at="A:4", new="return data.strip()")])
        self.assertIn("data.strip", coedit.render(repo, sites, changes)[1])
        with self.assertRaises(ValueError):
            coedit.render(repo, sites, {"A": changes["A"].replace("fp.read()", "fp.write()")})

    def test_feedback_repairs_two_functions(self):
        replies = iter([dict(tool="inspect_callee"), dict(edits=EDITS[:1]), dict(edits=EDITS)])
        prompts = []

        async def ask(p):
            prompts.append(p)
            return next(replies), None, {}

        def trace(text, driver, rows):
            value = 8 if "* 3" in text else 6 if "+" in text else -2
            return [dict(value=["value", value], events=[[2, "line", ""]])]

        location = ctx.locate(self.repo, self.ticket, fake_encoder, trace)
        result, changes = asyncio.run(
            agent.solve(self.repo, self.ticket, location, ask, trace, lambda *_: [])
        )
        self.assertEqual(result["status"], "public_pass")
        self.assertIn('["value", 6]', prompts[2]["context"])
        self.assertEqual(set(changes), {"A", "B"})
        self.assertEqual(len(coedit.render(self.repo, self.sites, changes)[0]), 2)

    def test_model_inventory_no_implicit_download(self):
        with TemporaryDirectory() as root:
            self.assertEqual(local_deployment.inventory(root), {})
            p = Path(root) / "manifests/registry.ollama.ai/library/qwen2.5-coder/14b"
            p.parent.mkdir(parents=True)
            p.write_bytes(b"test")
            self.assertEqual(
                local_deployment.inventory(root), {"qwen2.5-coder:14b": digest(b"test")}
            )


class ReviewTests(TestCase):
    setUp = projects.LocalProjects.setUp
    send = projects.LocalProjects.send
    wait = projects.LocalProjects.wait

    def test_whole_bundle_review_and_revalidation(self):
        for name, data in FILES.items():
            (self.path / name).write_bytes(data)
        git(self.path, "add", "orders.py", "fees.py")
        git(
            self.path,
            "-c",
            "user.name=fixture",
            "-c",
            "user.email=example@example.invalid",
            "commit",
            "-qm",
            "pair",
        )
        self.app.projects = self.service = projects.LocalJobs(self.queue, [self.path])
        (repo,) = self.service.repos.values()
        index = next(i for i, (c, *_) in enumerate(repo.index) if c["path"] == "orders.py")
        sites = ctx.options(repo, call_search.graph(repo), index)["sites"]
        changes = coedit.apply(repo, sites, EDITS)
        audit = dict(sites=sites, attempts=[], turns=[], rejected=[], status="public_pass")
        response = (dict(probes=[{}], search={}), audit, changes)
        req = dict(
            action="linked",
            id=uuid4().hex,
            model="q8",
            repo=repo.key,
            issue="invoice",
            examples="[]",
        )
        self.send(dict(req, path="other"), status=400)
        with (
            mock.patch.object(agent, "generate", return_value=response),
            mock.patch.object(
                agent.autopilot.engine,
                "run_tests",
                side_effect=[projects.result(1), projects.result()],
            ) as tests,
        ):
            self.send(req)
            review = self.wait("review")
            self.assertFalse(tests.called)
            self.assertNotIn("code", self.send()["jobs"][0]["attempts"][0])
            job = self.service.history()[0][req["id"]]
            job["attempts"][0]["code"]["B"] = changes["B"].replace("* 3", "* 4")
            with self.assertRaises(ApprovalError):
                linked_jobs.candidate(repo, job)
            self.send(dict(review, action="test"))
            self.wait("passed")
            self.assertEqual(tests.call_count, 2)
            files = tests.call_args_list[1].args[0].files
            self.assertIn(b"+ cost", files["orders.py"])
            self.assertIn(b"* 3", files["fees.py"])
            self.assertEqual((self.path / "fees.py").read_bytes(), FILES["fees.py"])


class GradingTests(TestCase):
    def test_wrong_target_and_wrong_hidden_value_both_fail(self):
        from aetheros.history import sixteen_score as scoring

        task = dict(id="C01", path="target.py", parent="a" * 40, symbol="parse", lines=[4, 4])
        ctrl = dict(hidden=[0], after=[["value", 3]])
        cite = dict(revision=task["parent"], path="other.py", symbol="parse", start=4)
        audit = dict(
            location=dict(choice=0, probes=[dict(sites=dict(A=cite))]),
            arms=dict(
                agent=dict(status="public_pass", selected=0, attempts=[dict(origin="model")])
            ),
        )
        with mock.patch.object(scoring, "observe", return_value=[["value", 4]]) as hidden:
            wrong = scoring.grade(task, ctrl, audit, {"agent": "candidate"})
            self.assertEqual(wrong["arms"]["agent"]["status"], "wrong_location")
            hidden.assert_not_called()
            cite["path"] = task["path"]
            missed = scoring.grade(task, ctrl, audit, {"agent": "candidate"})
            self.assertEqual(missed["arms"]["agent"]["status"], "hidden_failed")
            hidden.assert_called_once()


class PredicateReviewTests(TestCase):
    def test_only_original_empty_membership_alternative(self):
        from scripts.aetheros_predicate_review import guarded_filter

        original = "def choose(values, allowed, other):\n    return list(filter(lambda v: v in allowed, values))"
        candidate = original.replace("in allowed", "in allowed or not allowed")
        guarded_filter(original, candidate)
        for altered in [
            candidate.replace("not allowed", "not other"),
            candidate.replace("not allowed", "not allowed.pop()"),
            candidate.replace("list(", "tuple("),
            candidate.replace("v in", "other in"),
        ]:
            with self.assertRaises(ValueError):
                guarded_filter(original, altered)
