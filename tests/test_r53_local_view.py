"""Private trace export remains subordinate to successful public replay."""

import json
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase

from aetheros.workbench import causal_inspector as inspect, causal_local_view as local
from scripts import aetheros_causal_report as export
import test_21_views as views
import test_r53_propose as cli
from test_r53_agent import out


class Access(TestCase):
    def setUp(self):
        self.fixture = cli.Preview()
        self.fixture.setUp()
        self.addCleanup(self.fixture.doCleanups)

    def emit(self, key):
        sample = self.fixture
        return cli.app.run(
            [
                "verify",
                *sample.args,
                "--output",
                str(sample.output),
                "--digest",
                key,
                "--path-report",
            ]
        )

    def test_opt_in_local_export_never_regenerates_modifies_or_overwrites(self):
        f = self.fixture
        data = f.create()
        before = {s.name: s.read_bytes() for s in f.output.iterdir()}
        self.assertEqual(set(before), {"proposal.patch", "evidence.json"})
        f.trace.reset_mock()
        with self.assertRaises(ValueError):
            self.emit("1" * 64)
        p = f.output / "paths.html"
        self.assertFalse(p.exists())
        response = self.emit(data["digest"])
        f.trace.assert_not_called()
        f.model.assert_not_called()
        self.assertEqual(p.stat().st_mode & 0o077, 0)
        self.assertEqual(
            response["path_report"],
            dict(filename="paths.html", sha256=cli.app.digest(p.read_bytes())),
        )
        self.assertEqual(response["verification"], "replayed")
        self.assertNotIn("orders.py", json.dumps(response))
        self.assertIn("orders.py", p.read_text())
        self.assertNotIn(str(f.root), p.read_text())
        self.assertIn("default-src 'none'", p.read_text())
        self.assertEqual({name: (f.output / name).read_bytes() for name in before}, before)
        with self.assertRaises(FileExistsError):
            self.emit(data["digest"])
        p.unlink()
        p.symlink_to(f.ticket)
        with self.assertRaises(FileExistsError):
            self.emit(data["digest"])
        self.assertEqual(json.loads(f.ticket.read_text()), cli.CASE)

    def test_no_reproduction_gives_decision_only(self):
        f = self.fixture
        f.trace.side_effect = None
        f.trace.return_value = out(1, 4)
        result = f.create()
        self.assertEqual(result["status"], "not_reproduced")
        self.emit(result["digest"])
        self.assertNotIn("orders.py", (f.output / "paths.html").read_text())
        self.assertFalse((f.output / "proposal.patch").exists())

    def test_changed_patch_cannot_produce_a_trace(self):
        f = self.fixture
        data = f.create()
        (f.output / "proposal.patch").write_bytes(b"edited")
        with self.assertRaises(ValueError):
            self.emit(data["digest"])
        self.assertFalse((f.output / "paths.html").exists())


def track(blocks, lines, aliases=None):
    obs = dict(value=["value", 5], events=[[n, "line", ""] if type(n) is int else n for n in lines])
    return inspect.trace(
        blocks, [obs], dict(expected=[["value", 5]], issue="calculate total", aliases=aliases), []
    )


