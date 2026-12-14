"""Pinned, local-only Qwen transport for one approved Hermes turn or a synthetic probe."""

import asyncio
from hashlib import sha256
from pathlib import Path
import re
import tempfile
from uuid import uuid4

from aetheros.ledger.models import canonical_json
from . import qwen_worker as q
from .proposal_runtime import _command, _control, DOCKER_ENV
from .workspace_client import parse_protocol_json

ROOT = Path("/usr/share/ollama/.ollama/models")
BIN = Path("/usr/local/bin/ollama")
WORKER = Path(q.__file__).resolve()
TMPFS = "rw,nosuid,noexec,nodev,size=256m,mode=1777"
PYTHON = "/usr/local/bin/python"
CMD = ["-IB", "/opt/qwen_worker.py"]
LIMIT = 256 * 1024
OLLAMA_SHA = "b26546abfa756976c045e9c2a0636d3c26806302a3ef46520e74a957fe4cb4b9"
LIBRARIES = {
    "libggml-base.so.0": "ef148343066b7241118f7ba82457d412555115f4b0afb6ee55b2e7a0fa2db03d",
    "libggml-cpu-alderlake.so": "ecfd0d29b8e2c3df38cc2d9092a320899926d95eefbedeca6a0f24615fc272ec",
    "libggml-cpu-haswell.so": "91204d2e4fd55bb835bc22cdccd7c7f386c8325917ec22edb30e697ea1f4d837",
    "libggml-cpu-icelake.so": "a8f13bc7d68ce0f490e484a9d434e930592bc6bf0eb87601d64b47868a7131cc",
    "libggml-cpu-sandybridge.so": "a4a42cd3a916fbea4cc65182041acf00de0459347200e300e4a3ff8852213dbb",
    "libggml-cpu-skylakex.so": "9f4cccfcb09f2eeb9e711c0914d7260c1113c416d652a261f788d01e96756cc7",
    "libggml-cpu-sse42.so": "9f79706c17be0125a50de1b6c77733b5388e6f4f1f152a955a4555c5443e433d",
    "libggml-cpu-x64.so": "c1563d92ef7d3f8e98c1bce1b7cc71086915cfaebcc1f9d73513b739be5195ab"
}


def _mounts():
    lib = BIN.parent.parent / "lib/ollama"
    paths = {"/opt/qwen_worker.py": WORKER, "/opt/bin/ollama": BIN}
    for name in LIBRARIES:
        path = (lib / name).resolve(strict=True)
        if path.parent != lib or q.sha(path) != LIBRARIES[name]:
            raise ValueError("unverified CPU library")
        paths["/opt/lib/ollama/" + name] = path
    if q.sha(BIN) != OLLAMA_SHA:
        raise ValueError("unverified Ollama")
    for path in q.files(ROOT):
        paths["/models/" + str(path.relative_to(ROOT))] = path
    if any(p.resolve(strict=True) != p or not p.is_file() or any(c in str(p) for c in ',"\r\n')
           for p in paths.values()):
        raise ValueError("invalid local mount")
    return paths


def _check(item, cid, paths):
    c, h = item["Config"], item["HostConfig"]
    mounts = item["Mounts"]
    if not (
        item["Id"] == cid and item["Image"] == q.IMAGE and item["State"]["Status"] == "created"
        and c["Entrypoint"] == [PYTHON] and c["Cmd"] == CMD and c["User"] == "65532:65532"
        and c["WorkingDir"] == "/tmp" and all(v.partition("=")[0] in
            {"PATH", "LANG", "GPG_KEY", "PYTHON_VERSION", "PYTHON_SHA256"} for v in c["Env"])
        and len(paths) == len(mounts) and not h["Binds"] and not h.get("VolumesFrom")
        and {m["Destination"]: m["Source"] for m in mounts} == {k: str(v) for k, v in paths.items()}
        and all(m["Type"] == "bind" and not m["RW"] and m["Propagation"] == "rprivate" for m in mounts)
        and h["NetworkMode"] == "none" and h["ReadonlyRootfs"] and not h["Privileged"]
        and not h["CapAdd"] and h["CapDrop"] == ["ALL"] and h["LogConfig"]["Type"] == "none"
        and h["SecurityOpt"] == ["no-new-privileges"] and not h["PidMode"] and h["IpcMode"] == "private"
        and not h.get("Devices") and not h.get("DeviceRequests") and h["PidsLimit"] == 192
        and h["Memory"] == h["MemorySwap"] == 12 * 1024**3 and h["NanoCpus"] == 8000000000
        and h["Tmpfs"] == {"/tmp": TMPFS} and h["RestartPolicy"]["Name"] == "no"
    ):
        raise ValueError("unexpected inference container")


