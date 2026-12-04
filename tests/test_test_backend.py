"""Docker control-plane contracts; real containment is exercised by cloud CI."""

import json
from dataclasses import FrozenInstanceError, replace
import os
from pathlib import Path
import sys
import tempfile
import time
import unittest
from unittest.mock import patch
from uuid import uuid4

from aetheros.testing.backend import (
    BackendUnavailable, DockerTestBackend, TestBackendResult, TestLimits,
    TEST_ARGV, _CONTAINER_CMD, _ProcessResult,
)


IMAGE = "sha256:" + "a" * 64
CONTAINER = "b" * 64


class DockerPeer:
    """Simulated daemon protocol, not evidence of Linux container isolation."""

    def __init__(self, backend, *, exit_code=0, timed_out=False, output_limit=False):
        self.backend = backend
        self.exit_code = exit_code
        self.timed_out = timed_out
        self.output_limit = output_limit
        self.calls = []
        self.item = None
        self.existing = False
        self.info = {
            "OSType": "linux", "CgroupVersion": "2", "MemoryLimit": True,
            "SwapLimit": True, "CpuCfsQuota": True, "PidsLimit": True,
            "SecurityOptions": ["name=seccomp,profile=builtin", "name=cgroupns"],
        }
        self.image = {
            "Id": IMAGE, "Os": "linux", "Config": {
                "Volumes": None, "Env": ["PATH=/untrusted", "LD_PRELOAD=/image/lib.so", "SECRET=image-value"],
            },
        }
        self.mutate = None
        self.fail_create_ack = False
        self.fail_remove = False
        self.fail_inspect_after_start = False
        self.fail_start_ack = False
        self.still_running = False
        self.started = False

    @staticmethod
    def response(data=b"", *, code=0, timed_out=False, output_limit=False):
        if not isinstance(data, bytes):
            data = json.dumps(data).encode("utf-8")
        return _ProcessResult(code, data, b"", timed_out, output_limit)

    @staticmethod
    def terminal(code):
        return {
            "Status": "exited", "Running": False, "Paused": False,
            "Restarting": False, "Dead": False, "Pid": 0, "ExitCode": code,
            "OOMKilled": False, "StartedAt": "2026-12-04T00:00:00Z",
            "FinishedAt": "2026-12-04T00:00:01Z", "Error": "",
        }

    def create(self, args):
        def value(flag):
            return args[args.index(flag) + 1]

        def values(flag):
            return [args[index + 1] for index, part in enumerate(args) if part == flag]

        root = value("--mount").split("source=", 1)[1].split(",target=", 1)[0]
        image_index = args.index(IMAGE)
        limits = self.backend.limits
        self.item = {
            "Id": CONTAINER, "Name": "/" + value("--name"), "Image": IMAGE,
            "Config": {
                "User": "65534:65534", "WorkingDir": "/workspace",
                "Entrypoint": ["/usr/bin/env"], "Cmd": args[image_index + 1:],
                "Env": values("--env"), "Healthcheck": {"Test": ["NONE"]},
                "Volumes": None, "Tty": False, "OpenStdin": False,
                "Labels": dict(label.split("=", 1) for label in values("--label")),
            },
            "HostConfig": {
                "NetworkMode": "none", "ReadonlyRootfs": True, "Privileged": False,
                "CapDrop": ["ALL"], "CapAdd": None, "SecurityOpt": ["no-new-privileges=true"],
                "Memory": limits.memory_bytes, "MemorySwap": limits.memory_bytes,
                "NanoCpus": int(limits.cpus * 1_000_000_000), "PidsLimit": limits.pids,
                "Init": True, "IpcMode": "none", "PidMode": "", "UTSMode": "",
                "CgroupnsMode": "private", "RestartPolicy": {"Name": "no"},
                "LogConfig": {"Type": "none"}, "AutoRemove": False,
                "Tmpfs": {"/tmp": f"rw,noexec,nosuid,nodev,size={limits.tmpfs_bytes},mode=1777"},
                "Ulimits": [{"Name": "nofile", "Soft": 256, "Hard": 256}, {"Name": "core", "Soft": 0, "Hard": 0}],
                "Mounts": [{
                    "Type": "bind", "Source": root, "Target": "/workspace", "ReadOnly": True,
                    "BindOptions": {"NonRecursive": True},
                }],
            },
            "Mounts": [{
                "Type": "bind", "Source": root, "Destination": "/workspace", "RW": False,
                "Propagation": "rprivate",
            }],
            "State": {"Status": "created"},
        }
        if self.mutate:
            self.mutate(self.item)

    def __call__(self, args, directory, *, timeout, output_bytes):
        self.calls.append((tuple(args), timeout, output_bytes))
        if args[0] == "info":
            return self.response(self.info)
        if args[:2] == ["image", "inspect"]:
            return self.response([self.image])
        if args[:2] == ["container", "ls"]:
            return self.response((CONTAINER + "\n").encode() if self.existing or self.item else b"")
        if args[:2] == ["container", "create"]:
            self.create(args)
            return self.response((CONTAINER + "\n").encode(), code=1 if self.fail_create_ack else 0)
        if args[:2] == ["container", "inspect"]:
            if self.item is None or (self.started and self.fail_inspect_after_start):
                return self.response(code=1)
            return self.response([self.item])
        if args[:2] == ["container", "start"]:
            self.started = True
            self.item["State"] = (
                {"Status": "running", "Running": True}
                if self.timed_out or self.output_limit or self.still_running
                else self.terminal(self.exit_code)
            )
            return _ProcessResult(
                125 if self.fail_start_ack else self.exit_code,
                b"test output\n", b"test diagnostics\n", self.timed_out, self.output_limit,
            )
        if args[:2] == ["container", "kill"]:
            if not self.still_running:
                self.item["State"] = self.terminal(137)
            return self.response((CONTAINER + "\n").encode())
        if args[:2] == ["container", "wait"]:
            if self.still_running:
                return self.response(code=1, timed_out=True)
            return self.response(str(self.item["State"]["ExitCode"]).encode())
        if args[:2] == ["container", "rm"]:
            if self.fail_remove:
                return self.response(code=1)
            self.item = None
            return self.response((CONTAINER + "\n").encode())
        raise AssertionError("unexpected Docker command: " + repr(args))


