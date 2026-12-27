"""Bind deployment evidence to the development ablation before prospective evaluation."""

from dataclasses import asdict
from hashlib import file_digest
import os
from pathlib import Path
import re
from shutil import disk_usage

from aetheros.integrations.hermes.workspace_client import parse_protocol_json
from aetheros.workbench import local_deployment as local
from . import repair_study, study_protocol as study, study_score
from .admission import require
from .admit_runner import fingerprint
from .snapshot import digest
from .twenty import load

EV = study.EV.parent / "r4-24"
Q8 = study.eighteen.MODEL
SHA = re.compile(r"[0-9a-f]{64}")


def coder(tags):
    result = []
    for name, pin in sorted(tags.items()):
        try:
            local.models.Profile("coder", name, pin)
        except ValueError:
            continue
        result.append(name)
    return result


def _expected(body, profile):
    require(digest(body) == profile.pin and len(body) < 1024**2, "changed manifest")
    data = parse_protocol_json(body)
    items = [data["config"], *data["layers"]]
    require(
        data["schemaVersion"] == 2
        and 1 < len(items) <= 32
        and any(m["mediaType"] == "application/vnd.ollama.image.model" for m in data["layers"])
        and all(
            type(m["size"]) is int
            and m["size"] > 0
            and re.fullmatch("sha256:[0-9a-f]{64}", m["digest"])
            for m in items
        ),
        "invalid manifest",
    )
    return [dict(size=m["size"], sha256=m["digest"][7:]) for m in items]


def check_layers(record, profile):
    items = _expected(record["manifest"].encode(), profile)
    require(record["digests"] == items, "layer mismatch")
    return sum(m["size"] for m in items)


def layers(root, profile):
    base = Path(root).resolve(strict=True)
    manifest = base / local.models.eleven_model.manifest(profile.name)
    require(
        manifest.resolve(strict=True) == manifest
        and manifest.is_file()
        and manifest.stat().st_size < 1024**2,
        "unsafe manifest",
    )
    body = manifest.read_bytes()
    measured = []
    for item in _expected(body, profile):
        layer = base / "blobs" / ("sha256-" + item["sha256"])
        require(layer.resolve(strict=True) == layer and layer.is_file(), "unsafe layer")
        with layer.open("rb") as f:
            require(os.fstat(f.fileno()).st_size == item["size"], "layer size mismatch")
            value = file_digest(f, "sha256").hexdigest()
        require(value == item["sha256"], "changed layer")
        measured.append(dict(size=item["size"], sha256=value))
    return dict(manifest=body.decode(), digests=measured)


def verify_ready(record, profile):
    require(
        set(record) == {"profile", "session", "turn"} and record["profile"] == asdict(profile),
        "wrong readiness profile",
    )
    session = record["session"]
    turn = record["turn"]
    require(
        session["arm"] == profile.arm
        and session["exited"] is True
        and session["removed"] is True
        and SHA.fullmatch(session["session_sha256"])
        and session["version"] == turn["version"] == repair_study.VERSION,
        "unconfirmed session",
    )
    answer, error = local.models.transport(profile).verify(local.readiness(), turn, profile.arm)
    require(not error and answer == {"value": "9"}, "readiness check failed")


def resources(root):
    mem = {}
    for line in Path("/proc/meminfo").read_text().splitlines():
        key, _, v = line.partition(":")
        if key in ("MemTotal", "MemAvailable"):
            mem[key] = int(v.split()[0]) * 1024
    return dict(
        ram=mem["MemTotal"],
        available=mem["MemAvailable"],
        model_disk_free=disk_usage(root).free,
        workspace_free=disk_usage(Path.cwd()).free,
        container_limit=local.models.eleven_model.RAM * 1024**3,
    )


def capture(readiness_path):
    record = load(readiness_path)
    profile, root = local.validate(record)
    require(profile == Q8, "expected locked Qwen3")
    tags = local.inventory(root)
    readiness = {k: record[k] for k in ("profile", "turn", "session")}
    files = layers(root, profile)
    entry = dict(
        tags=tags,
        hardware=resources(root),
        readiness=readiness,
        layers=files,
        coder_candidates=coder(tags),
        network="none",
        downloads=0,
        paid_calls=0,
    )
    verify(entry)
    return entry


