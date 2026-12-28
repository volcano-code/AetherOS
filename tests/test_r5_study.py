"""A failed or missing generation is never silently dropped."""

from unittest import TestCase
from aetheros.history import atomic_study as study


class Population(TestCase):
    def test_registration_binds_to_all_locations_and_local_runtime(self):
        data, batch = study.inputs()
        plan = study.plan()
        self.assertEqual(len(plan["tasks"]), 24)
        self.assertEqual(plan["model"]["arm"], "q8")
        self.assertEqual(list(data["tickets"]), list(batch["records"]))
        self.assertEqual(plan["rounds"], 3)
        self.assertEqual(
            sum(
                batch["records"][k]["audit"]["location"]["choice"] is not None
                for k in plan["tasks"]
            ),
            20,
        )
        with self.assertRaises(ValueError):
            study.verify(dict(plan, rounds=5), {})
        with self.assertRaises(ValueError):
            study.verify(plan, {})
