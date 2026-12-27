"""An offline browser exercise may only grant the registered actions in order."""

from unittest import TestCase


class BrowserAction(TestCase):
    def test_bound_actions_and_terminal_stops(self):
        from scripts.ci.native_walkthrough import next_action

        for status, number, action in (
            ("review", 1, "test"),
            ("review", 2, "test"),
            ("failed", 1, "revise"),
            ("failed", 2, None),
            ("passed", 1, "accept"),
            ("passed", 2, "accept"),
            ("verified", 2, "bundle"),
            ("independent_failed", 1, None),
            ("invalid", 1, None),
            ("unconfirmed", 1, None),
            ("interrupted", 1, None),
        ):
            with self.subTest(status=status, number=number):
                self.assertEqual(next_action(status, number), action)
        with self.assertRaises(ValueError):
            next_action("review", 3)

    def test_no_action_on_changed_repo_question_or_authority(self):
        from scripts.ci.native_walkthrough import check_job

        entry = dict(repo="a", parent="b", issue="c", contract="d")
        job = dict(repo="a", revision="b", issue="c", contract="d", delivery=True, model="q8")
        check_job(job, entry)
        for field in job:
            with self.subTest(field=field), self.assertRaises(ValueError):
                check_job(dict(job, **{field: None}), entry)


class NativeMetrics(TestCase):
    def test_programming_errors_never_count_as_delivery(self):
        from aetheros.history.native_score import aggregate, registration

        plan = registration()
        rows = {
            k: dict(
                name=t["name"],
                reproduced=True,
                proposed=True,
                tested=True,
                passed=True,
                accepted=True,
                exported=True,
                rehearsed=False,
                requests=2,
                tokens=100,
                model_ms=1000,
                revised=False,
            )
            for k, t in plan["tickets"].items()
        }
        self.assertFalse(aggregate(plan, rows)["goal_met"])
        rows["N01"]["rehearsed"] = True
        rows["N02"]["rehearsed"] = True
        rows["N03"]["rehearsed"] = True
        result = aggregate(plan, rows)
        self.assertTrue(result["goal_met"])
        self.assertEqual(result["delivery_repos"], 2)
        self.assertEqual(result["tasks"], 6)
        rows["N02"]["accepted"] = False
        with self.assertRaises(ValueError):
            aggregate(plan, rows)
        rows.pop("N02")
        with self.assertRaises(ValueError):
            aggregate(plan, rows)

    def test_changing_evidence_or_reusing_approval_is_rejected(self):
        from aetheros.history.native_score import approvals

        job = dict(
            id="first",
            binding="h",
            round=1,
            checks={
                "public": {"verdict": "passed"},
                "independent": {"verdict": "independent_failed"},
            },
            status="independent_failed",
        )
        actions = [
            dict(action=a, status=s, id="first", binding="h", elapsed=1.0)
            for a, s in (
                ("deliver", "review"),
                ("test", "passed"),
                ("accept", "independent_failed"),
            )
        ]
        approvals([job], actions)
        for changed in (
            actions[:2],
            actions[::-1],
            actions + [actions[2]],
            [*actions[:2], dict(actions[2], binding="different")],
        ):
            with self.assertRaises(ValueError):
                approvals([job], changed)
