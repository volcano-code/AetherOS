import asyncio
from dataclasses import replace
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import time
import unittest
from unittest.mock import patch

from aetheros.harness import HarnessSpec
from aetheros.integrations.hermes import (
    HermesExecutionUnknown,
    HermesProtocolError,
    HermesRuntimeError,
    HermesRunRequest,
    HermesRuntimeAdapter,
    HermesRuntimeConfig,
    ModelRoute,
)


FAKE_HERMES = r'''
import time

class AIAgent:
    def __init__(self, **kwargs):
        assert kwargs["enabled_toolsets"] == []
        assert kwargs["disabled_toolsets"] == []
        assert kwargs["skip_memory"] is True
        assert kwargs["skip_context_files"] is True
        assert kwargs["api_key"] == "aetheros-placeholder"
        self.provider = kwargs["provider"]
        self.base_url = kwargs["base_url"]
        self.tools = []
        self.session_id = "fake-hermes-session"
        self.model = kwargs.get("model") or "fake-default-model"
        print("Hermes diagnostic stdout must not corrupt the JSON protocol")

    def run_conversation(self, message, task_id=None):
        print("fake model turn started")
        if message == "__raise__":
            raise RuntimeError("synthetic failure after session creation")
        if message == "__sleep__":
            time.sleep(2)
        return {
            "final_response": "Hermes says: " + message,
            "completed": True,
            "partial": False,
            "api_calls": 1,
            "model": self.model,
            "provider": self.provider,
            "base_url": self.base_url,
            "session_id": self.session_id,
            "failed": False,
            "interrupted": False,
        }

    def close(self):
        print("fake close diagnostic")
'''


class HermesAdapterTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.hermes_root = Path(self.temp.name)
        (self.hermes_root / "run_agent.py").write_text(FAKE_HERMES, encoding="utf-8")
        self.config = HermesRuntimeConfig(
            hermes_root=self.hermes_root,
            python_executable=Path(sys.executable),
            model_routes={
                "approved-default": ModelRoute("fake", "fake-model", "http://127.0.0.1:1234/v1"),
            },
            timeout_seconds=10,
            max_iterations=3,
        )
        self.runtime = HermesRuntimeAdapter(self.config)
        self.harness = HarnessSpec("fake-harness", "Do not use tools.")
        self.request = HermesRunRequest(
            task_id="task-adapter",
            execution_id="execution-adapter",
            user_id="user-adapter",
            goal="test adapter",
            harness=self.harness,
        )

    def tearDown(self):
        self.temp.cleanup()

    def test_subprocess_adapter_correlates_session_and_result(self):
        started = []
        result = asyncio.run(self.runtime.run_task(self.request, on_session_started=started.append))
        self.assertEqual(started, ["fake-hermes-session"])
        self.assertEqual(result.session_id, "fake-hermes-session")
        self.assertEqual(result.final_response, "Hermes says: test adapter")
        self.assertEqual(result.model, "fake-model")
        self.assertEqual(len(result.response_digest), 64)

    def test_worker_error_after_session_is_unknown(self):
        request = HermesRunRequest(
            task_id="task-adapter",
            execution_id="execution-error",
            user_id="user-adapter",
            goal="__raise__",
            harness=self.harness,
        )
        started = []
        with self.assertRaises(HermesExecutionUnknown):
            asyncio.run(self.runtime.run_task(request, on_session_started=started.append))
        self.assertEqual(started, ["fake-hermes-session"])

    def test_configured_virtualenv_interpreter_keeps_its_environment(self):
        virtualenv = self.hermes_root / "runtime-env"
        subprocess.run(
            [sys.executable, "-m", "venv", "--without-pip", str(virtualenv)],
            check=True, capture_output=True, timeout=30,
        )
        executable = virtualenv / "bin" / "python"
        # The facade reports the actual child prefix, not a host configuration
        # field. Resolving the executable symlink makes this test fail.
        source = "import sys\n" + FAKE_HERMES.replace(
            '"Hermes says: " + message', "sys.prefix",
        )
        (self.hermes_root / "run_agent.py").write_text(source, encoding="utf-8")
        runtime = HermesRuntimeAdapter(replace(self.config, python_executable=executable))
        result = asyncio.run(runtime.run_task(self.request))
        self.assertEqual(result.final_response, str(virtualenv))
        self.assertEqual(runtime.config.python_executable, executable)

    def test_unapproved_model_route_is_rejected_before_spawn(self):
        harness = HarnessSpec("other-route", "Prompt.", model_route="unapproved-route")
        request = HermesRunRequest("task", "exec", "user", "goal", harness)
        with self.assertRaisesRegex(Exception, "unapproved model route"):
            asyncio.run(self.runtime.run_task(request))

    def _facade(self, source):
        (self.hermes_root / "run_agent.py").write_text(source, encoding="utf-8")

    def _worker(self, source):
        custom = self.hermes_root / "custom.py"
        custom.write_text("import os, sys, time\n" + source, encoding="utf-8")
        self.runtime.worker_path = custom

    def test_fresh_disposable_homes_and_no_ambient_secrets(self):
        self._facade("import os, json\nfrom pathlib import Path\n" + FAKE_HERMES.replace(
            '"Hermes says: " + message', "json.dumps(dict(os.environ))",
        ).replace(
            'print("fake model turn started")',
            'cfg = json.loads(Path(os.environ["HERMES_HOME"], "config.yaml").read_text())\n'
            '        assert cfg["model"]["base_url"] == self.base_url\n'
            '        assert cfg["model"]["streaming"] is False\n'
            '        assert cfg["agent"]["api_max_retries"] == 1',
        ))
        runtime = HermesRuntimeAdapter(replace(self.config, hermes_home=self.hermes_root))
        private = {
            "HERMES_HOME": "/private/hermes", "PROVIDER_TOKEN": "secret",
            "HTTPS_PROXY": "http://private", "PYTHONPATH": "/private",
        }
        with patch.dict(os.environ, private):
            first, second = (
                json.loads(asyncio.run(runtime.run_task(self.request)).final_response)
                for _ in range(2)
            )
        self.assertNotEqual(first["HOME"], second["HOME"])
        for env in (first, second):
            self.assertTrue({"PROVIDER_TOKEN", "HTTPS_PROXY", "PYTHONPATH"}.isdisjoint(env))
            self.assertEqual(Path(env["HOME"]).parent, self.hermes_root)
            self.assertEqual(Path(env["HERMES_HOME"]).parent, Path(env["HOME"]))
            self.assertFalse(Path(env["HOME"]).exists())

    def test_provider_and_limits_must_be_explicit_and_finite(self):
        with self.assertRaises(ValueError):
            HermesRuntimeConfig(hermes_root=self.hermes_root)
        for route in (
            ("", "model", "http://127.0.0.1:80/v1"),
            ("fake", " ", "http://127.0.0.1:80/v1"),
            ("fake", "model", "https://example.com/v1"),
            ("fake", "model", "http://127.0.0.1:80/v1?token=secret"),
            ("fake", "model", "http://127.0.0.1:65536/v1"),
        ):
            with self.subTest(route=route), self.assertRaises(ValueError):
                ModelRoute(*route)
        for limits in (
            {"timeout_seconds": float("nan")}, {"timeout_seconds": float("inf")},
            {"timeout_seconds": True}, {"max_iterations": False}, {"max_tokens": 0},
        ):
            with self.subTest(limits=limits), self.assertRaises(ValueError):
                replace(self.config, **limits)

    def test_ambient_dotenv_and_oversized_requests_rejected_before_launch(self):
        self.runtime.worker_path = self.hermes_root / "missing"
        with self.assertRaisesRegex(HermesRuntimeError, "request exceeded"):
            asyncio.run(self.runtime.run_task(replace(self.request, goal="测" * 100_000)))
        (self.hermes_root / ".env").touch()
        with self.assertRaisesRegex(HermesRuntimeError, "project .env"):
            asyncio.run(self.runtime.run_task(self.request))

    def test_untrusted_turn_metadata_and_tool_expansion_do_not_succeed(self):
        for before, after in (
            ('self.tools = []', 'self.tools = ["unexpected"]'),
            ('self.model = kwargs.get("model")', 'self.model = "changed"'),
            ('"provider": self.provider', '"provider": "wrong"'),
            ('"session_id": self.session_id', '"session_id": "wrong"'),
            ('"base_url": self.base_url', '"base_url": "wrong"'),
            ('"partial": False', '"partial": True'),
            ('"completed": True', '"completed": False'),
            ('"api_calls": 1', '"api_calls": 4'),
            ('"interrupted": False', '"interrupted": "false"'),
            ('"Hermes says: " + message', '"测" * 24000'),
        ):
            with self.subTest(after=after), self.assertRaises(HermesExecutionUnknown):
                self._facade(FAKE_HERMES.replace(before, after))
                asyncio.run(self.runtime.run_task(self.request))

    def test_close_failure_prevents_success_and_redacts_detail(self):
        self._facade(FAKE_HERMES.replace(
            'print("fake close diagnostic")', 'raise RuntimeError("private body")',
        ))
        started = []
        with self.assertRaises(HermesExecutionUnknown) as failure:
            asyncio.run(self.runtime.run_task(self.request, on_session_started=started.append))
        self.assertEqual(started, ["fake-hermes-session"])
        self.assertNotIn("private body", str(failure.exception))

    def test_stream_limits_stop_unterminated_stdout_and_stderr_floods(self):
        for fd in (1, 2):
            with self.subTest(fd=fd), self.assertRaises(HermesProtocolError):
                self._worker(f"sys.stdin.read()\nwhile True: os.write({fd}, b'x' * 8192)")
                asyncio.run(self.runtime.run_task(self.request))

    def test_duplicate_fields_result_before_session_and_trailing_events_fail(self):
        start = {"type": "session_started", "session_id": "s"}
        result = {
            "type": "result", "session_id": "s", "final_response": "hidden",
            "provider": "fake", "model": "fake-model", "base_url": "http://127.0.0.1:1234/v1",
            "interrupted": False, "failed": False,
        }
        for events in (
            [start, start], [result], [start, result, result],
            [start, result, {"type": "error"}], [start, dict(result, model="forged")],
            ['{"type":"x","type":"session_started","session_id":"s"}', result],
        ):
            with self.subTest(events=events), self.assertRaises(HermesProtocolError):
                lines = [e if isinstance(e, str) else json.dumps(e) for e in events]
                self._worker("sys.stdin.read()\n" + "\n".join(f"print({line!r})" for line in lines))
                asyncio.run(self.runtime.run_task(self.request))

    def test_stalled_stdin_uses_same_deadline_as_turn(self):
        self._worker("time.sleep(10)")
        self.runtime.config = replace(self.config, timeout_seconds=0.2)
        before = time.monotonic()
        with self.assertRaisesRegex(HermesExecutionUnknown, "timed out"):
            asyncio.run(self.runtime.run_task(replace(self.request, goal="x" * 180_000)))
        self.assertLess(time.monotonic() - before, 5)

    def test_background_descendant_invalidates_otherwise_successful_result(self):
        self._facade(FAKE_HERMES.replace(
            'print("fake close diagnostic")',
            'import subprocess, sys\n'
            '        subprocess.Popen([sys.executable, "-c", "import time; time.sleep(10)"],\n'
            '                         stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)',
        ))
        with self.assertRaisesRegex(HermesExecutionUnknown, "process group"):
            asyncio.run(self.runtime.run_task(self.request))

    def test_cancellation_after_group_leader_exit_stops_descendant(self):
        # The inherited protocol pipe stays open until the descendant exits.
        marker = self.hermes_root / "descendant-finished"
        self._worker(
            "sys.stdin.read()\n"
            "if os.fork() == 0:\n"
            "    time.sleep(0.6)\n"
            f"    open({str(marker)!r}, 'w').close()\n"
            "    os._exit(0)\n"
            "print('{\"type\":\"session_started\",\"session_id\":\"s\"}', flush=True)\n"
            "os._exit(0)\n"
        )

        async def cancel():
            started = asyncio.Event()
            task = asyncio.create_task(
                self.runtime.run_task(self.request, on_session_started=lambda _: started.set())
            )
            await asyncio.wait_for(started.wait(), 5)
            await asyncio.sleep(0.1)
            task.cancel()
            with self.assertRaises(asyncio.CancelledError):
                await task

        asyncio.run(cancel())
        time.sleep(0.65)
        self.assertFalse(marker.exists())

    def test_smoke_preserves_venv_and_redacts_failed_response(self):
        virtualenv = self.hermes_root / "runtime-env"
        subprocess.run(
            [sys.executable, "-m", "venv", "--without-pip", str(virtualenv)],
            check=True, capture_output=True, timeout=30,
        )
        self._facade("import sys\n" + FAKE_HERMES.replace(
            'print("fake model turn started")', f"assert sys.prefix == {str(virtualenv)!r}",
        ).replace('"Hermes says: " + message', '"private body"'))
        script = Path(__file__).resolve().parents[1] / "scripts/aetheros_hermes_smoke.py"
        result = subprocess.run(
            [sys.executable, str(script)], capture_output=True, text=True, timeout=10,
            env={
                "AETHEROS_HERMES_ROOT": str(self.hermes_root),
                "AETHEROS_HERMES_PYTHON": str(virtualenv / "bin" / "python"),
                "AETHEROS_HERMES_MODEL": "fake-model",
                "AETHEROS_HERMES_PROVIDER": "fake",
                "AETHEROS_HERMES_BASE_URL": "http://127.0.0.1:1234/v1",
                "AETHEROS_DB": str(self.hermes_root / "smoke.db"),
            },
        )
        self.assertEqual(result.returncode, 1)
        self.assertIn("response_digest:", result.stdout)
        self.assertNotIn("private body", result.stdout + result.stderr)


if __name__ == "__main__":
    unittest.main()
