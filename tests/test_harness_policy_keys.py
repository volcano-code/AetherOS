"""Regression coverage for lossless, immutable Harness policy mappings."""

import unittest

from aetheros.harness.schema import HarnessSpec


POLICY_FIELDS = (
    "tool_policy",
    "memory_policy",
    "subagent_policy",
    "workflow_policy",
)
INVALID_KEYS = (True, 1, None, ("scope", "read"))
VALID_POLICY_DIGEST = "eef3c6afcf27ed7444361f181da96ff56eae0f03dd2757ef223aa7906e29c92b"


def valid_policies():
    return {
        "tool_policy": {
            "0": False,
            "1": True,
            "nested": {"allow": ["read", {"scope": "源码"}]},
        },
        "memory_policy": {"retention": None, "write": False},
        "subagent_policy": {"maximum": 2, "routes": ["review", "research"]},
        "workflow_policy": {
            "limits": {"seconds": 30.5},
            "required": ["review", "tests"],
        },
    }


class HarnessPolicyKeyTests(unittest.TestCase):
    def test_rejects_non_string_keys_in_every_policy(self):
        for field in POLICY_FIELDS:
            for key in INVALID_KEYS:
                with self.subTest(field=field, key=key, key_type=type(key).__name__):
                    with self.assertRaisesRegex(TypeError, "policy keys must be strings"):
                        HarnessSpec("strict", "Preserve policy entries.", **{field: {key: True}})

    def test_rejects_non_string_keys_in_nested_mappings(self):
        for field in POLICY_FIELDS:
            for key in INVALID_KEYS:
                with self.subTest(field=field, key=key, key_type=type(key).__name__):
                    policy = {"rules": {"conditions": {key: True}}}
                    with self.assertRaisesRegex(TypeError, "policy keys must be strings"):
                        HarnessSpec("strict", "Preserve policy entries.", **{field: policy})

    def test_rejects_non_string_keys_inside_nested_lists_and_tuples(self):
        for field in POLICY_FIELDS:
            for key in INVALID_KEYS:
                for container in (list, tuple):
                    with self.subTest(
                        field=field, key=key, key_type=type(key).__name__,
                        container=container.__name__,
                    ):
                        policy = {"rules": container([{"conditions": [{key: True}]}])}
                        with self.assertRaisesRegex(TypeError, "policy keys must be strings"):
                            HarnessSpec("strict", "Preserve policy entries.", **{field: policy})

    def test_rejects_colliding_keys_in_either_insertion_order(self):
        for field in POLICY_FIELDS:
            for entries in (
                [(1, {"allow": True}), ("1", {"allow": False})],
                [("1", {"allow": False}), (1, {"allow": True})],
            ):
                for nested in (False, True):
                    with self.subTest(field=field, entries=entries, nested=nested):
                        mapping = dict(entries)
                        policy = {"rules": [mapping]} if nested else mapping
                        with self.assertRaisesRegex(TypeError, "policy keys must be strings"):
                            HarnessSpec("strict", "Preserve policy entries.", **{field: policy})

    def test_valid_string_key_policies_keep_their_existing_digest(self):
        policies = valid_policies()
        spec = HarnessSpec(
            "strict-policy-keys",
            "Preserve every approved policy entry.",
            skill_refs=("bounded-review",),
            **policies,
        )
        for field in POLICY_FIELDS:
            with self.subTest(field=field):
                self.assertEqual(spec.to_dict()[field], policies[field])
        # Captured from the valid policy before the non-string-key fix.
        self.assertEqual(spec.digest, VALID_POLICY_DIGEST)

        reordered = {
            field: dict(reversed(tuple(policy.items())))
            for field, policy in policies.items()
        }
        equivalent = HarnessSpec(
            "strict-policy-keys",
            "Preserve every approved policy entry.",
            skill_refs=("bounded-review",),
            **reordered,
        )
        self.assertEqual(equivalent.to_dict(), spec.to_dict())
        self.assertEqual(equivalent.digest, VALID_POLICY_DIGEST)

    def test_string_keys_that_resemble_other_types_remain_distinct(self):
        policy = {"True": "bool", "1": "int", "None": "null", "('scope', 'read')": "tuple"}
        for field in POLICY_FIELDS:
            with self.subTest(field=field):
                spec = HarnessSpec("strict", "Preserve policy entries.", **{field: policy})
                self.assertEqual(spec.to_dict()[field], policy)

    def test_mutating_input_or_export_does_not_change_the_frozen_policy(self):
        for field in POLICY_FIELDS:
            with self.subTest(field=field):
                policy = {"rules": [{"allow": True}], "labels": ["read"]}
                spec = HarnessSpec("strict", "Preserve policy entries.", **{field: policy})
                before = spec.to_dict()
                digest = spec.digest

                policy["rules"][0]["allow"] = False
                policy["rules"].append({1: "introduced after construction"})
                policy["labels"].append("write")
                policy[None] = "introduced after construction"
                exported = spec.to_dict()
                exported[field]["rules"][0]["allow"] = False
                exported[field]["rules"].append({"allow": False})

                self.assertEqual(spec.to_dict(), before)
                self.assertEqual(spec.digest, digest)

    def test_every_policy_is_deeply_immutable(self):
        for field in POLICY_FIELDS:
            with self.subTest(field=field):
                spec = HarnessSpec(
                    "strict", "Preserve policy entries.",
                    **{field: {"rules": [{"allow": True}]}},
                )
                frozen = getattr(spec, field)
                with self.assertRaises(TypeError):
                    frozen["rules"] = ()
                with self.assertRaises(TypeError):
                    frozen["rules"][0]["allow"] = False
                with self.assertRaises(TypeError):
                    frozen["rules"][0] = {"allow": False}
                with self.assertRaises(AttributeError):
                    frozen["rules"].append({"allow": False})


if __name__ == "__main__":
    unittest.main()