class Links(TestCase):
    def test_loop_links_to_the_specific_write_and_skip_exhaustion(self):
        blocks = {
            "A": "def scan(values):\n    x = 0\n    for value in values:\n        x += value\n    return x, value"
        }
        result = track(blocks, [2, 3, 4, 3, 4, 3, 5])
        links = result["rows"][0]["links"]
        self.assertEqual(links[2]["guards"], [1])
        self.assertEqual(links[4]["guards"], [3])
        self.assertEqual(
            links[4]["writes"], [dict(index=2, names=["x"]), dict(index=3, names=["value"])]
        )
        self.assertEqual(
            links[6]["writes"], [dict(index=3, names=["value"]), dict(index=4, names=["x"])]
        )

    def test_failed_assignment_does_not_replace_previous_value(self):
        code = "def f(x):\n    n = 1\n    try:\n        n = 5 / x\n    except ZeroDivisionError:\n        return n"
        result = track({"A": code}, [2, 3, 4, [4, "exception", "ZeroDivisionError"], 5, 6])
        self.assertEqual(result["rows"][0]["links"][-1]["writes"], [dict(index=0, names=["n"])])

    def test_two_function_replay_and_alias_resolution(self):
        original = {
            "A": "def f(n):\n    return tools.normalize(n)",
            "B": "def norm(k):\n    return k or 5",
        }
        point = dict(sites={"A": {}, "B": {"symbol": "norm"}}, edge={"name": "tools.normalize"})
        code = cli.app.execution_context.bundle(None, point, original)
        self.assertEqual(local._blocks(None, point, code, original), original)
        with self.assertRaises(ValueError):
            local._blocks(None, point, code + "\nother=0", original)
        self.assertIsNone(track(original, [2, 4])["rows"][0]["links"][-1]["caller"])
        case = track(original, [2, 4], dict(B="tools.normalize"))
        self.assertEqual(case["rows"][0]["path"], ["A:2", "B:2"])
        self.assertEqual(case["rows"][0]["links"][-1]["caller"], 0)

    def test_executed_program_must_match_before_line_adjustment(self):
        scope = cli.app.causal_context.Context(prefix="LIMIT = 3\n")
        code = "def f(x):\n    return x+LIMIT"
        driver = "return f(*x)"
        args = [[2]]
        receipt = dict(
            request=cli.app.fingerprint([scope.prefix + code, driver, args]),
            observed=[dict(events=[[3, "line", ""]], value=["value", 5])],
        )
        obs = local._observation(scope, code, driver, args, receipt)
        self.assertEqual(obs[0]["events"][0][0], 2)
        for fields in [
            (code + " + 2", driver, args),
            (code, "return f(x)", args),
            (code, driver, [[3]]),
        ]:
            with self.assertRaises(ValueError):
                local._observation(scope, *fields, receipt)

    def test_incomplete_probe_and_static_refusal_are_distinct(self):
        log = dict(
            attempts=[
                dict(stage="edit", executed=False, status="rejected", origin="written"),
                dict(stage="correct", executed=True, status="failed", origin="rule"),
                dict(stage="recover", executed=False, status="inconclusive", origin="written"),
            ],
            investigation=dict(probes=[dict(status="measured")]),
        )
        self.assertEqual([k for k, _, _ in local._public_calls(log)], ["edit2", "probe1", "edit3"])
        log["attempts"].pop()
        self.assertEqual([k for k, _, _ in local._public_calls(log)], ["edit2", "probe1"])

    def test_no_code_in_data_becomes_html(self):
        page = export.render(
            dict(
                local=dict(
                    examples=[],
                    notes=["</script> <b>not html</b>"],
                    receipt="a" * 64,
                    executed=False,
                )
            )
        )
        self.assertEqual(page.count("</script>"), 1)
        self.assertNotIn("<b>not html</b>", page)
        self.assertNotIn("cases.md", page)
        self.assertEqual(local._text([2**67, 1.0]), "[147573952589676412928,1.0]")


class Browser(views.StopViews):
    def exercise(self, browser):
        temp = TemporaryDirectory()
        try:
            x = "</script> <b>stay as text</b>"
            code = "def f(x):\n    y = x or 7\n    return y"
            snapshot = track({"A": code}, [2, 3])
            snapshot["rows"][0].update(display="5")
            snapshot.update(title="父版本", offset=None)
            a = dict(
                revision="abcd",
                file="module.py",
                symbol="f",
                inputs=["[5]"],
                expected=["5"],
                variants={"parent": snapshot},
            )
            obj = dict(examples=[a], notes=[x], receipt="1" * 64, executed=True)
            page = Path(temp.name) / "paths.html"
            page.write_text(export.render(dict(local=obj)))
            requests = []
            browser.on("request", lambda req: requests.append(req.url))
            browser.goto(page.as_uri())
            self.assertIn(x, browser.locator(".cr-notes").inner_text())
            self.assertEqual(browser.locator(".cr-notes b").count(), 0)
            self.assertEqual(browser.locator(".cr-demo,.cr-results").count(), 0)
            browser.get_by_role("button", name="可能写入 y").click()
            self.assertIn("y = x or 7", browser.locator(".cr-here").inner_text())
            browser.get_by_role("button", name="下一步").click()
            self.assertIn("return y", browser.locator(".cr-here").inner_text())
            self.assertTrue(browser.evaluate("document.documentElement.scrollWidth<=innerWidth+1"))
            self.assertEqual(requests, [page.as_uri()])
        finally:
            temp.cleanup()
