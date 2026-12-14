#!/usr/bin/env python3
"""Freeze seven public conditions, nominate once, and score at most one private comparison."""

from hashlib import sha256
import json
import os
from pathlib import Path
import platform
import re
import signal
import stat
import subprocess
import sys
from tempfile import TemporaryDirectory

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from aetheros.integrations.hermes.workspace_client import parse_protocol_json  # noqa: E402
from aetheros.retrieval.v2.corpus import require  # noqa: E402
from aetheros.retrieval.v2.decision import select  # noqa: E402
from scripts import aetheros_retrieval_v2 as v2, aetheros_retrieval_split as split  # noqa: E402
from scripts.aetheros_retrieval_v2 import digest, encode, read  # noqa: E402
from scripts.ci import ablation_worker as worker, paired_judge as judge  # noqa: E402
from scripts.ci import paired_container as container, paired_report as report  # noqa: E402


EVIDENCE = ROOT / "docs/evidence/r2-04"
HOST = (
    "scripts/aetheros_retrieval_ablation.py", "scripts/aetheros_retrieval_v2.py",
    "scripts/aetheros_retrieval_split.py", "scripts/ci/paired_container.py",
    "scripts/ci/paired_judge.py", "scripts/ci/paired_report.py", "aetheros/retrieval/benchmark.py",
    "aetheros/retrieval/v2/corpus.py", "aetheros/retrieval/v2/scoring.py",
    "aetheros/retrieval/v2/split.py", "aetheros/retrieval/v2/decision.py",
)
OPTIONS = {"image_id": v2.IMAGE, "models": v2.MODELS, "ollama": v2.OLLAMA}
INPUTS = ("setup.json", "development.json", "freeze.json")


def _save(path, data):
    blob = encode(data) + b"\n"
    require(len(blob) <= v2.LIMIT)
    with path.open("xb") as stream:
        stream.write(blob)
        stream.flush()
        os.fchmod(stream.fileno(), 0o400)
        os.fsync(stream.fileno())
    judge.sync_directory(path.parent)
    return sha256(blob).hexdigest()


def _cpu():
    return next(line.partition(":")[2].strip() for line in Path("/proc/cpuinfo").read_text().splitlines()
                if line.startswith("model name"))


def _runtime(dense):
    _, meta = container._mounts(**OPTIONS, dense=dense, workers=container.ABLATION)
    return meta


def _setup(commit, cpu, python, runtime):
    require(re.fullmatch("[0-9a-f]{40}", commit) and 0 < len(cpu) <= 160 and cpu.isprintable()
            and re.fullmatch(r"3\.\d+\.\d+", python))
    require(set(runtime) == {"image_id", "worker_sha256", "ollama_sha256", "libraries"}
            and runtime["image_id"] == v2.IMAGE
            and runtime["worker_sha256"] == container.worker_digest(container.ABLATION)
            and re.fullmatch("[0-9a-f]{64}", runtime["ollama_sha256"]))
    libs = runtime["libraries"]
    require(len(libs) >= 2 and "libggml-base.so.0" in libs and all(
        re.fullmatch(r"libggml-(?:base\.so\.0|cpu[\w-]*\.so)", name)
        and re.fullmatch("[0-9a-f]{64}", value) for name, value in libs.items()))
    return {
        "version": 1, "commit": commit, "cpu": cpu, "host_python": python, "runtime": runtime,
        "host_sha256": container.worker_digest(HOST), "profile": v2.profile(True),
        "commitment": split.check("check")["commitment"], "methods": worker.ALL,
        "rerank": {"P": "normalized RRF - 1/5 max Jaccard, NFKC casefold words",
                   "E": "stop before first subsequent normalized RRF < 1/2"},
        "selection": ["eligible", "full_families", "full_queries", "macro_recall", "precision",
                      "lower_warm_p95", "lower_context_bytes", "LFDHPE"],
        "gate": {"p95_us_max": 200000, "min_gain_pp": 5, "baseline": "S",
                 "rule": "protocol section 4", "missing_precision": "ineligible"},
        "holdout": {"passes": 1, "warm_rounds": 0, "judge_timeout_s": 30,
                    "failure": "retain zero recall slots, no retries"},
    }


