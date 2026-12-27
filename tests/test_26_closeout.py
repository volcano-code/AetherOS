"""The portable and authenticated views have one source, independent of local user data."""

from copy import deepcopy
import json
from unittest import TestCase
from unittest.mock import patch

import test_local_projects as projects
from scripts.aetheros_candidate import replay


class Archived(TestCase):
    def test_separate_denominators_reconcile_and_fail_closed_on_tampering(self):
        from aetheros.history import closeout

        report = closeout.collect()
        self.assertEqual(
            set(report),
            {"challenge", "development", "blind", "native", "trial", "practice", "timing"},
        )
        totals = replay.recount(report)
        self.assertEqual(totals["blind"], "0/24")
        self.assertEqual(totals["development"], "10/12")
        self.assertEqual(totals["net_over_rules"], 0)
        self.assertEqual(totals["human_trial"], "pending")
        self.assertEqual(totals["timed_replays"], 36)
        for key in (
            "public_examples",
            "Authorization",
            "credential_id",
            "operator_edits",
            "native_feedback",
            "changed-",
            "arguments",
            "hidden_inputs",
            "session_id",
        ):
            self.assertNotIn(json.dumps(key) + ":", json.dumps(report))
        for parent, key, wrong in [
            ("blind", "net", 1),
            ("native", "rows", report["native"]["rows"][:-1]),
            ("trial", "goal_met", True),
            ("trial", "status", "passed"),
        ]:
            with self.subTest(key=key), self.assertRaises(ValueError):
                changed = deepcopy(report)
                changed[parent][key] = wrong
                replay.recount(changed)
        for field in ("goal_met", "rehearsed", "tokens", "model_ms"):
            with self.subTest(field=field), self.assertRaises(ValueError):
                changed = deepcopy(report)
                metrics = changed["native"]["metrics"]
                metrics[field] = not metrics[field] if field == "goal_met" else metrics[field] + 1
                replay.recount(changed)

    def test_trial_data_is_the_published_snapshot_only(self):
        from aetheros.history import closeout

        with patch.object(closeout, "load", return_value=dict(scope="local", workbench={})):
            with self.assertRaises(ValueError):
                closeout.trial()


class ScoreEndpoint(TestCase):
    setUp = projects.LocalProjects.setUp
    send = projects.LocalProjects.send

    def test_authentication_revocation_and_method(self):
        with patch("aetheros.history.closeout.collect", return_value={"demo": "checked"}) as read:
            self.send(token="bad", suffix="/evidence", status=401)
            self.send({}, suffix="/evidence", status=405)
            self.assertFalse(read.called)
            self.assertEqual(self.send(suffix="/evidence"), {"demo": "checked"})

            def revoke():
                self.queue.credentials.revoke(self.grant.credential_id)
                return {"demo": "checked"}

            read.side_effect = revoke
            self.send(suffix="/evidence", status=401)

    def test_missing_or_inconsistent_archive_returns_no_partial_success(self):
        for error in (FileNotFoundError("details"), ValueError("details"), KeyError("details")):
            with patch("aetheros.history.closeout.collect", side_effect=error):
                reply = self.send(suffix="/evidence", status=503)
                self.assertEqual(reply, {"error": {"code": "evidence_unavailable"}})
