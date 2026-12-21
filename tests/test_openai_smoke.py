"""Exercise OpenAI selection with a temporary fake key and offline transports."""

from argparse import Namespace
import asyncio
import hashlib
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import AsyncMock, patch

from aetheros.integrations.hermes.completion import AdmissionError, ProposalBudget
from aetheros.tasks.openai_smoke import OpenAICompletion, OpenAIProvider
from scripts import aetheros_live_model_smoke as smoke
from scripts.aetheros_model_probe import AFTER, context_for


class OpenAISmokeTests(unittest.TestCase):
    def setUp(self):
        root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.args = Namespace(
            provider="openai", key_file=root / "openai.local.toml",
            allow_one_paid_request=True, authorized_commit="a" * 40,
            ledger=root / "attempt.sqlite", image_id="sha256:" + "b" * 64,
            max_estimated_micro_usd=3280,
        )
        self.enterContext(patch.object(smoke.os, "environ", {
            smoke.KEY_NAME: "legacy", "OPENAI_API_KEY": "unused",
        }))
        self.enterContext(patch.object(
            smoke.subprocess, "check_output",
            side_effect=lambda cmd, **kw: "a" * 40 if "rev-parse" in cmd else b"",
        ))
        self.send = self.enterContext(patch.object(smoke, "_one_post"))

    def test_mismatch_stops_before_key_access_and_never_uses_environment(self):
        with patch.object(smoke, "_read_key") as read:
            default_args = Namespace(**{k: v for k, v in vars(self.args).items()
                                        if k not in ("key_file", "provider")})
            self.assertEqual(smoke.run(default_args)["reason"], "provider_key_file_mismatch")
            for service, path in (
                ("openai", None), ("openai", Path("deepseek.local.toml")),
                ("deepseek", self.args.key_file), ("unknown", self.args.key_file),
            ):
                args = Namespace(**{**vars(self.args), "provider": service, "key_file": path})
                self.assertEqual(smoke.run(args)["reason"], "provider_key_file_mismatch")
            read.assert_not_called()
        self.assertEqual(smoke.run(self.args)["reason"], "local_key_unavailable")
        self.send.assert_not_called()
        self.assertFalse(self.args.ledger.exists())

    def test_fixed_url_and_no_redirect(self):
        with patch.object(smoke, "HTTPSConnection") as connect:
            client = connect.return_value
            client.getresponse.return_value.status = 307
            with self.assertRaises(RuntimeError):
                smoke._post(b"{}", "fixture", service="openai")
            connect.assert_called_once_with("api.openai.com", timeout=20)
            client.request.assert_called_once_with(
                "POST", "/v1/chat/completions", b"{}",
                {"Content-Type": "application/json", "Authorization": "Bearer fixture"},
            )
            client.close.assert_called_once()

    def test_price_reservation_is_checked_before_transport(self):
        send = AsyncMock()
        provider = OpenAIProvider(send)
        with self.assertRaisesRegex(AdmissionError, "price_budget"):
            OpenAICompletion(provider, ProposalBudget(max_estimated_micro_usd=3279),
                             context_for("fixture"), "JSON")
        send.assert_not_called()

    def test_wrong_model_and_provider_errors_consume_attempt_without_echoing_details(self):
        for failure, code in ((RuntimeError("private-error"), "provider_failure"),
                              (b'{"model":"another"}', "model_mismatch")):
            send = AsyncMock(side_effect=[failure])
            broker = OpenAICompletion(OpenAIProvider(send), ProposalBudget(), context_for("fixture"), "JSON")
            event = {"type": "completion_request", "model": broker.bridge_model,
                     "prompt_sha256": broker.prompt_sha256}
            with self.assertRaisesRegex(AdmissionError, "unapproved_request"):
                asyncio.run(broker.exchange({**event, "model": broker.model}))
            send.assert_not_called()
            with self.assertRaisesRegex(AdmissionError, f"^{code}$"):
                asyncio.run(broker.exchange(event))
            with self.assertRaisesRegex(AdmissionError, "unapproved_request"):
                asyncio.run(broker.exchange(event))
            send.assert_awaited_once()
            self.assertNotIn("private-error", json.dumps(broker.metrics()))

    def attempt(self, transform):
        secret = "offline-fixture-only"
        self.args.key_file.write_text(f'api_key = "{secret}"')
        self.args.key_file.chmod(0o600)

        async def turn(request, broker, evidence):
            result = await broker.exchange({
                "type": "completion_request", "model": request["model"],
                "prompt_sha256": hashlib.sha256(request["goal"].encode()).hexdigest(),
            })
            self.assertEqual(result["model"], "aetheros-openai-smoke-v1")
            evidence.update(requests=1, termination_confirmed=True, cleanup_confirmed=True)

        async def reply(body, **kwargs):
            data = json.loads(body)
            goal = json.loads(data["messages"][-1]["content"])
            edit = {**goal["reply"], "replacement": AFTER, "explanation": "Use addition."}
            return json.dumps({
                "model": data["model"],
                "choices": [{"finish_reason": "stop", "message": {
                    "role": "assistant", "content": json.dumps(transform(edit)),
                }}],
                "usage": {"prompt_tokens": 100, "completion_tokens": 50, "total_tokens": 150},
            }).encode()

        self.send.side_effect = reply
        with patch.object(smoke, "DockerProposalRuntime") as runtime:
            runtime.return_value.image_id = self.args.image_id
            runtime.return_value.run = turn
            report = smoke.run(self.args)
            self.assertEqual(smoke.run(self.args)["reason"], "existing_attempt")
        self.send.assert_awaited_once()
        self.assertEqual(self.send.await_args.kwargs, {"key": secret, "service": "openai"})
        body, = self.send.await_args.args
        data = json.loads(body)
        self.assertEqual(data["model"], "gpt-5.4-nano-2026-03-17")
        self.assertEqual(data["max_completion_tokens"], 1024)
        fmt = data["response_format"]
        self.assertEqual(fmt["type"], "json_schema")
        self.assertIs(fmt["json_schema"]["strict"], True)
        schema = fmt["json_schema"]["schema"]
        self.assertIs(schema["additionalProperties"], False)
        expected = json.loads(data["messages"][-1]["content"])["reply"]
        self.assertEqual(set(schema["required"]), set(expected))
        self.assertEqual(set(schema["properties"]), set(expected))
        for name in ("context_digest", "version", "path"):
            self.assertEqual(schema["properties"][name]["enum"], [expected[name]])
        self.assertEqual(schema["properties"]["version"]["type"], "integer")
        self.assertIs(data["store"], False)
        self.assertNotIn("thinking", data)
        self.assertNotIn("max_tokens", data)
        self.assertEqual(report["endpoint"], "https://api.openai.com/v1/chat/completions")
        self.assertEqual(report["estimated_micro_usd"], 83)
        self.assertEqual(report["route"], "openai-gpt-5.4-nano-v1")
        self.assertEqual(report["bridge_model"], "aetheros-openai-smoke-v1")
        self.assertEqual(report["model"], data["model"])
        self.assertNotIn(secret.encode(), body + self.args.ledger.read_bytes())
        self.assertNotIn(secret, json.dumps(report))
        return report

    def test_private_key_single_attempt_and_sanitized_evidence(self):
        self.assertEqual(self.attempt(lambda edit: edit)["status"], "accepted")

    def test_wrapped_reply_is_still_rejected_without_retry(self):
        result = self.attempt(lambda edit: {"reply": edit})
        self.assertEqual((result["status"], result["reason"]), ("rejected", "invalid_schema"))
        self.assertIsNone(result["candidate_digest"])

    def test_wrong_binding_is_never_corrected_by_the_host(self):
        result = self.attempt(lambda edit: dict(edit, context_digest="0" * 64))
        self.assertEqual((result["status"], result["reason"]), ("rejected", "context_mismatch"))