def _record(setup, raw, costs=None):
    expected = _setup(*(setup[k] for k in ("commit", "cpu", "host_python", "runtime")))
    require(encode(setup) == encode(expected))
    results = report.evaluate(raw, dense=True, ablation=True, scoring_ns=costs)
    selection = select(results["summary"], results["timing"])
    record = {"setup_sha256": digest(setup), "profile": setup["profile"], "trial": raw,
              **results, "selection": selection}
    return {**record, "sha256": digest(record)}


def freeze(setup, dev):
    method = dev["selection"]["candidate"]
    return {"version": 1, "setup_sha256": digest(setup), "development_sha256": digest(dev),
            "commit": setup["commit"], "commitment": setup["commitment"],
            "candidate": method, "development_p95_us": dev["timing"][method]["warm_us"]["p95"],
            "selection": dev["selection"], "holdout": setup["holdout"]}


def replay(folder):
    setup, dev, frozen = (read(folder / name) for name in INPUTS)
    rebuilt = _record(setup, dev["trial"], dev["scoring_ns"])
    require(encode(rebuilt) == encode(dev) and encode(frozen) == encode(freeze(setup, rebuilt)))
    return setup, dev, frozen


def measure(folder):
    require(not folder.resolve().is_relative_to(ROOT))
    folder.mkdir(mode=0o700)
    setup = _setup(v2._commit(), _cpu(), platform.python_version(), _runtime(True))
    _save(folder / "setup.json", setup)
    data, runtime = container.run(report.payload(report.development()), dense=True,
                                  plan=worker.ALL, **OPTIONS)
    require(setup["runtime"] == runtime and setup["commit"] == v2._commit())
    dev = _record(setup, parse_protocol_json(data))
    _save(folder / "development.json", dev)
    _save(folder / "freeze.json", freeze(setup, dev))
    return replay(folder)


def _verify_aggregate(result, frozen, name):
    stats = {key: result[key] for key in ("summary", "pairs")}
    expected = judge.aggregate(stats, frozen, result["rankings_sha256"], split_name=name)
    require(encode(expected) == encode(result))
    return expected


def _claim(private, frozen):
    # Only the original, owner-only custodial directory carries the one-use receipt.
    require(private.is_absolute() and private.resolve(strict=True) == private
            and not private.is_relative_to(ROOT) and private.is_file()
            and not any(os.path.lexists(p / ".git") for p in private.parents))
    parent = private.parent.stat()
    require(parent.st_uid == os.geteuid() and stat.S_IMODE(parent.st_mode) == 0o700)
    directory = private.parent / ("paired-" + frozen["commitment"]["sha256"])
    directory.mkdir(mode=0o700)
    judge.sync_directory(private.parent)
    _save(directory / "opened.json", {"freeze_sha256": digest(frozen)})
    return directory


def _project(private, lock):
    # The committed bytes were screened at sealing. Project without scoring or
    # consulting any annotations. Only the separate post-commit judge decodes gold.
    data = split.read_private(private)
    require(sha256(data).hexdigest() == lock["sha256"])
    batch = parse_protocol_json(data)
    require(batch["split"] == "holdout" and len(batch["families"]) == 12)
    return report.payload(batch["families"])


def _judge(job):
    result = subprocess.run(
        [sys.executable, "-IB", str(ROOT / "scripts/ci/paired_judge.py")],
        input=encode(job), stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, check=True,
        timeout=30, env={"LANG": "C.UTF-8"}, cwd=ROOT,
    )
    require(len(result.stdout) <= 16384)
    return parse_protocol_json(result.stdout)