class DockerBackendTests(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        self.root = Path(self.temporary.name)
        self.tree = self.root / "tree"
        self.tree.mkdir()
        self.backend = DockerTestBackend(IMAGE)
        self.run_id = str(uuid4())

    def tearDown(self):
        self.temporary.cleanup()

    def execute(self, peer):
        with patch.object(self.backend, "_host_preflight"), patch.object(self.backend, "_process", side_effect=peer):
            return self.backend.run(run_id=self.run_id, snapshot_root=self.tree)

    def test_image_command_and_local_endpoint_admission(self):
        for image in ("python:3.13", "python@sha256:" + "a" * 64, "sha256:" + "A" * 64, "", 1):
            with self.subTest(image=image), self.assertRaises(ValueError):
                DockerTestBackend(image)
        for kwargs in (
            {"command_id": "shell"}, {"socket_path": "tcp://host:2375"},
            {"docker_path": "./docker"}, {"socket_path": "/tmp/../sock"},
        ):
            with self.subTest(kwargs=kwargs), self.assertRaises(ValueError):
                DockerTestBackend(IMAGE, **kwargs)
        with self.assertRaises(TypeError):
            DockerTestBackend(IMAGE, limits={})

    def test_non_linux_host_is_rejected_before_socket_or_daemon_access(self):
        for platform in ("darwin", "win32", "freebsd14"):
            with self.subTest(platform=platform), patch("aetheros.testing.backend.sys.platform", platform):
                with self.assertRaises(BackendUnavailable):
                    self.backend._host_preflight(self.tree)

    def test_resource_bounds_reject_bool_nonfinite_and_unbounded_values(self):
        for kwargs in (
            {"timeout_seconds": True}, {"timeout_seconds": float("nan")},
            {"timeout_seconds": 301}, {"output_bytes": -1}, {"output_bytes": 1024 * 1024 + 1},
            {"memory_bytes": 0}, {"pids": 10000}, {"cpus": float("inf")},
            {"tmpfs_bytes": True}, {"cpus": 0},
        ):
            with self.subTest(kwargs=kwargs), self.assertRaises(ValueError):
                TestLimits(**kwargs)

    def test_descriptor_changes_with_runtime_command_and_bounds(self):
        descriptor = self.backend.descriptor
        self.assertEqual(descriptor["argv"], list(TEST_ARGV))
        self.assertEqual(descriptor["network"], "none")
        self.assertEqual(descriptor["wall_time_supervision"], "host-process")
        changed = DockerTestBackend(IMAGE, limits=TestLimits(timeout_seconds=2))
        self.assertNotEqual(changed.digest, self.backend.digest)
        descriptor["limits"]["memory_bytes"] = 0
        self.assertEqual(self.backend.limits.memory_bytes, 256 * 1024 * 1024)

    def test_admitted_policy_cannot_be_replaced_on_a_backend_instance(self):
        digest = self.backend.digest
        replacements = {
            "image_id": "sha256:" + "c" * 64,
            "command_id": "other",
            "limits": TestLimits(timeout_seconds=2),
            "docker_path": Path("/tmp/another-docker"),
            "socket_path": Path("/tmp/another.sock"),
            "_config": replace(self.backend._config, limits=TestLimits(timeout_seconds=2)),
        }
        for key, value in replacements.items():
            with self.subTest(key=key), self.assertRaises(AttributeError):
                setattr(self.backend, key, value)
        with self.assertRaises(FrozenInstanceError):
            self.backend.limits.timeout_seconds = 2
        with self.assertRaises(FrozenInstanceError):
            self.backend._config.image_id = "sha256:" + "c" * 64
        self.assertEqual(self.backend.digest, digest)

    def test_success_requires_correlated_terminal_state_and_confirmed_cleanup(self):
        peer = DockerPeer(self.backend)
        result = self.execute(peer)
        self.assertEqual(result.status, "passed")
        self.assertEqual(result.exit_code, 0)
        self.assertEqual(result.run_id, self.run_id)
        self.assertEqual(result.backend_digest, self.backend.digest)
        self.assertTrue(result.termination_confirmed and result.cleanup_confirmed)
        self.assertEqual(TestBackendResult.from_dict(result.to_dict()), result)
        self.assertEqual(sum(call[0][:2] == ("container", "start") for call in peer.calls), 1)
        self.assertIsNone(peer.item)

    def test_create_command_has_only_admitted_mount_profile_and_empty_image_environment(self):
        peer = DockerPeer(self.backend)
        self.execute(peer)
        command = next(args for args, _, _ in peer.calls if args[:2] == ("container", "create"))
        self.assertIn("--pull=never", command)
        self.assertIn("--no-healthcheck", command)
        self.assertNotIn("--privileged", command)
        self.assertNotIn("--rm", command)
        self.assertEqual(command.count("--mount"), 1)
        self.assertIn(f"type=bind,source={self.tree},target=/workspace,readonly,bind-recursive=disabled", command)
        for entry in ("PATH=", "LD_PRELOAD=", "SECRET="):
            self.assertIn(entry, command)
        self.assertNotIn("SECRET=image-value", command)
        self.assertEqual(command[-len(_CONTAINER_CMD):], _CONTAINER_CMD)
        self.assertEqual(command[command.index("--log-driver") + 1], "none")

    def test_nonzero_exit_is_confirmed_failure(self):
        result = self.execute(DockerPeer(self.backend, exit_code=7))
        self.assertEqual((result.status, result.exit_code), ("failed", 7))
        self.assertTrue(result.cleanup_confirmed)

    def test_timeout_kills_container_and_requires_terminal_inspection(self):
        peer = DockerPeer(self.backend, timed_out=True)
        result = self.execute(peer)
        self.assertEqual((result.status, result.exit_code), ("timed_out", 137))
        self.assertTrue(result.cleanup_confirmed and result.termination_confirmed)
        self.assertTrue(any(args[:2] == ("container", "kill") for args, _, _ in peer.calls))

    def test_output_limit_kills_container_without_test_retry(self):
        peer = DockerPeer(self.backend, output_limit=True)
        result = self.execute(peer)
        self.assertEqual(result.status, "output_limit")
        self.assertEqual(sum(args[:2] == ("container", "start") for args, _, _ in peer.calls), 1)
        self.assertTrue(result.cleanup_confirmed)

    def test_cleanup_failure_downgrades_zero_exit_to_unknown(self):
        peer = DockerPeer(self.backend)
        peer.fail_remove = True
        result = self.execute(peer)
        self.assertEqual((result.status, result.reason_code), ("unknown", "cleanup_unconfirmed"))
        self.assertEqual(result.exit_code, 0)
        self.assertTrue(result.termination_confirmed)
        self.assertFalse(result.cleanup_confirmed)

    def test_lost_start_acknowledgement_is_unknown_even_with_clean_exit(self):
        peer = DockerPeer(self.backend)
        peer.fail_start_ack = True
        result = self.execute(peer)
        self.assertEqual((result.status, result.reason_code), ("unknown", "start_unconfirmed"))
        self.assertTrue(result.cleanup_confirmed)

    def test_lost_create_acknowledgement_only_cleans_exact_owned_attempt(self):
        peer = DockerPeer(self.backend)
        peer.fail_create_ack = True
        result = self.execute(peer)
        self.assertEqual(result.status, "unknown")
        self.assertTrue(result.cleanup_confirmed)
        self.assertFalse(peer.started)
        self.assertFalse(result.termination_confirmed)

    def test_inconclusive_daemon_state_cannot_claim_failure_or_success(self):
        for timeout in (False, True):
            with self.subTest(timeout=timeout):
                peer = DockerPeer(self.backend, timed_out=timeout)
                peer.still_running = True
                result = self.execute(peer)
                self.assertEqual(result.status, "unknown")
                self.assertFalse(result.termination_confirmed)
                self.assertTrue(result.cleanup_confirmed)

    def test_inspect_failure_retains_identity_for_operator_followup(self):
        peer = DockerPeer(self.backend)
        peer.fail_inspect_after_start = True
        result = self.execute(peer)
        self.assertEqual(result.status, "unknown")
        self.assertEqual(result.container_id, CONTAINER)
        self.assertEqual(result.container_name, "aetheros-test-" + self.run_id)
        self.assertFalse(result.cleanup_confirmed)

    def test_existing_name_is_never_adopted_restarted_or_removed(self):
        peer = DockerPeer(self.backend)
        peer.existing = True
        with self.assertRaises(BackendUnavailable):
            self.execute(peer)
        self.assertFalse(any(args[:2] in (("container", "start"), ("container", "rm"), ("container", "create")) for args, _, _ in peer.calls))

    def test_racing_foreign_attempt_is_not_removed(self):
        peer = DockerPeer(self.backend)
        peer.mutate = lambda item: item["Config"]["Labels"].update({"aetheros.attempt": str(uuid4())})
        result = self.execute(peer)
        self.assertEqual(result.status, "unknown")
        self.assertFalse(result.cleanup_confirmed)
        self.assertFalse(any(args[:2] == ("container", "rm") for args, _, _ in peer.calls))

    def test_daemon_without_effective_resource_or_seccomp_support_is_rejected(self):
        for mutation in (
            {"OSType": "windows"}, {"CgroupVersion": "1"}, {"MemoryLimit": False},
            {"SwapLimit": False}, {"CpuCfsQuota": False}, {"PidsLimit": False},
            {"SecurityOptions": ["name=seccomp,profile=unconfined"]},
        ):
            with self.subTest(mutation=mutation):
                peer = DockerPeer(self.backend)
                peer.info.update(mutation)
                with self.assertRaises(BackendUnavailable):
                    self.execute(peer)
                self.assertFalse(any(args[:2] == ("container", "create") for args, _, _ in peer.calls))

    def test_image_implicit_volumes_or_ambiguous_environment_fail_before_create(self):
        for update in (
            {"Volumes": {"/leak": {}}}, {"Env": ["A=1", "A=2"]},
            {"Env": ["BAD-KEY=x"]}, {"Env": ["NO_EQUALS"]},
        ):
            with self.subTest(update=update):
                peer = DockerPeer(self.backend)
                peer.image["Config"].update(update)
                with self.assertRaises(BackendUnavailable):
                    self.execute(peer)

    def test_effective_restrictions_are_verified_before_any_start(self):
        mutations = [
            ("HostConfig", "NetworkMode", "host"), ("HostConfig", "ReadonlyRootfs", False),
            ("HostConfig", "Privileged", True), ("HostConfig", "CapDrop", []),
            ("HostConfig", "SecurityOpt", ["seccomp=unconfined"]),
            ("HostConfig", "MemorySwap", -1), ("HostConfig", "PidsLimit", 0),
            ("HostConfig", "LogConfig", {"Type": "json-file"}),
            ("HostConfig", "Devices", [{"PathOnHost": "/dev/sda"}]),
            ("HostConfig", "Tmpfs", {}), ("Config", "User", "0"),
            ("Config", "Entrypoint", ["/bin/sh"]), ("Config", "Cmd", ["-c", "echo unsafe"]),
            ("Config", "Healthcheck", {"Test": ["CMD-SHELL", "echo unsafe"]}),
            ("Config", "Env", ["LD_PRELOAD=/image/evil.so"]),
        ]
        for section, key, value in mutations:
            with self.subTest(section=section, key=key):
                peer = DockerPeer(self.backend)
                peer.mutate = lambda item, s=section, k=key, v=value: item[s].update({k: v})
                result = self.execute(peer)
                self.assertEqual(result.status, "unknown")
                self.assertFalse(peer.started)
                self.assertTrue(result.cleanup_confirmed)

    def test_extra_writable_or_recursive_mounts_are_rejected(self):
        changes = (
            lambda item: item["Mounts"][0].update({"RW": True}),
            lambda item: item["Mounts"].append({"Type": "volume", "Destination": "/secret"}),
            lambda item: item["HostConfig"]["Mounts"][0]["BindOptions"].update({"NonRecursive": False}),
        )
        for mutation in changes:
            with self.subTest(mutation=mutation):
                peer = DockerPeer(self.backend)
                peer.mutate = mutation
                result = self.execute(peer)
                self.assertEqual(result.status, "unknown")
                self.assertFalse(peer.started)

    def test_result_parser_rejects_false_success_malformed_identity_and_extra_fields(self):
        result = self.execute(DockerPeer(self.backend))
        for update in (
            {"cleanup_confirmed": False}, {"termination_confirmed": False}, {"exit_code": 1},
            {"oom_killed": True}, {"run_id": str(uuid4())}, {"extra": True},
            {"duration_ms": True}, {"container_id": "short"},
            {"status": "failed", "reason_code": "command_failed"},
        ):
            with self.subTest(update=update), self.assertRaises(ValueError):
                TestBackendResult.from_dict({**result.to_dict(), **update})

    def test_bad_snapshot_or_run_identifier_never_launches_control_process(self):
        for run_id, root in (
            ("not-a-uuid", self.tree), (self.run_id.upper(), self.tree),
            (self.run_id, Path("relative")), (self.run_id, Path("/tmp/a,b")),
            (self.run_id, Path("/")),
        ):
            with self.subTest(run_id=run_id, root=root), patch.object(self.backend, "_process") as process:
                with self.assertRaises(ValueError):
                    self.backend.run(run_id=run_id, snapshot_root=root)
                process.assert_not_called()

    def test_terminal_evidence_requires_started_finished_timestamps_and_closed_state(self):
        valid = DockerPeer.terminal(0)
        for mutation in (
            {"StartedAt": ""}, {"FinishedAt": ""}, {"FinishedAt": "2026-12-03T00:00:00Z"},
            {"StartedAt": "2026-12-04T00:00:00"}, {"Running": True},
            {"Paused": True}, {"Error": "runtime error"}, {"ExitCode": True},
        ):
            with self.subTest(mutation=mutation):
                self.assertIsNone(self.backend._terminal({"State": {**valid, **mutation}}))


class DockerControlTransportTests(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        self.root = Path(self.temporary.name)

    def tearDown(self):
        self.temporary.cleanup()

    def peer(self, source):
        script = self.root / "docker-peer"
        script.write_text("#!" + sys.executable + "\n" + source, encoding="utf-8")
        script.chmod(0o700)
        return DockerTestBackend(IMAGE, docker_path=script)

    def test_cli_environment_is_private_and_ignores_host_docker_context_and_secrets(self):
        backend = self.peer(
            "import json, os, sys\n"
            "print(json.dumps({'env': dict(os.environ), 'argv': sys.argv[1:]}))\n"
        )
        with patch.dict(os.environ, {"DOCKER_HOST": "tcp://attacker:2375", "DOCKER_CONTEXT": "remote", "OPENAI_API_KEY": "secret"}):
            result = backend._process(["info"], str(self.root), timeout=2, output_bytes=8192)
        payload = json.loads(result.stdout)
        self.assertEqual(set(payload["env"]), {"PATH", "LANG"})
        self.assertEqual(payload["argv"], ["--config", str(self.root), "--host", "unix:///var/run/docker.sock", "info"])

    def test_control_output_is_bounded_across_both_pipes(self):
        for descriptor in (1, 2):
            with self.subTest(descriptor=descriptor):
                backend = self.peer(f"import os\nwhile True: os.write({descriptor}, b'x' * 8192)\n")
                result = backend._process(["info"], str(self.root), timeout=2, output_bytes=1024)
                self.assertTrue(result.output_limited)
                self.assertLessEqual(len(result.stdout) + len(result.stderr), 1024)

    def test_closed_output_pipes_do_not_bypass_deadline(self):
        backend = self.peer("import os, time\nos.close(1)\nos.close(2)\ntime.sleep(10)\n")
        started = time.monotonic()
        result = backend._process(["info"], str(self.root), timeout=0.2, output_bytes=1024)
        self.assertTrue(result.timed_out)
        self.assertLess(time.monotonic() - started, 2)

    def test_control_failure_does_not_copy_daemon_diagnostics_to_exception(self):
        backend = self.peer("import sys\nprint('PRIVATE_DAEMON_DETAIL', file=sys.stderr)\nsys.exit(1)\n")
        with self.assertRaises(RuntimeError) as error:
            backend._control(["info"], str(self.root))
        self.assertNotIn("PRIVATE_DAEMON_DETAIL", str(error.exception))


if __name__ == "__main__":
    unittest.main()
