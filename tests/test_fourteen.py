"""Offline checks of paired repair logic. No model, network, Docker or upstream Git needed."""

from copy import deepcopy
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from aetheros.history import eleven_model, fourteen as run, fourteen_score as score
from aetheros.history.fourteen_model import BASELINES, Profile, transport
from aetheros.history.fourteen_search import Option, generate, helpers, next_option
from aetheros.history.fourteen_trace import localize
from aetheros.workbench import local_search
from aetheros.workbench.local_repository import Repository, functions

SRC = "def choose(xs):\n    return max(xs)"
REV = "1" * 40
PASS = [["value", None], ["value", 5]]
FAIL = [["error", "ValueError"], ["value", 5]]


def traces(outputs):
    return [dict(value=v, events=[[2, "line", ""], [2, "return", ""]]) for v in outputs]


def item():
    return run.Public(
        SRC,
        REV,
        "choose should handle empty lists",
        [],
        [[[]], [[1, 5]]],
        PASS,
        traces(FAIL),
        "return choose(*x)",
    )


def attempt(option, **kwargs):
    return dict(
        dict(
            at=option.at,
            family=option.family,
            ast=option.key,
            failed=[0],
            regressed=[],
            repaired=[],
        ),
        **kwargs,
    )


class TraceTests(unittest.TestCase):
    def test_coverage_counts_once_per_input_and_maps_multiline(self):
        src = "def f(xs):\n    if xs:\n        return max(\n            xs)\n    return None"
        observed = traces(FAIL)
        observed[0]["events"] = [
            [2, "line", ""],
            [3, "line", ""],
            [4, "line", ""],
            [3, "exception", "ValueError"],
        ]
        observed[1]["events"] = [[2, "line", ""], [5, "return", ""]]
        rank = localize(src, observed, PASS)
        self.assertEqual([r["at"] for r in rank], [3, 2])
        self.assertEqual((rank[0]["exceptions"], rank[0]["failing"], rank[0]["score"]), (1, 1, 1.0))
        self.assertEqual(rank[1]["score"], 0.707107)

    def test_exception_wins_equal_coverage(self):
        observed = [
            dict(
                events=[[2, "line", ""], [3, "exception", "TypeError"]],
                value=["error", "TypeError"],
            )
        ]
        self.assertEqual(
            localize("def f():\n    x=1\n    return x", observed, PASS[:1])[0]["at"], 3
        )
        self.assertFalse(localize(SRC, traces(PASS), PASS))

    def test_no_partial_results(self):
        with self.assertRaises(ValueError):
            run.ft.failures(traces(FAIL)[:1], PASS)
        with patch.object(run.ft, "DockerTestBackend") as backend:
            response = backend.return_value.run.return_value
            response.status = "passed"
            response.stdout = '[{"events":[]}]'
            with self.assertRaisesRegex(ValueError, "trace incomplete"):
                run.ft.trace(SRC, "return 1", [1])
            response.cleanup_confirmed = False
            with self.assertRaisesRegex(ValueError, "incomplete"):
                run.ft.trace(SRC, "return 1", [1])

    def test_public_trace_does_not_expose_driver(self):
        problem = item()
        problem.driver = "never_send_driver_to_model"
        prompt = problem.prompt()
        self.assertNotIn(problem.driver, str(prompt))
        self.assertIn("ValueError", prompt["context"])
        self.assertEqual(prompt["schema"]["properties"]["at"]["enum"], ["2"])


