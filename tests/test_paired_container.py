"""Only synthetic files and local Python peers. No daemon or embedding model required."""

from hashlib import sha256
import json
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from scripts.ci import paired_container as runner


IMAGE = "sha256:" + "a" * 64
CID = "f" * 64
MANIFEST = "manifests/registry.ollama.ai/library/bge-m3/latest"


class PairedContainerTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(TemporaryDirectory()))
        self.enterContext(patch.object(runner, "ROOT", self.root))
        self.enterContext(patch.object(runner.docker, "_control", side_effect=self.control))
        self.client = self.enterContext(patch.object(runner.docker, "_command"))
        self.peer("import sys; print(sys.stdin.read())")
        for relative in runner.WORKERS:
            self.write(relative, b"pass\n")
        self.calls = []
        self.change = lambda item: None
        self.options = dict(image_id=IMAGE, models=self.root / "models",
                            ollama=self.root / "bin/ollama")

    def write(self, relative, data):
        path = self.root / relative
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(data)
        return path

    def peer(self, script):
        self.client.return_value = [sys.executable, "-IB", "-c", script]

    def control(self, profile, command, *args):
        self.calls.append((command, *args))
        if command == "create":
            self.assertIn("--network=none", args)
            self.assertIn("--pull=never", args)
            self.assertIn("--read-only", args)
            self.assertNotIn("input-data", " ".join(args))
            self.mounts = []
            for arg in args:
                if arg.startswith("--mount=type=bind,"):
                    _, src, dst, mode = arg.split(",")
                    self.assertEqual(mode, "readonly")
                    self.mounts.append({"Source": src.split("=", 1)[1], "Type": "bind",
                                        "Destination": dst.split("=", 1)[1], "RW": False,
                                        "Propagation": "rprivate"})
            self.cmd = list(args[args.index(IMAGE) + 1:])
            return CID.encode()
        if command == "rm":
            self.assertEqual(args, ("-f", CID))
            return CID.encode()
        if command == "ps":
            return b""
        self.assertEqual((command, *args), ("container", "inspect", CID))
        if self.client.called:
            return (b'[{"State":{"Status":"exited","ExitCode":0,"OOMKilled":false},'
                    b'"RestartCount":0}]')
        config = dict(User="65532:65532", Env=["LANG=C.UTF-8"], WorkingDir="/tmp",
                      Entrypoint=["/usr/local/bin/python"], Cmd=self.cmd)
        host = dict(NetworkMode="none", ReadonlyRootfs=True, Privileged=False, Binds=None,
                    CapAdd=None, CapDrop=["ALL"], SecurityOpt=["no-new-privileges"],
                    PidsLimit=192, Memory=6*1024**3, MemorySwap=6*1024**3, NanoCpus=8_000_000_000,
                    LogConfig={"Type": "none"}, Tmpfs={"/tmp": runner.TMPFS},
                    RestartPolicy={"Name": "no"}, IpcMode="private", PidMode="")
        item = dict(Id=CID, Image=IMAGE, Config=config, HostConfig=host,
                    Mounts=self.mounts, State={"Status": "created"})
        self.change(item)
        return json.dumps([item]).encode()

    def test_text_only_mounts_and_replay_digest(self):
        payload = b'{"fake":"input-data"}'
        result, meta = runner.run(payload, dense=False, **self.options)
        self.assertEqual(result, payload + b"\n")
        self.assertEqual(meta, {"image_id": IMAGE, "worker_sha256": runner.worker_digest(),
                                "ollama_sha256": None, "libraries": {}})
        self.assertEqual(self.cmd, ["-IB", "/opt/runner/paired_worker.py"])
        self.assertEqual(sorted(m["Destination"] for m in self.mounts), [
            "/opt/runner/aetheros/retrieval/index.py", "/opt/runner/aetheros/retrieval/v2/rank.py",
            "/opt/runner/paired_bge.py", "/opt/runner/paired_worker.py",
        ])
        self.write("scripts/ci/paired_worker.py", b"pass\npass\n")
        self.assertNotEqual(meta["worker_sha256"], runner.worker_digest())
        self.assertEqual([cmd[0] for cmd in self.calls],
                         ["create", "container", "container", "rm", "ps"])

    def test_two_arm_plan_mounts_only_ranker_modules_never_labels_or_judge(self):
        for name in set(runner.ABLATION) - set(runner.WORKERS):
            self.write(name, b"pass\n")
        for plan in ("DS", "SD", "SDH", "S", "SS", "SLFDHPE"):
            with self.assertRaises(ValueError):
                runner.run(b"[]", dense=False, plan=plan, **self.options)
        self.assertFalse(self.calls)
        _, meta = runner.run(b"[]", dense=False, plan="SL", **self.options)
        self.assertEqual(self.cmd, ["-IB", "/opt/runner/scripts/ci/ablation_worker.py", "SL"])
        self.assertEqual(meta["worker_sha256"], runner.worker_digest(runner.ABLATION))
        self.assertNotEqual(meta["worker_sha256"], runner.worker_digest())
        self.assertEqual({m["Destination"] for m in self.mounts}, {
            "/opt/runner/" + name for name in (*runner.WORKERS,
                "scripts/ci/ablation_worker.py", "aetheros/retrieval/v2/diversify.py")
        })

    def test_dense_mounts_exact_files_and_checks_each_digest(self):
        self.write("bin/ollama", b"binary")
        base = self.write("lib/ollama/libggml-base.so.0.0.0", b"base")
        base.with_name("libggml-base.so.0").symlink_to(base.name)
        self.write("lib/ollama/libggml-cpu-x64.so", b"cpu")
        self.write("lib/ollama/libggml-gpu.so", b"gpu")
        self.write("models/other", b"unused")
        pinned = {}
        for data in (b"list", b"1", b"2", b"3"):
            digest = sha256(data).hexdigest()
            name = MANIFEST if data == b"list" else "blobs/sha256-" + digest
            pinned[name] = digest
            self.write("models/" + name, data)
        with patch.object(runner, "MODEL_FILES", pinned):
            _, meta = runner.run(b"{}", dense=True, **self.options)
            self.assertEqual(self.cmd, ["-IB", "/opt/runner/paired_worker.py", "--dense"])
            self.assertEqual(meta["ollama_sha256"], sha256(b"binary").hexdigest())
            self.assertEqual(meta["libraries"], {"libggml-base.so.0": sha256(b"base").hexdigest(),
                                                "libggml-cpu-x64.so": sha256(b"cpu").hexdigest()})
            self.assertEqual(len(self.mounts), 11)
            paths = {m["Destination"] for m in self.mounts}
            self.assertEqual({path for path in paths if "/runner/" not in path},
                             {"/opt/bin/ollama", *("/models/" + p for p in pinned),
                              *("/opt/lib/ollama/" + p for p in meta["libraries"])})
            self.calls.clear()
            self.write("models/" + name, b"tampered")
            with self.assertRaises(ValueError):
                runner.run(b"{}", dense=True, **self.options)
            self.assertFalse(self.calls)

    def test_wrong_container_never_started_and_always_removed(self):
        for change in (lambda x: x["Mounts"][0].update(RW=True),
                       lambda x: x["Mounts"].pop(),
                       lambda x: x["Mounts"][0].update(Source="/wrong"),
                       lambda x: x["Config"].update(Env=["API_KEY=bad"]),
                       lambda x: x["HostConfig"].update(NetworkMode="bridge")):
            self.change = change
            with self.assertRaises(ValueError):
                runner.run(b"{}", dense=False, **self.options)
            self.assertEqual(self.calls[-2:],
                             [("rm", "-f", CID), ("ps", "-aq", "--filter", "id=" + CID)])
        self.client.assert_not_called()

    def test_lost_creation_ack_cleans_only_matching_name_and_label(self):
        replies = [TimeoutError, CID.encode(), CID.encode(), b""]
        with patch.object(runner.docker, "_control", side_effect=replies) as control:
            with self.assertRaises(TimeoutError):
                runner.run(b"{}", dense=False, **self.options)
        create, lookup, remove, verify = [c.args[1:] for c in control.call_args_list]
        name = create[create.index("--name") + 1]
        self.assertIn("name=^/" + name + "$", lookup)
        self.assertIn("label=io.aetheros.run=" + name, lookup)
        self.assertEqual(remove, ("rm", "-f", CID))
        self.assertEqual(verify, ("ps", "-aq", "--filter", "id=" + CID))
        self.client.assert_not_called()

    def test_missing_cleanup_confirmation_blocks_the_result(self):
        def still_running(profile, cmd, *args):
            return CID.encode() if cmd == "ps" else self.control(profile, cmd, *args)

        with patch.object(runner.docker, "_control", side_effect=still_running):
            with self.assertRaises(RuntimeError):
                runner.run(b"{}", dense=False, **self.options)

    def test_bounded_stdout_timeout_and_failed_exit_always_clean_up(self):
        for peer, error in (("print('x'*4096)", ValueError), ("raise SystemExit(1)", ValueError),
                            ("import time; time.sleep(10)", TimeoutError)):
            self.peer(peer)
            with patch.object(runner, "TIMEOUT", .3), patch.object(runner, "MAX_OUTPUT", 1024):
                with self.assertRaises(error):
                    runner.run(b"{}", dense=False, **self.options)
            self.assertEqual(self.calls[-2][0], "rm")
            self.client.reset_mock()
