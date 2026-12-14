"""Run one paired retrieval batch in a local, networkless Python container."""

from hashlib import file_digest, sha256
import os
from pathlib import Path
import re
import select
import subprocess
from tempfile import TemporaryDirectory
from time import monotonic
from uuid import uuid4

from aetheros.integrations.hermes.workspace_client import parse_protocol_json
from scripts.ci import retrieval_transport as docker
from scripts.ci.paired_bge import MODEL_FILES


ROOT = Path(__file__).resolve().parents[2]
WORKERS = ("scripts/ci/paired_worker.py", "scripts/ci/paired_bge.py",
           "aetheros/retrieval/index.py", "aetheros/retrieval/v2/rank.py")
ABLATION = WORKERS + ("scripts/ci/ablation_worker.py", "aetheros/retrieval/v2/diversify.py")
TMPFS = "rw,nosuid,noexec,nodev,size=256m,mode=1777"
TIMEOUT = 300
MAX_OUTPUT = 6 * 1024**2
PYTHON = "/usr/local/bin/python"


def _file(path):
    # Reject indirection, directories and Docker --mount field separators.
    if (path.resolve(strict=True) != path or not path.is_file()
            or any(c in str(path) for c in ',"\r\n')):
        raise ValueError("invalid bind source")
    return path


def worker_digest(workers=WORKERS) -> str:
    """Hash sorted repository-relative name NUL content NUL records."""
    digest = sha256()
    for name in sorted(workers):
        digest.update(name.encode() + b"\0" + _file(ROOT / name).read_bytes() + b"\0")
    return digest.hexdigest()


def _digest(path):
    with _file(path).open("rb") as stream:
        return file_digest(stream, "sha256").hexdigest()


def _mounts(image_id, dense, models, ollama, workers=WORKERS):
    prefix = "scripts/ci/" if workers == WORKERS else ""
    mounts = {"/opt/runner/" + name.removeprefix(prefix): ROOT / name for name in workers}
    meta = {"image_id": image_id, "worker_sha256": worker_digest(workers),
            "ollama_sha256": None, "libraries": {}}
    if dense:
        for name, digest in MODEL_FILES.items():
            if _digest(models / name) != digest:
                raise ValueError("encoder artifact changed")
            mounts["/models/" + name] = models / name
        meta["ollama_sha256"] = _digest(ollama)
        mounts["/opt/bin/ollama"] = ollama
        lib = ollama.parent.parent / "lib/ollama"
        cpus = sorted(lib.glob("libggml-cpu*.so"))
        base = lib / "libggml-base.so.0"
        actual = base.resolve(strict=True)
        if (not cpus or actual.parent != lib
                or not re.fullmatch(r"libggml-base\.so\.0(?:\.\d+)*", actual.name)):
            raise ValueError("unexpected CPU library layout")
        for path in [base, *cpus]:
            source = actual if path == base else path
            meta["libraries"][path.name] = _digest(source)
            mounts["/opt/lib/ollama/" + path.name] = source
    return mounts, meta


def _verify(item, cid, image_id, cmd, mounts):
    config, host = item["Config"], item["HostConfig"]
    expected = sorted((dst, str(src)) for dst, src in mounts.items())
    actual = sorted((m["Destination"], m["Source"]) for m in item["Mounts"])
    env = {"PATH", "LANG", "GPG_KEY", "PYTHON_VERSION", "PYTHON_SHA256"}
    if not (
        item["Id"] == cid and item["Image"] == image_id and item["State"]["Status"] == "created"
        and config["Entrypoint"] == [PYTHON] and config["Cmd"] == cmd
        and config["User"] == "65532:65532" and config["WorkingDir"] == "/tmp"
        and all(v.partition("=")[0] in env for v in config["Env"])
        and actual == expected and not host["Binds"] and not host.get("VolumesFrom")
        and all(m["Type"] == "bind" and m["RW"] is False and m["Propagation"] == "rprivate"
                for m in item["Mounts"])
        and host["NetworkMode"] == "none" and host["ReadonlyRootfs"] and not host["Privileged"]
        and host["IpcMode"] == "private" and not host["PidMode"]
        and not host.get("Devices") and not host.get("DeviceRequests")
        and not host["CapAdd"] and host["CapDrop"] == ["ALL"]
        and host["SecurityOpt"] == ["no-new-privileges"]
        and host["PidsLimit"] == 192 and host["Memory"] == host["MemorySwap"] == 6 * 1024**3
        and host["NanoCpus"] == 8_000_000_000 and host["LogConfig"]["Type"] == "none"
        and host["Tmpfs"] == {"/tmp": TMPFS} and host["RestartPolicy"]["Name"] == "no"
    ):
        raise ValueError("unexpected paired container configuration")


