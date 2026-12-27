"""Blind scoring is downstream of every seal. These fixtures have no held-out answers."""

import unittest
from copy import deepcopy
from unittest.mock import patch


def fixture():
    labels = [["value", i] for i in range(9)]
    changed = [["value", -5] if i in (0, 1, 2, 4) else v for i, v in enumerate(labels)]
    ctrl = dict(
        issue="example",
        rows=[[i] for i in range(9)],
        driver="return ENTRY(*x)",
        before=changed,
        after=labels,
        mutated=labels[:8] + [["value", 0]],
        public=[0, 1, 2, 3],
        hidden=[4, 5, 6, 7, 8],
    )
    ticket = dict(
        parent="1" * 40,
        repo="project",
        issue=ctrl["issue"],
        adapter=ctrl["driver"],
        inputs=ctrl["rows"][:4],
        actual=ctrl["before"][:4],
        expected=ctrl["after"][:4],
    )
    return ticket, dict(parent=ticket["parent"], repo="owner/project"), ctrl


class Blind(unittest.TestCase):
    def test_admission_catches_mutant_leak_and_redistributing_rows(self):
        from aetheros.history.blind_score import check_partition

        ticket, task, ctrl = fixture()
        check_partition(ticket, task, ctrl)
        for change in (
            dict(public=[1, 2, 3, 4]),
            dict(hidden=list(range(4, 8))),
            dict(hidden=list(range(3, 9))),
            dict(rows=ctrl["rows"][:-1] + ctrl["rows"][:1]),
            dict(mutated=ctrl["before"]),
            dict(mutated=ctrl["after"]),
            dict(before=ctrl["before"][:4] + ctrl["after"][4:]),
            dict(before=ctrl["before"][:4] + [["value", -5]] * 5),
            dict(driver="return 0"),
            dict(issue="changed"),
        ):
            with self.subTest(change=list(change)), self.assertRaises(ValueError):
                check_partition(ticket, task, dict(ctrl, **change))
        for change in (
            dict(repo="wrong"),
            dict(parent="2" * 40),
            dict(expected=ctrl["before"][:4]),
        ):
            with self.subTest(change=change), self.assertRaises(ValueError):
                check_partition(dict(ticket, **change), task, ctrl)

    def test_no_control_read_on_partial_or_unsealed_batch(self):
        from aetheros.history import blind_score as q

        seen = []

        def load(path):
            seen.append(path.name)
            if path.name == "frozen.json":
                return {"plan": q.REGISTRATION, "records": {}, "receipts": {}}
            return q.twenty.load(path)

        with patch.object(q, "read", load), self.assertRaises(ValueError):
            q.open_seal()
        self.assertIn("frozen.json", seen)
        self.assertNotIn("controls.json", seen)

    def test_future_changes_cannot_silently_replace_registered_source_or_budget(self):
        from aetheros.history import blind_score as q

        data, plan, reserve = q.registration()
        for obj, key in ((data, "commitment"), (plan, "requests"), (reserve, "native")):
            original = deepcopy(obj)
            obj[key] = None
            with self.assertRaises(ValueError):
                q.check_registration(data, plan, reserve)
            obj.update(original)


class Revealed(unittest.TestCase):
    def test_verify_can_reject_the_two_public_false_positives_without_runner(self):
        from aetheros.history import blind_score as q

        data, plan, batch, answer = q.open_seal()
        report = q.read(q.EV / "report.json")
        self.assertEqual(
            q.verify(data, plan, batch, answer, report),
            "87b5bc1f7993e9f5ea1d0ff8afc1463ec3ad699a31812bbaae0780e670206be6",
        )
        self.assertFalse(report["goal_met"])
        self.assertEqual(
            [k for k, r in report["rows"].items() if r["arms"]["agent"]["public"]], ["F09", "F21"]
        )
        for k in ("F09", "F21"):
            row = report["rows"][k]["arms"]["agent"]
            self.assertEqual((row["source"], row["status"]), ("grammar", "hidden_failed"))
            amended = deepcopy(report)
            amended["grades"][k]["arms"]["agent"]["observations"].pop()
            with self.assertRaises(ValueError):
                q.verify(data, plan, batch, answer, amended)
        with self.assertRaises(ValueError):
            q.verify(data, plan, batch, answer, dict(report, goal_met=True))
        reserve = q.read(q.protocol.EV / "reserve.json")
        answer["controls"]["F21"]["rows"].reverse()
        with self.assertRaises(ValueError):
            q.population(data, reserve, answer)
