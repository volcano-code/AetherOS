"""Pre-registration, not a mutable selection of successful slots."""

from copy import deepcopy
from unittest import TestCase


class Protocol(TestCase):
    def test_dev_is_the_disclosed_cohort_and_has_no_target_or_private_rows(self):
        from aetheros.history import study_protocol as q

        data = q.development()
        self.assertEqual(list(data["tickets"]), [f"E{i:02d}" for i in range(1, 13)])
        self.assertEqual(sum(len(t["inputs"]) for t in data["tickets"].values()), 33)
        for t in data["tickets"].values():
            self.assertEqual(
                set(t), {"repo", "parent", "issue", "inputs", "actual", "expected", "adapter"}
            )
        plan = q.register(data)
        self.assertEqual(plan["arms"], ["pure", "rules", "original", "guided", "agent"])
        self.assertEqual(plan["requests"], 4)
        self.assertEqual(plan["limits"]["executions"], 6)
        self.assertEqual(plan["primary"], "agent")
        q.validate(data, plan)
        for key in ("limits", "sources", "profile", "primary", "shard_size"):
            altered = deepcopy(plan)
            altered[key] = None
            with self.subTest(key=key), self.assertRaises(ValueError):
                q.validate(data, altered)
        for key in ("hidden", "issue", "parent", "expected"):
            altered = deepcopy(data)
            altered["tickets"]["E03"][key] = "different"
            with self.subTest(key=key), self.assertRaises(ValueError):
                q.validate(altered, plan)

    def test_blind_input_must_be_distinct_bound_and_complete(self):
        from aetheros.history import study_protocol as q

        data = q.development()
        data.update(scope="blind", commitment="c" * 64)
        row = data["tickets"]["E01"]
        data["tickets"] = dict(F01=row)
        with self.assertRaises(ValueError):
            q.register(data)
        sample = dict(
            row,
            parent="b" * 40,
            issue="Synthetic sorting error",
            inputs=[[1], [2], [3]],
            actual=[["value", 0]] * 3,
            expected=[["value", 1]] * 3,
        )
        data["tickets"] = dict(F01=sample)
        plan = q.register(data)
        self.assertEqual(plan["arms"], ["pure", "rules", "agent"])
        self.assertEqual(plan["target"], 24)
        self.assertEqual(plan["tasks"], ["F01"])
        for bad in (
            dict(sample, hidden=[]),
            dict(sample, inputs=[[1]] * 3),
            dict(sample, repo="/tmp/data"),
            dict(sample, actual=sample["expected"]),
        ):
            with self.assertRaises(ValueError):
                q.register(dict(data, tickets=dict(F01=bad)))
        with self.assertRaises(ValueError):
            q.register(dict(data, tickets=dict(F01=sample, F02=sample)))