def _exchange(profile, cid, payload):
    deadline = monotonic() + TIMEOUT
    with subprocess.Popen(
        docker._command(profile, "start", "--attach", "--interactive", cid),
        env=docker.DOCKER_ENV, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
        stderr=subprocess.DEVNULL, bufsize=0,
    ) as proc:
        try:
            outgoing = memoryview(payload)
            os.set_blocking(proc.stdin.fileno(), False)
            result = bytearray()
            while True:
                left = deadline - monotonic()
                if left <= 0:
                    raise TimeoutError
                ready, writable, _ = select.select([proc.stdout], [proc.stdin] if outgoing else [],
                                                   [], left)
                if ready:
                    chunk = os.read(proc.stdout.fileno(), 65536)
                    if outgoing or len(result) + len(chunk) > MAX_OUTPUT:
                        raise ValueError("unexpected worker output")
                    if not chunk:
                        break
                    result.extend(chunk)
                if writable:
                    outgoing = outgoing[os.write(proc.stdin.fileno(), outgoing):]
                    if not outgoing:
                        proc.stdin.close()
            if proc.wait(timeout=deadline - monotonic()) or not result:
                raise ValueError("unclean worker exit")
            return bytes(result)
        finally:
            if proc.poll() is None:
                proc.kill()


def run(payload: bytes, *, dense: bool, image_id: str, models: Path, ollama: Path,
        plan: str | None = None) -> tuple[bytes, dict]:
    if (type(payload) is not bytes or not payload or type(dense) is not bool
            or type(image_id) is not str or not re.fullmatch("sha256:[0-9a-f]{64}", image_id)):
        raise ValueError("expected a batch and immutable local image ID")
    workers = WORKERS
    if plan is not None:
        from scripts.ci.ablation_worker import validate
        validate(plan, dense)
        workers = ABLATION
    mounts, meta = _mounts(image_id, dense, models, ollama, workers)
    binds = [f"--mount=type=bind,src={src},dst={dst},readonly" for dst, src in mounts.items()]
    cmd = ["-IB", "/opt/runner/paired_worker.py"] + (["--dense"] if dense else [])
    if plan is not None:
        cmd = ["-IB", "/opt/runner/scripts/ci/ablation_worker.py", plan]
    name = "aetheros-paired-" + uuid4().hex
    label = "io.aetheros.run=" + name
    with TemporaryDirectory() as profile:
        try:
            cid = docker._control(
                profile, "create", "--interactive", "--pull=never", "--name", name,
                "--label", label, "--network=none", "--read-only", "--user=65532:65532",
                "--security-opt=no-new-privileges", "--cap-drop=ALL", "--log-driver=none",
                "--pids-limit=192", "--memory=6g", "--memory-swap=6g", "--cpus=8",
                "--tmpfs=/tmp:" + TMPFS, "--workdir=/tmp", *binds,
                "--entrypoint", PYTHON, image_id, *cmd,
            ).decode("ascii")
            if not re.fullmatch("[0-9a-f]{64}", cid):
                raise ValueError("unexpected container identity")
        except BaseException:
            found = docker._control(profile, "ps", "-aq", "--no-trunc", "--filter",
                                    "name=^/" + name + "$", "--filter", "label=" + label).decode()
            if not re.fullmatch("[0-9a-f]{64}", found):
                raise RuntimeError("container creation unconfirmed") from None
            docker._remove(profile, found)
            raise
        try:
            item, = parse_protocol_json(docker._control(profile, "container", "inspect", cid))
            _verify(item, cid, image_id, cmd, mounts)
            result = _exchange(profile, cid, payload)
            item, = parse_protocol_json(docker._control(profile, "container", "inspect", cid))
            state = item["State"]
            if (state["Status"] != "exited" or state["ExitCode"] or state["OOMKilled"]
                    or item["RestartCount"] or meta["worker_sha256"] != worker_digest(workers)):
                raise ValueError("unconfirmed paired run")
            return result, meta
        finally:
            docker._remove(profile, cid)