class SearchTests(unittest.TestCase):
    def test_replay_accepts_312_empty_lists_but_rejects_changed_evidence(self):
        source = "def f(x):\n    return x"
        tree = (
            "Module(body=[FunctionDef(name='f', args=arguments(posonlyargs=[], "
            "args=[arg(arg='x')], kwonlyargs=[], kw_defaults=[], defaults=[]), "
            "body=[Return(value=Name(id='x', ctx=Load()))], decorator_list=[], "
            "type_params=[])], type_ignores=[])"
        )
        current = dict(ast=Option(2, "identity", source).key, module=run.digest(source.encode()))
        old = dict(current, ast=run.digest(tree.encode()))
        row = dict(attempts=[current])
        record = dict(attempts=[old])
        score.match_replay(row, record, [source])
        with self.assertRaises(ValueError):
            score.match_replay(row, record, [source + " "])
        with self.assertRaises(ValueError):
            score.match_replay(row, dict(attempts=[dict(old, ast="e" * 64)]), [source])

    def test_only_executed_lines_generate_patches(self):
        self.assertEqual(generate(SRC, "", [], []), [])
        choices = item().pool()
        self.assertGreaterEqual(len(choices), 2)
        self.assertEqual(len(choices), len(set(x.key for x in choices)))
        self.assertIn("default=None", choices[0].code)

    def test_new_hypothesis_on_fresh_site(self):
        a = Option(2, "same", "x=1")
        alias = Option(3, "other", "x = 1 # whitespace")
        other = Option(2, "same", "x=2")
        stagnant = Option(2, "offset", "x=4")
        fresh = Option(3, "offset", "x=5")
        tried = [attempt(a)]
        self.assertIsNone(next_option([a, alias, other], tried))
        self.assertEqual(next_option([alias, stagnant, fresh], tried), fresh)
        self.assertEqual(next_option([stagnant, fresh], [attempt(a, repaired=[0])]), stagnant)
        self.assertEqual(
            next_option([stagnant, fresh], [attempt(a, repaired=[0], regressed=[1])]), fresh
        )

    def test_minimal_passing_solution_and_tie_order(self):
        rows = [dict(size=1, failed=[0]), dict(size=4, failed=[]), dict(size=2, failed=[])]
        self.assertEqual(run.select(rows), 2)
        self.assertEqual(run.select([rows[2], rows[2]]), 0)
        self.assertIsNone(run.select(rows[:1]))

    def test_model_miss_then_rule_recovers(self):
        client = SimpleNamespace(verify=lambda *a: ({"at": "2", "new": "return min(xs)"}, None))

        def execute(opt, index):
            return traces(PASS if "default=None" in opt.code else FAIL)

        result, winner = run.solve(item(), client, "q8", {}, execute)
        self.assertEqual(result["selected"], 1)
        self.assertEqual([r["origin"] for r in result["attempts"]], ["model", "grammar"])
        self.assertEqual(result["attempts"][1]["repaired"], [0])
        self.assertIn("max", winner.code)

    def test_invalid_model_cannot_receive_grammar_credit(self):
        client = SimpleNamespace(verify=lambda *a: (None, "output_truncated"))
        result, winner = run.solve(item(), client, "q8", {}, lambda *args: traces(PASS))
        self.assertEqual(result["error"], "output_truncated")
        self.assertEqual(result["attempts"][0]["origin"], "grammar")
        self.assertIsNotNone(winner)

    def test_no_model_control_capacity_and_abstention(self):
        problem = item()
        with patch.object(
            problem, "pool", return_value=[Option(2, str(n), f"a={n}") for n in range(10)]
        ):
            report, chosen = score.baseline(problem, lambda *a: traces(FAIL))
        self.assertEqual(len(report["attempts"]), 4)
        self.assertIsNone(chosen)
        self.assertIsNone(report["selected"])

    def test_predicates_must_be_local_and_match_issue(self):
        module = (
            "def has_usb(d): pass\ndef can_usb(d,x): pass\ndef is_metal(): pass\ndef usb(): pass"
        )
        self.assertEqual(helpers(module, "USB enabled"), [["has_usb", 1]])
        self.assertEqual(helpers(module, "unknown"), [])