def _compare(folder, frozen, payload, runtime, private=None):
    candidate = frozen["candidate"]
    raw, meta = container.run(payload, plan="S" + candidate, dense=candidate in worker.DENSE,
                              **OPTIONS)
    data = parse_protocol_json(raw)
    require(runtime == meta and set(data) == {"rankings"})
    judge.check_slots(data["rankings"], candidate)
    path = folder / "rankings.json"
    checksum = _save(path, {"freeze_sha256": digest(frozen), **data})
    # No label file is given to the independent process until this durable write.
    job = {"rankings": str(path), "rankings_sha256": checksum, "freeze": frozen,
           "private_file": None if private is None else str(private)}
    result = _judge(job)
    require(result["rankings_sha256"] == checksum == sha256(path.read_bytes()).hexdigest())
    return _verify_aggregate(result, frozen, "development" if private is None else "holdout")


def _ready(setup, frozen):
    candidate = frozen["candidate"]
    require(candidate != "S" and setup["cpu"] == _cpu()
            and setup["host_python"] == platform.python_version())
    dense = candidate in worker.DENSE
    expected = setup["runtime"].copy()
    if not dense:
        expected.update(ollama_sha256=None, libraries={})
    require(expected == _runtime(dense))
    return expected


def rehearse(setup, dev, frozen):
    runtime = _ready(setup, frozen)
    with TemporaryDirectory() as tmp:
        result = _compare(Path(tmp), frozen, report.payload(report.development()), runtime)
        saved = read(Path(tmp) / "rankings.json")
        for pair, slots in zip(saved["rankings"], dev["trial"]["slots"], strict=True):
            for m, slot in pair.items():
                require(slot["status"] == "ok" and slot["digest"] == slots[m]["digest"])
    for method, stats in result["summary"].items():
        expected = dev["summary"][method].copy()
        expected.pop("vs_symbol")
        require(stats == expected)
    return result


def _check_freeze_commit(setup):
    head = v2._commit()

    def git(*args):
        return subprocess.check_output(["git", *args], cwd=ROOT, text=True).strip()

    require(git("rev-parse", head + "^") == setup["commit"])
    changed = git("diff", "--name-only", setup["commit"], head).splitlines()
    require(set(changed) == {str((EVIDENCE / name).relative_to(ROOT)) for name in INPUTS})
    return head


def holdout(private):
    setup, _, frozen = replay(EVIDENCE)
    head = _check_freeze_commit(setup)
    runtime = _ready(setup, frozen)
    folder = _claim(private, frozen)
    payload = _project(private, frozen["commitment"])
    result = _compare(folder, frozen, payload, runtime, private)
    require(head == v2._commit())
    _save(folder / "aggregate.json", result)
    return result


def main(argv=None):
    parser = split._Parser(description=__doc__, allow_abbrev=False)
    commands = parser.add_subparsers(dest="command", required=True)
    commands.add_parser("measure").add_argument("--output-dir", required=True, type=Path)
    for name in ("replay", "rehearse", "verify"):
        commands.add_parser(name).add_argument("--dir", type=Path, default=EVIDENCE)
    commands.add_parser("holdout", allow_abbrev=False).add_argument("--private-file", type=Path,
                                                                   required=True)
    try:
        args = parser.parse_args(argv)
        signal.signal(signal.SIGTERM, v2._terminate)
        if args.command == "holdout":
            result = holdout(args.private_file)
        else:
            setup, dev, frozen = (measure(args.output_dir) if args.command == "measure"
                                  else replay(args.dir))
            if args.command == "rehearse":
                result = rehearse(setup, dev, frozen)
            elif args.command == "verify":
                result = _verify_aggregate(read(args.dir / "aggregate.json"), frozen, "holdout")
            else:
                result = frozen
        print(json.dumps(result, sort_keys=True, indent=2, allow_nan=False))
        return 0
    except (Exception, KeyboardInterrupt):
        print(json.dumps({"status": "blocked"}))
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
