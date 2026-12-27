"""Deployment evidence is spend-free and closed when a manifest, condition or layer is absent."""

from copy import deepcopy
from hashlib import sha256
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from aetheros.history.fourteen_model import Profile
from aetheros.history.eleven_model import manifest


def layer(tmp, name="qwen2.5-coder:14b"):
    def blob(data, kind):
        digest = sha256(data).hexdigest()
        file = tmp / "blobs" / ("sha256-" + digest)
        file.parent.mkdir(exist_ok=True)
        file.write_bytes(data)
        return dict(size=len(data), mediaType=kind, digest="sha256:" + digest)

    data = dict(
        schemaVersion=2,
        mediaType="application/vnd.docker.distribution.manifest.v2+json",
        config=blob(b"{}", "application/vnd.docker.container.image.v1+json"),
        layers=[blob(b"fake weights", "application/vnd.ollama.image.model")],
    )
    body = json.dumps(data).encode()
    path = tmp / manifest(name)
    path.parent.mkdir(exist_ok=True, parents=True)
    path.write_bytes(body)
    return Profile("coder", name, sha256(body).hexdigest()), data["layers"][0]["digest"]


class ModelGate(unittest.TestCase):
    def setUp(self):
        from aetheros.history import model_gate

        self.g = model_gate
        self.root = Path(self.enterContext(TemporaryDirectory()))

    def test_complete_digest_changes_even_if_size_is_equal(self):
        p, pin = layer(self.root)
        receipt = self.g.layers(self.root, p)
        self.assertEqual(self.g.check_layers(receipt, p), 14)
        path = self.root / "blobs" / pin.replace(":", "-")
        path.write_bytes(b"fake weightz")
        with self.assertRaises(ValueError):
            self.g.layers(self.root, p)
        for change in (
            lambda r: r["digests"].pop(),
            lambda r: r.update(manifest="{}"),
            lambda r: r["digests"][0].update(size=1),
        ):
            wrong = deepcopy(receipt)
            change(wrong)
            with self.assertRaises(ValueError):
                self.g.check_layers(wrong, p)

    def test_inventory_is_not_readiness(self):
        p, _ = layer(self.root)
        self.assertEqual(self.g.coder({p.name: p.pin}), [p.name])
        self.assertFalse(self.g.coder({"qwen3:8b": "1" * 64, "vision-coder:latest": "2" * 64}))
        with self.assertRaises(ValueError):
            self.g.verify_ready(dict(profile={"name": p.name}), p)

    def test_prioritize_solved_then_retain_prior_then_usage(self):
        rows = self.g.development()
        self.assertEqual(rows["winner"], "agent")
        self.assertEqual(rows["table"]["agent"]["independent"], 10)
        self.assertEqual(rows["table"]["rules"]["independent"], 1)
        self.assertEqual(rows["table"]["agent"]["lost"], [])
        self.assertEqual(rows["table"]["original"]["model"], 2)
        self.assertEqual(rows["table"]["original"]["rules"], 1)
        table = deepcopy(rows["table"])
        table["agent"].update(independent=5, lost=["E04"], total_tokens=1)
        self.assertEqual(self.g.select(table), "guided")
        table["agent"]["lost"] = []
        self.assertEqual(self.g.select(table), "agent")

    def test_recompute_public_lock_and_refuse_tag_only_or_hardware_drift(self):
        r = self.g.load(self.g.EV / "readiness.json")
        d = self.g.load(self.g.EV / "decision.json")
        self.assertEqual(self.g.lock(r), d)
        self.assertEqual(
            d["coder"], dict(status="not_run", reason="no_local_coder_weights", independent=None)
        )
        self.assertEqual(d["primary"], "agent")
        self.assertNotIn("/home/", json.dumps(r))
        for mutate in (
            lambda v: v.update(network="external"),
            lambda v: v["tags"].update({"qwen3-coder:30b": "b" * 64}),
            lambda v: v["readiness"]["session"].update(removed=False),
            lambda v: v["readiness"]["turn"].update(version="other"),
            lambda v: v["hardware"].update(container_limit=1),
        ):
            row = deepcopy(r)
            mutate(row)
            with self.assertRaises(ValueError):
                self.g.verify(row)

    def test_blind_registration_cannot_change_public_pool_or_call_budget(self):
        decision = self.g.load(self.g.EV / "decision.json")
        base = dict(
            decision["limits"],
            scope="blind",
            primary="agent",
            target=24,
            arms=decision["arms"],
            public=decision["reserve"],
        )
        self.g.verify_prospective(base, decision)
        for k, v in (
            ("requests", 5),
            ("target", 23),
            ("public", "a" * 64),
            ("primary", "rules"),
            ("limits", {}),
            ("options", {}),
            ("sources", {}),
        ):
            with self.assertRaises(ValueError):
                self.g.verify_prospective(dict(base, **{k: v}), decision)
