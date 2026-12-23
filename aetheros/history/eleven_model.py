"""Schema-constrained offline code editing. Shared weights, no shared message history or tools."""
import asyncio
import json
from contextlib import asynccontextmanager
from pathlib import Path
import re
from tempfile import TemporaryDirectory
from time import monotonic_ns
from uuid import uuid4

from aetheros.integrations.hermes import local_qwen as local
from aetheros.integrations.hermes.workspace_client import parse_protocol_json
from aetheros.ledger.models import canonical_json
from .admission import require
from .admit_runner import fingerprint
from .receipt_v2 import _count, ReceiptError
from .snapshot import digest

from .eleven_worker import PROFILES, manifest
from .ten_model import decode

WORKER = Path(__file__).with_name("eleven_worker.py")
LIMIT = 224
OPTIONS = dict(local.q.OPTIONS, num_thread=12, num_ctx=4096, num_predict=LIMIT)
RAM = 30


def profile():
    return dict(arms=PROFILES, runner=digest(WORKER.read_bytes()), options=OPTIONS, keep_alive="10m",
                runtime=local.OLLAMA_SHA, libraries=local.LIBRARIES, worker=digest(local.WORKER.read_bytes()),
                image=local.q.IMAGE, memory_gib=RAM, network="none", think=False, retries=0)


def _mounts(arm):
    model, pin = PROFILES[arm]
    root = local.ROOT
    path = root / manifest(model)
    require(local.q.sha(path) == pin, "unexpected model")
    data = json.loads(path.read_bytes())
    paths = {"/opt/pinned_qwen.py": local.WORKER, "/opt/qwen_worker.py": WORKER.resolve(strict=True),
             "/opt/bin/ollama": local.BIN, "/models/" + manifest(model): path}
    require(local.q.sha(local.BIN) == local.OLLAMA_SHA, "unverified runtime")
    for name, sha in local.LIBRARIES.items():
        binary = (local.BIN.parent.parent / "lib/ollama" / name).resolve(strict=True)
        require(local.q.sha(binary) == sha, "unverified CPU library")
        paths["/opt/lib/ollama/"+name] = binary
    # Worker verifies the digest of every complete layer before launching Ollama.
    for layer in [data["config"], *data["layers"]]:
        rel = "blobs/" + layer["digest"].replace(":", "-")
        require((root / rel).stat().st_size == layer["size"], "wrong layer size")
        paths["/models/"+rel] = root / rel
    require(all(p.resolve(strict=True) == p and p.is_file() and not set(',\"\r\n') & set(str(p))
                for p in paths.values()), "invalid mount")
    return paths


def _check(item, cid, paths, arm):
    c, h = item["Config"], item["HostConfig"]
    mounts = item["Mounts"]
    if not (
        item["Id"] == cid and item["Image"] == local.q.IMAGE and item["State"]["Status"] == "created"
        and c["Entrypoint"] == [local.PYTHON] and c["Cmd"] == local.CMD+[arm] and c["User"] == "65532:65532"
        and c["WorkingDir"] == "/tmp" and all(v.partition("=")[0] in
            {"PATH", "LANG", "GPG_KEY", "PYTHON_VERSION", "PYTHON_SHA256"} for v in c["Env"])
        and len(paths) == len(mounts) and not h["Binds"] and not h.get("VolumesFrom")
        and {m["Destination"]: m["Source"] for m in mounts} == {k: str(v) for k, v in paths.items()}
        and all(m["Type"] == "bind" and not m["RW"] and m["Propagation"] == "rprivate" for m in mounts)
        and h["NetworkMode"] == "none" and h["ReadonlyRootfs"] and not h["Privileged"]
        and not h["CapAdd"] and h["CapDrop"] == ["ALL"] and h["LogConfig"]["Type"] == "none"
        and h["SecurityOpt"] == ["no-new-privileges"] and not h["PidMode"] and h["IpcMode"] == "private"
        and not h.get("Devices") and not h.get("DeviceRequests") and h["PidsLimit"] == 192
        and h["Memory"] == h["MemorySwap"] == RAM * 1024**3 and h["NanoCpus"] == 12000000000
        and h["Tmpfs"] == {"/tmp": local.TMPFS} and h["RestartPolicy"]["Name"] == "no"
    ):
        raise ValueError("unexpected inference container")


def payload(prompt, arm):
    messages = [dict(role="system", content=prompt["system"]), dict(role="user", content=prompt["context"])]
    require(len(canonical_json(messages).encode()) <= 7500, "input_limit")
    return dict(model=PROFILES[arm][0], messages=messages, format=prompt["schema"], stream=False,
                think=False, keep_alive="10m", options=dict(OPTIONS))


