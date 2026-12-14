#!/usr/bin/env python3
"""Measure or replay paired public retrieval. No service URL, credentials or holdout input."""

import argparse
from hashlib import sha256
import json
from pathlib import Path
import re
import signal
import sys

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from aetheros.integrations.hermes.workspace_client import parse_protocol_json  # noqa: E402
from aetheros.retrieval.v2.corpus import require  # noqa: E402
from scripts.aetheros_retrieval import _commit  # noqa: E402
from scripts.aetheros_retrieval_split import LOCK_SHA256  # noqa: E402
from scripts.ci import paired_bge as bge, paired_container as container  # noqa: E402
from scripts.ci import paired_report as reports, paired_worker as worker  # noqa: E402


IMAGE = "sha256:44cf1793efa7c7a476bb0f2cff81443f4a072c90c1cb127e2924933daa3e8c64"
MODELS = Path("/usr/share/ollama/.ollama/models")
OLLAMA = Path("/usr/local/bin/ollama")
LIMIT = 6 * 1024**2


def encode(data):
    return json.dumps(data, sort_keys=True, ensure_ascii=False, separators=(",", ":"),
                      allow_nan=False).encode()


def digest(data):
    return sha256(encode(data)).hexdigest()


def profile(dense):
    return {
        "split": "development", "lock_sha256": LOCK_SHA256, "candidate_limit": 5,
        "k": 3, "bytes": 1200, "rrf_constant": 60, "warm_rounds": worker.WARM_ROUNDS,
        "input": "raw issue and complete statement text", "cache": "documents per snapshot only",
        "embedding": None if not dense else {
            "name": bge.MODEL, "artifacts": bge.MODEL_FILES, "options": bge.OPTIONS,
            "probe": bge.PROBE, "dimension": bge.DIMENSION, "truncate": False,
            "vectors": "base64 little-endian float32 keyed by SHA-256 of UTF-8 input",
            "request_timeout_s": 30,
        },
        "timeout_s": container.TIMEOUT, "cpu_quota": 8, "memory_bytes": 6 * 1024**3,
        "network": "none", "generation_calls": 0,
    }


def build(raw, runtime, commit, cpu, *, dense, scoring_ns=None):
    require(re.fullmatch("[0-9a-f]{40}", commit) and type(cpu) is str
            and cpu.isprintable() and 0 < len(cpu) <= 160)
    require(set(runtime) == {"image_id", "worker_sha256", "ollama_sha256", "libraries"}
            and re.fullmatch("sha256:[0-9a-f]{64}", runtime["image_id"])
            and runtime["worker_sha256"] == container.worker_digest())
    libs = runtime["libraries"]
    if dense:
        require(type(runtime["ollama_sha256"]) is str
                and re.fullmatch("[0-9a-f]{64}", runtime["ollama_sha256"])
                and type(libs) is dict and "libggml-base.so.0" in libs and len(libs) >= 2
                and all(re.fullmatch(r"libggml-(?:base\.so\.0|cpu[\w-]*\.so)", name)
                        and re.fullmatch("[0-9a-f]{64}", value) for name, value in libs.items()))
    else:
        require(runtime["ollama_sha256"] is None and libs == {})
    result = reports.evaluate(raw, dense=dense, scoring_ns=scoring_ns)
    record = {"version": 1, "mode": "bge" if dense else "lexical", "commit": commit, "cpu": cpu,
              "profile": profile(dense), "runtime": runtime, "trial": raw, **result}
    record["sha256"] = digest(record)
    return record


def replay(record):
    require(type(record) is dict and record.get("mode") in ("bge", "lexical"))
    require(record.get("sha256") == digest({k: v for k, v in record.items() if k != "sha256"}))
    checked = build(record["trial"], record["runtime"], record["commit"], record["cpu"],
                    dense=record["mode"] == "bge", scoring_ns=record["scoring_ns"])
    require(encode(record) == encode(checked))
    return checked


def read(path):
    with path.open("rb") as stream:
        raw = stream.read(LIMIT + 1)
    require(len(raw) <= LIMIT)
    return parse_protocol_json(raw)


def measure(output, *, dense, image_id=IMAGE, models=MODELS, ollama=OLLAMA):
    require(not output.exists() and not output.is_symlink() and output.parent.is_dir()
            and not output.resolve().is_relative_to(ROOT))
    commit = _commit()
    cpu = next(line.partition(":")[2].strip() for line in Path("/proc/cpuinfo").read_text().splitlines()
               if line.startswith("model name"))
    data, runtime = container.run(reports.payload(reports.development()), dense=dense,
                                  image_id=image_id, models=models, ollama=ollama)
    record = build(parse_protocol_json(data), runtime, commit, cpu, dense=dense)
    replay(record)
    blob = encode(record) + b"\n"
    require(len(blob) <= LIMIT and commit == _commit())
    with output.open("xb") as target:
        target.write(blob)
    return record


def _terminate(*_):
    raise InterruptedError


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    for command in ("lexical", "compare"):
        run = commands.add_parser(command, help="run S/L/F" if command == "lexical"
                                  else "run S/L/F/D/H with pinned offline BGE-M3")
        run.add_argument("--output", type=Path, required=True)
        run.add_argument("--image-id", default=IMAGE)
        if command == "compare":
            run.add_argument("--models", type=Path, default=MODELS)
            run.add_argument("--ollama", type=Path, default=OLLAMA)
    commands.add_parser("replay", help="rebuild rankings without Docker or Ollama").add_argument(
        "--input", required=True, type=Path)
    args = parser.parse_args(argv)
    try:
        if args.command == "replay":
            report = replay(read(args.input))
        else:
            signal.signal(signal.SIGTERM, _terminate)
            report = measure(args.output, dense=args.command == "compare", image_id=args.image_id,
                             models=getattr(args, "models", MODELS),
                             ollama=getattr(args, "ollama", OLLAMA))
        out = {k: report[k] for k in ("status", "mode", "commit", "summary", "timing", "sha256")}
        print(json.dumps(out, sort_keys=True, indent=2))
        return int(report["status"] != "passed")
    except (Exception, KeyboardInterrupt) as error:
        if isinstance(error, TimeoutError):
            reason = "timeout"
        elif isinstance(error, (InterruptedError, KeyboardInterrupt)):
            reason = "cancelled"
        elif isinstance(error, FileNotFoundError):
            reason = "missing_local_file"
        else:
            reason = "invalid_evidence" if args.command == "replay" else "offline_run_failed"
        print(json.dumps({"status": "blocked", "reason": reason}))
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