class AdapterTests(unittest.TestCase):
    def test_coder_file_layout_with_two_tiny_test_layers(self):
        # Only validate configuration and mounts. These are not model weights.
        with TemporaryDirectory() as d:
            root = Path(d)
            tag = "qwen2.5-coder:14b"
            path = root / eleven_model.manifest(tag)
            path.parent.mkdir(parents=True)
            (root / "blobs").mkdir()
            layers = []
            for content in [b"config", b"mock"]:
                h = run.digest(content)
                (root / "blobs" / ("sha256-" + h)).write_bytes(content)
                layers.append(dict(size=len(content), digest="sha256:" + h))
            path.write_text(json.dumps(dict(config=layers[0], layers=layers[1:])))
            profile = Profile("coder", tag, run.digest(path.read_bytes()))
            client = transport(profile, root)
            client.local.BIN = root / "runtime-fixture"
            client.local.BIN.write_bytes(b"test-runtime")
            client.local.OLLAMA_SHA = run.digest(b"test-runtime")
            client.local.LIBRARIES = {}
            mounts = client._mounts("coder")
            self.assertEqual(mounts["/models/" + eleven_model.manifest(tag)], path)
            self.assertEqual(client.local.CMD[-2:], [tag, profile.pin])
            self.assertEqual(len([k for k in mounts if k.startswith("/models/blobs/")]), 2)
            path.write_bytes(b"changed")
            with self.assertRaisesRegex(ValueError, "manifest mismatch"):
                client._mounts("coder")

    def test_isolated_models_have_identical_limits_and_input(self):
        p = Profile("coder", "qwen2.5-coder:14b", "f" * 64)
        opts = []
        for profile in (*BASELINES, p):
            client = transport(profile)
            body = client.payload(item().prompt(), profile.arm)
            self.assertEqual(body.pop("model"), profile.name)
            opts.append(body)
        self.assertEqual(opts[0], opts[1])
        self.assertEqual(opts[0], opts[2])
        self.assertEqual(opts[0]["options"]["num_predict"], 96)
        self.assertFalse(opts[0]["think"])
        self.assertNotIn("coder", eleven_model.PROFILES)
        self.assertEqual(eleven_model.LIMIT, 224)

    def test_wrong_or_missing_profiles_do_not_fall_back(self):
        for args in [
            ("coder", "qwen3:8b", "f" * 64),
            ("coder", "qwen3-coder:../x", "f" * 64),
            ("coder", "qwen3-coder:30b", "unknown"),
            ("r32", "other", "f" * 64),
        ]:
            with self.assertRaises(ValueError):
                Profile(*args)
        with TemporaryDirectory() as d:
            client = transport(Profile("coder", "qwen3-coder:30b", "a" * 64), d)
            with self.assertRaises(FileNotFoundError):
                client._mounts("coder")

    def test_coder_mount_is_bound_to_manifest_and_layers(self):
        with TemporaryDirectory() as d:
            name = "qwen2.5-coder:14b"
            path = Path(d) / eleven_model.manifest(name)
            path.parent.mkdir(parents=True)
            path.write_text('{"config":{"size":1,"digest":"not-a-layer"},"layers":[]}')
            for pin in ("f" * 64, run.digest(path.read_bytes())):
                client = transport(Profile("coder", name, pin), d)
                with self.assertRaises(ValueError):
                    client._mounts("coder")

    def test_controls_have_failures_in_both_partitions_and_no_overlap(self):
        data = json.loads((run.EV / "plan.json").read_bytes())
        run.validate(data)
        for c in data["controls"].values():
            self.assertFalse(set(c["public"]) & set(c["hidden"]))
            for part in ("public", "hidden"):
                self.assertTrue(any(c["before"][i] != c["after"][i] for i in c[part]))
        bad = deepcopy(data)
        row = bad["controls"]["G01"]
        row["public"].append(row["hidden"][0])
        with self.assertRaises(ValueError):
            run.validate(bad)
        data["protocol"]["total_candidates"] += 1
        with self.assertRaises(ValueError):
            run.validate(data)


class LocalSearchTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        raw = (SRC + "\n").encode()
        self.repo = Repository("project", REV, {"x.py": raw}, list(functions("x.py", raw, REV)), [])
        self.rows = [dict(args=[[]], expected=None), dict(args=[[5]], expected=5)]

    async def test_read_only_patch(self):
        original = self.repo.files.copy()
        with (
            patch.object(local_search.engine, "read", return_value=[]),
            patch.object(run.ft, "trace", side_effect=[traces(FAIL), traces(PASS), traces(FAIL)]),
        ):
            record = await local_search.propose(self.repo, "choose", self.rows)
        self.assertEqual(self.repo.files, original)
        self.assertEqual(record["status"], "needs_review")
        self.assertIn("+++ b/x.py", record["patch"])
        self.assertIn("default=None", record["patch"])

    async def test_reject_non_reproduction(self):
        with (
            patch.object(local_search.engine, "read", return_value=[]),
            patch.object(run.ft, "trace", return_value=traces(PASS)),
        ):
            with self.assertRaisesRegex(ValueError, "failing"):
                await local_search.propose(self.repo, "choose", self.rows)

    def test_invalid_examples_or_symbol(self):
        with self.assertRaises(ValueError):
            local_search.target(self.repo, "choose", "other")
        for entries in [[], self.rows * 2, [{"args": 1, "expected": 2}] * 2]:
            with self.assertRaises(ValueError):
                local_search.examples(entries)