def inspect(raw, prompt, version, elapsed, arm):
    r = raw["response"]
    m = r["message"]
    require(raw["manifest"] == PROFILES[arm][1] and raw["version"] == version
            and r["model"] == PROFILES[arm][0] and r["done"] is True and m["role"] == "assistant"
            and r["done_reason"] in ("length", "stop")
            and not any(m.get(k) for k in ("thinking", "tool_calls", "function_call", "refusal")),
            "unconfirmed_response")
    result = dict(request_sha256=fingerprint(payload(prompt, arm)), elapsed_ms=elapsed,
                  elapsed_ns=raw["elapsed_ns"], version=version, model=PROFILES[arm][1],
                  finish=r["done_reason"], response=m["content"],
                  usage=_count(r["prompt_eval_count"], r["eval_count"], LIMIT))
    require(result["usage"]["total_tokens"] <= OPTIONS["num_ctx"], "context overflow")
    result["sha256"] = fingerprint(result)
    return result


def verify(prompt, result, arm):
    require(set(result) == {"request_sha256", "elapsed_ms", "elapsed_ns", "version", "model",
                            "finish", "response", "usage", "sha256"}
            and result["request_sha256"] == fingerprint(payload(prompt, arm))
            and result["sha256"] == fingerprint({k: v for k, v in result.items() if k != "sha256"})
            and re.fullmatch(r"\d+\.\d+\.\d+", result["version"])
            and result["model"] == PROFILES[arm][1] and result["finish"] in ("stop", "length")
            and all(type(result[k]) is int for k in ("elapsed_ms", "elapsed_ns"))
            and 0 < result["elapsed_ns"] < (result["elapsed_ms"]+1)*1_000_000
            and type(result["response"]) is str and len(result["response"].encode()) <= 32768,
            "bad model receipt")
    u = result["usage"]
    try:
        require(_count(u["prompt_tokens"], u["completion_tokens"], LIMIT) == u
                and type(u["total_tokens"]) is int and u["total_tokens"] <= OPTIONS["num_ctx"], "bad token counts")
    except ReceiptError:
        raise ValueError("invalid token count") from None
    return decode(prompt, result["response"], result["finish"])


@asynccontextmanager
async def session(arm):
    paths = _mounts(arm)
    mounts = [f"--mount=type=bind,src={p},dst={d},readonly" for d, p in paths.items()]
    name = "aetheros-compare-" + uuid4().hex
    with TemporaryDirectory() as home:
        cid = local._control(home, "create", "--interactive", "--pull=never", "--name", name,
                             "--network=none", "--read-only", "--user=65532:65532", "--cap-drop=ALL",
                             "--security-opt=no-new-privileges", "--log-driver=none", "--pids-limit=192",
                             f"--memory={RAM}g", f"--memory-swap={RAM}g", "--cpus=12", "--workdir=/tmp",
                             "--tmpfs=/tmp:" + local.TMPFS, *mounts, "--entrypoint", local.PYTHON,
                             local.q.IMAGE, *local.CMD, arm).decode()
        require(re.fullmatch("[a-f0-9]{64}", cid), "invalid inference identity")
        proc = None
        try:
            item, = parse_protocol_json(local._control(home, "container", "inspect", cid))
            _check(item, cid, paths, arm)
            proc = await asyncio.create_subprocess_exec(
                *local._command(home, "start", "--attach", "--interactive", cid),
                stdin=asyncio.subprocess.PIPE, stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.DEVNULL, env=local.DOCKER_ENV, limit=local.LIMIT)
            ready = parse_protocol_json(await asyncio.wait_for(proc.stdout.readline(), 240))
            require(ready["manifest"] == PROFILES[arm][1], "unexpected model")
            record = dict(arm=arm, session_sha256=digest(cid.encode()), version=ready["version"])

            async def complete(prompt):
                raw = canonical_json(payload(prompt, arm)).encode() + b"\n"
                require(len(raw) <= 65536, "oversized request")
                start = monotonic_ns()
                proc.stdin.write(raw)
                await proc.stdin.drain()
                data = await asyncio.wait_for(proc.stdout.readline(), 880)
                reply = parse_protocol_json(data)
                return inspect(reply, prompt, ready["version"], (monotonic_ns()-start)//1_000_000, arm)

            yield complete, record
            proc.stdin.close()
            require(not await asyncio.wait_for(proc.stdout.read(1), 25)
                    and await asyncio.wait_for(proc.wait(), 10) == 0, "unclean inference exit")
            item, = parse_protocol_json(local._control(home, "container", "inspect", cid))
            state = item["State"]
            require(state["Status"] == "exited" and state["ExitCode"] == 0
                    and not state["OOMKilled"] and not item["RestartCount"], "unconfirmed exit")
            record["exited"] = True
        finally:
            if proc and proc.returncode is None:
                try:
                    proc.kill()
                except ProcessLookupError:
                    pass
                await proc.wait()
            require(local._control(home, "rm", "-f", cid) == cid.encode()
                    and not local._control(home, "ps", "-aq", "--filter", "id=" + cid),
                    "unconfirmed cleanup")
        record["removed"] = True