def verify(entry):
    require(
        set(entry)
        == {
            "tags",
            "hardware",
            "readiness",
            "layers",
            "coder_candidates",
            "network",
            "downloads",
            "paid_calls",
        }
        and entry["network"] == "none"
        and entry["downloads"] == entry["paid_calls"] == 0,
        "unknown deployment evidence",
    )
    tags = entry["tags"]
    require(
        tags.get(Q8.name) == Q8.pin
        and all(SHA.fullmatch(pin) for pin in tags.values())
        and coder(tags) == entry["coder_candidates"],
        "inventory mismatch",
    )
    verify_ready(entry["readiness"], Q8)
    size = check_layers(entry["layers"], Q8)
    hw = entry["hardware"]
    require(
        all(
            type(hw[k]) is int and hw[k] > 0
            for k in ("ram", "available", "model_disk_free", "workspace_free", "container_limit")
        )
        and hw["ram"] >= hw["available"]
        and hw["container_limit"] == local.models.eleven_model.RAM * 1024**3 >= size,
        "invalid capacity report",
    )


def select(table):
    return min(
        table,
        key=lambda k: (
            -table[k]["independent"],
            len(table[k]["lost"]),
            table[k]["total_tokens"],
            table[k]["model_ms"],
            k,
        ),
    )


def development():
    public, plan, batch, report = (
        load(study.EV / (s + ".json")) for s in ("public", "plan", "frozen", "report")
    )
    checksum = study_score.dev_verification(public, plan, batch, report)
    require(
        report["coverage_complete"] and len(report["registered"]) == 12,
        "incomplete development cohort",
    )
    cols = (
        "independent",
        "model",
        "rules",
        "requests",
        "static_rejects",
        "model_executions",
        "edit_requests",
        "direct_free",
        "constrained",
        "recovered",
        "total_tokens",
        "model_ms",
        "model_p95_ms",
    )
    table = {}
    for name, metrics in report["metrics"].items():
        solved = [k for k, row in report["rows"].items() if row["arms"][name]["independent"]]
        table[name] = dict(
            **{key: metrics[key] for key in cols},
            solved=solved,
            lost=sorted(set(report["historical"]["prior"]) - set(solved)),
        )
    return dict(
        report=checksum,
        seal=fingerprint(batch),
        plan=fingerprint(plan),
        tasks=plan["tasks"],
        table=table,
        winner=select(table),
    )


def lock(entry):
    verify(entry)
    choice = development()
    require(
        choice["winner"] == "agent" and not choice["table"]["agent"]["lost"],
        "reassess main strategy",
    )
    spec = load(study.EV / "plan.json")
    require(
        spec["profile"] == asdict(Q8) and spec["sources"] == study.sources(),
        "development source drift",
    )
    return dict(
        readiness=fingerprint(entry),
        coder=dict(
            status="not_run",
            reason="no_local_coder_weights"
            if not entry["coder_candidates"]
            else "no_verified_pair",
            independent=None,
        ),
        development=choice,
        arms=["pure", "rules", "agent"],
        primary=choice["winner"],
        scoring="all submitted candidates sealed before opening controls",
        limits={
            key: spec[key]
            for key in (
                "profile",
                "local_version",
                "options",
                "limits",
                "requests",
                "shard_size",
                "session",
                "sources",
                "vectors",
                "stop",
            )
        },
        reserve=load(study.EV / "reserve.json")["public"],
    )


def verify_prospective(registration, decision):
    require(
        decision["primary"] == registration["primary"] == "agent"
        and decision["arms"] == registration["arms"]
        and registration["scope"] == "blind"
        and registration["target"] == 24
        and decision["reserve"] == registration["public"]
        and all(registration[k] == v for k, v in decision["limits"].items()),
        "conditions changed",
    )
