"""Schema-constrained local Qwen. Shared weights, no shared message history or tools."""
import asyncio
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

WORKER = Path(__file__).with_name("ten_worker.py")
LIMIT = 512


def profile():
    return dict(base=local.profile(), runner=digest(WORKER.read_bytes()), limit=LIMIT,
                keep_alive="10m", local=True, network="none", cloud=False, retries=0)


def obj(**properties):
    return dict(type="object", properties=properties, required=list(properties), additionalProperties=False)


def validate(spec, data):
    """Validate again on the host. Never rely solely on provider grammar enforcement."""
    kind = spec["type"]
    require(type(data) is {"string": str, "object": dict, "integer": int, "array": list}[kind],
            "wrong_type")
    if kind == "object":
        require(data.keys() == spec["properties"].keys(), "wrong_keys")
        for k, v in data.items():
            validate(spec["properties"][k], v)
    if kind == "array":
        require(len(data) <= spec["maxItems"], "too_many_changes")
        for v in data:
            validate(spec["items"], v)
    if "enum" in spec:
        require(data in spec["enum"], "invalid_choice")
    if kind == "string":
        require(data.strip() and len(data.encode()) <= 4096, "invalid_text")
    if kind == "integer":
        require(0 < data <= 999999, "invalid_line")


def payload(prompt):
    q = local.q
    messages = [dict(role="system", content=prompt["system"]),
                dict(role="user", content=canonical_json(prompt["context"]))]
    require(len(canonical_json(messages).encode()) < 7000, "input_limit")
    return dict(model=q.MODEL, messages=messages, format=prompt["schema"], stream=False,
                think=False, keep_alive="10m", options=dict(q.OPTIONS, num_predict=LIMIT))


def decode(prompt, content, finish):
    if finish == "length":
        return None, "output_truncated"
    try:
        data = parse_protocol_json(content.encode())
        validate(prompt["schema"], data)
        return data, None
    except (ValueError, TypeError, RecursionError, OverflowError):
        return None, "invalid_reply"


def inspect(raw, prompt, version, elapsed):
    r = raw["response"]
    m = r["message"]
    require(raw["manifest"] == local.q.PIN and raw["version"] == version
            and r["model"] == local.q.MODEL and r["done"] is True and m["role"] == "assistant"
            and r["done_reason"] in ("length", "stop")
            and not any(m.get(k) for k in ("thinking", "tool_calls", "function_call", "refusal")),
            "unconfirmed_response")
    result = dict(request_sha256=fingerprint(payload(prompt)), elapsed_ms=elapsed,
                  elapsed_ns=raw["elapsed_ns"], version=version, model=local.q.PIN,
                  finish=r["done_reason"], response=m["content"],
                  usage=_count(r["prompt_eval_count"], r["eval_count"], LIMIT))
    result["sha256"] = fingerprint(result)
    return result


def verify(prompt, result):
    require(set(result) == {"request_sha256", "elapsed_ms", "elapsed_ns", "version", "model",
                            "finish", "response", "usage", "sha256"}
            and result["request_sha256"] == fingerprint(payload(prompt))
            and result["sha256"] == fingerprint({k: v for k, v in result.items() if k != "sha256"})
            and re.fullmatch(r"\d+\.\d+\.\d+", result["version"])
            and result["model"] == local.q.PIN and result["finish"] in ("stop", "length")
            and all(type(result[k]) is int for k in ("elapsed_ms", "elapsed_ns"))
            and 0 < result["elapsed_ns"] < (result["elapsed_ms"]+1)*1_000_000
            and type(result["response"]) is str and len(result["response"].encode()) <= 32768,
            "bad model receipt")
    u = result["usage"]
    try:
        require(_count(u["prompt_tokens"], u["completion_tokens"], LIMIT) == u
                and type(u["total_tokens"]) is int, "bad token counts")
    except ReceiptError:
        raise ValueError("invalid token count") from None
    return decode(prompt, result["response"], result["finish"])


@asynccontextmanager
async def session():
    """Read-only Docker mounts and CPU limits match the pinned Qwen worker."""
    paths = local._mounts()
    paths["/opt/pinned_qwen.py"] = local.WORKER
    paths["/opt/qwen_worker.py"] = WORKER.resolve(strict=True)
    mounts = [f"--mount=type=bind,src={p},dst={d},readonly" for d, p in paths.items()]
    name = "aetheros-structured-" + uuid4().hex
    with TemporaryDirectory() as home:
        cid = local._control(home, "create", "--interactive", "--pull=never", "--name", name,
                             "--network=none", "--read-only", "--user=65532:65532", "--cap-drop=ALL",
                             "--security-opt=no-new-privileges", "--log-driver=none", "--pids-limit=192",
                             "--memory=12g", "--memory-swap=12g", "--cpus=8", "--workdir=/tmp",
                             "--tmpfs=/tmp:" + local.TMPFS, *mounts, "--entrypoint", local.PYTHON,
                             local.q.IMAGE, *local.CMD).decode()
        require(re.fullmatch("[a-f0-9]{64}", cid), "invalid inference identity")
        proc = None
        try:
            item, = parse_protocol_json(local._control(home, "container", "inspect", cid))
            local._check(item, cid, paths)
            proc = await asyncio.create_subprocess_exec(
                *local._command(home, "start", "--attach", "--interactive", cid),
                stdin=asyncio.subprocess.PIPE, stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.DEVNULL, env=local.DOCKER_ENV, limit=local.LIMIT)
            ready = parse_protocol_json(await asyncio.wait_for(proc.stdout.readline(), 100))
            require(ready["manifest"] == local.q.PIN, "unexpected model")
            record = dict(session_sha256=digest(cid.encode()), version=ready["version"])

            async def complete(prompt):
                raw = canonical_json(payload(prompt)).encode() + b"\n"
                require(len(raw) <= 65536, "oversized request")
                start = monotonic_ns()
                proc.stdin.write(raw)
                await proc.stdin.drain()
                data = await asyncio.wait_for(proc.stdout.readline(), 300)
                reply = parse_protocol_json(data)
                return inspect(reply, prompt, ready["version"], (monotonic_ns()-start)//1_000_000)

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
