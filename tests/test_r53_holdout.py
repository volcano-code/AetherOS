"""Independent task registration. Neither the model nor the locator sees reference labels."""

from copy import deepcopy
from unittest import TestCase
from unittest.mock import patch
from aetheros.history import causal_holdout as hold


class Holdout(TestCase):
    def setUp(self):
        data = hold.study.st.public("primary")
        self.old = [data, hold.study.st.public("extension")]
        template = next(iter(data["tickets"].values()))
        self.tickets = {
            f"F{n:02d}": dict(template, issue=f"issue {n}", parent=f"{n:040x}", repo=f"test{n % 3}")
            for n in range(1, 11)
        }
        self.data = dict(scope="blind", tickets=self.tickets, commitment="0" * 64)

    def test_only_public_inputs_and_fixed_policy_during_registration(self):
        opened = []

        def read(path):
            opened.append(path.name)
            if path.name == "policy.json":
                return hold.study.st.read(path)
            if path.name not in ("public.json", "policy.json"):
                raise AssertionError("unexpected answer read")
            return self.old[0] if path.parent.name == "blind" else self.old[1]

        with patch.object(hold, "read", side_effect=read):
            plan = hold.register(self.data)
        self.assertEqual(plan["tasks"], list(self.tickets))
        self.assertEqual(plan["order"]["F01"], ["rules", "ordered", "guided"])
        self.assertEqual(plan["order"]["F02"], ["rules", "guided", "ordered"])
        self.assertEqual(plan["policy"], hold.fingerprint(hold.policy()))

    def test_population_guards_both_retrospective_cohorts_and_hidden_material(self):
        for mutate in [
            lambda d: d.pop("F10"),
            lambda d: d["F01"].update(fixed="secret"),
            lambda d: d["F01"].update(parent=self.old[0]["tickets"]["F01"]["parent"]),
            lambda d: d["F01"].update(issue=self.old[1]["tickets"]["F01"]["issue"]),
            lambda d: d["F02"].update(parent=d["F01"]["parent"]),
            lambda d: [t.update(repo="one") for t in d.values()],
        ]:
            copy = deepcopy(self.data)
            mutate(copy["tickets"])
            with self.assertRaises(ValueError):
                hold.register(copy)

    def test_change_identity_checked_even_when_issue_is_reworded(self):
        answer = hold.read(hold.study.prior.EV / "extension/controls.json")
        original = deepcopy(answer["tasks"]["F02"])
        for field in ("parent", "fixed", "symbol", "change_sha256", "title", "issues"):
            row = dict(
                repo=original["repo"],
                title="new unrelated assignment",
                issues=[],
                parent="b" * 40,
                fixed="c" * 40,
                symbol="different_name_here",
                change_sha256="d" * 64,
            )
            row[field] = original[field]
            if original[field]:
                with self.assertRaisesRegex(ValueError, "overlap"):
                    hold.disjoint({"tasks": {"F01": row}})

    def test_no_match_or_uneditable_hit_never_spends_model_budget(self):
        self.assertIsNone(hold.chosen(dict(choice=None, probes=[])))
        self.assertIsNone(
            hold.hit(dict(location=dict(choice=0, probes=[dict(matched=True)]), editable=False))
        )
        for point in (dict(choice=1, probes=[]), dict(choice=0, probes=[dict(matched=False)])):
            with self.assertRaises(ValueError):
                hold.chosen(point)

    def test_require_bounded_public_probe_and_unchanged_order(self):
        hit = dict(matched=True)
        self.assertEqual(hold.chosen(dict(choice=0, probes=[hit])), hit)
        with self.assertRaises(ValueError):
            hold.chosen(dict(choice=0, probes=[hit] * (hold.prior.autopilot.MAX_PROBES + 1)))