async def _chat(payload):
    data = canonical_json(payload).encode()
    if len(data) > 65536:
        raise ValueError("request too large")
    paths = await asyncio.to_thread(_mounts)
    mounts = [f"--mount=type=bind,src={p},dst={d},readonly" for d, p in paths.items()]
    name = "aetheros-qwen-" + uuid4().hex
    with tempfile.TemporaryDirectory() as profile:
        cid = _control(profile, "create", "--interactive", "--pull=never", "--name", name,
                       "--network=none", "--read-only", "--user=65532:65532", "--cap-drop=ALL",
                       "--security-opt=no-new-privileges", "--log-driver=none", "--pids-limit=192",
                       "--memory=12g", "--memory-swap=12g", "--cpus=8", "--workdir=/tmp",
                       "--tmpfs=/tmp:" + TMPFS, *mounts, "--entrypoint", PYTHON, q.IMAGE, *CMD).decode()
        if not re.fullmatch("[a-f0-9]{64}", cid):
            raise ValueError("unexpected inference identity")
        proc = None
        try:
            item, = parse_protocol_json(_control(profile, "container", "inspect", cid))
            _check(item, cid, paths)
            proc = await asyncio.create_subprocess_exec(
                *_command(profile, "start", "--attach", "--interactive", cid),
                stdin=asyncio.subprocess.PIPE, stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.DEVNULL, env=DOCKER_ENV, limit=LIMIT)
            proc.stdin.write(data)
            await proc.stdin.drain()
            proc.stdin.close()
            raw = await proc.stdout.readline()
            if not raw or len(raw) > LIMIT or await proc.stdout.read(1) or await proc.wait():
                raise ValueError("unclean local response")
            item, = parse_protocol_json(_control(profile, "container", "inspect", cid))
            state = item["State"]
            if state["Status"] != "exited" or state["ExitCode"] or state["OOMKilled"] or item["RestartCount"]:
                raise ValueError("unconfirmed local exit")
            return parse_protocol_json(raw)
        finally:
            if proc and proc.returncode is None:
                try:
                    proc.kill()
                except ProcessLookupError:
                    pass
            removed = _control(profile, "rm", "-f", cid)
            if removed != cid.encode() or _control(profile, "ps", "-aq", "--filter", "id=" + cid):
                raise ValueError("unconfirmed local cleanup")
            if proc:
                await proc.wait()


def payload(messages, limit, *, tools=None):
    body = {"model": q.MODEL, "messages": messages, "think": False, "stream": False,
            "options": {**q.OPTIONS, "num_predict": limit}}
    if tools:
        body["tools"] = tools
    else:
        template = parse_protocol_json(messages[-1]["content"].encode())["reply"]
        props = {name: {"type": "integer" if name == "version" else "string",
                        **({"enum": [v]} if v is not None else {})} for name, v in template.items()}
        body["format"] = {"type": "object", "properties": props, "required": list(props),
                          "additionalProperties": False}
    return body


def result(raw):
    response = raw["response"]
    msg = response["message"]
    if (raw["manifest"] != q.PIN or response["model"] != q.MODEL
            or response.get("done") is not True or response.get("done_reason") != "stop"
            or msg.get("role") != "assistant" or msg.get("thinking")
            or not re.fullmatch(r"\d+\.\d+\.\d+", raw["version"])):
        raise ValueError("uncorrelated local completion")
    a, b = response["prompt_eval_count"], response["eval_count"]
    if any(type(n) is not int or n < 1 for n in (a, b)) or a+b > q.OPTIONS["num_ctx"]:
        raise ValueError("invalid local counters")
    usage = {"prompt_tokens": a, "completion_tokens": b, "total_tokens": a+b}
    return msg, usage


def timings(raw):
    """Ollama nanoseconds within a cold /api/chat. Missing measurements stay unknown."""
    def read(key):
        value = raw["response"].get(key)
        return value if type(value) is int and 0 <= value < 2**53 else None

    return {key: read(key) for key in (
        "total_duration", "load_duration", "prompt_eval_duration", "eval_duration",
    )}


def profile():
    return {"image_id": q.IMAGE, "model": q.MODEL, "manifest_sha256": q.PIN,
            "ollama_sha256": OLLAMA_SHA, "worker_sha256": q.sha(WORKER),
            "libraries": dict(LIBRARIES), "options": dict(q.OPTIONS), "network": "none"}


class LocalQwen:
    """Fixed operator-selected transport. No URL, credential, fallback or retry."""

    live = False
    route = q.ROUTE
    endpoint = "isolated-ollama"

    def __init__(self):
        self.observation = None

    async def complete(self, body):
        request = parse_protocol_json(body)
        if request != payload(request["messages"], request["options"]["num_predict"]):
            raise ValueError("unapproved local request")
        raw = await _chat(request)
        msg, usage = result(raw)
        if msg.get("tool_calls") or msg.get("function_call") or msg.get("refusal"):
            raise ValueError("unexpected local action")
        answer = msg["content"]
        self.observation = {"timings_ns": timings(raw), "ollama_version": raw["version"], "elapsed_ns": raw["elapsed_ns"],
                            "response_sha256": sha256(answer.encode()).hexdigest()}
        return canonical_json({"model": q.MODEL, "usage": usage,
                               "choices": [{"finish_reason": "stop", "message": msg}]}).encode()
