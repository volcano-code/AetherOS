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
