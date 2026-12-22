"""Pre-register, run and replay the six known historical regressions. No model import or call."""

from dataclasses import asdict
import json
from pathlib import Path
import re
from uuid import UUID

from aetheros.ledger.models import canonical_json
from aetheros.testing.backend import DockerTestBackend
from .admit_catalog import CASES, CLICK_BASE, CONTRACTS, DOTENV, DOTENV_IMAGE, PYTEST_IMAGE, VERSION
from .admit_runner import envelope, exercise, fingerprint, hashes, prepare
from .snapshot import digest

SUITES = ("native", "independent")
PASSES = (1, 2)


def require(condition, message):
    if not condition:
        raise ValueError(message)


def save_new(path, obj):
    with path.open("x", encoding="utf-8") as output:
        json.dump(obj, output, ensure_ascii=False, indent=2, allow_nan=False)
        output.write("\n")


def freeze(root, pytest_image=PYTEST_IMAGE, dotenv_image=DOTENV_IMAGE):
    entries = []
    for case in CASES:
        image = dotenv_image if case.repository == DOTENV else pytest_image
        spec, *_ = prepare(case, root, image)
        entries.append(spec)
    return dict(version=VERSION, scope="upstream_regressions", network="none",
                passes=list(PASSES), dependency_click=asdict(CLICK_BASE), cases=entries)


def check_plan(plan, approved):
    require(fingerprint(plan) == approved, "unapproved protocol")
    require(plan["version"] == VERSION and plan["scope"] == "upstream_regressions"
            and plan["network"] == "none" and plan["passes"] == list(PASSES)
            and plan["dependency_click"] == asdict(CLICK_BASE), "unexpected protocol")
    for case, spec in zip(CASES, plan["cases"], strict=True):
        recipe = CONTRACTS[case.repository]
        issue = recipe.ISSUE[case.key]
        independent = {**envelope(()), "independent.py": recipe.DRIVER[case.key].encode()}
        require(canonical_json(spec["case"]) == canonical_json(asdict(case))
                and spec["selectors"] == list(recipe.NATIVE[case.key])
                and spec["negative_control"] == recipe.NOTE[case.key]
                and spec["issue"] == issue and spec["issue_sha256"] == digest(issue.encode())
                and spec["independent_sha256"] == fingerprint(
                    [hashes(independent), recipe.EXPECTED[case.key]])
                and spec["backend_digest"] == DockerTestBackend(spec["image"]).digest,
                "changed admission contract")


def variants_for(case):
    partial = ["only_" + Path(name).stem for name in case.edits] if len(case.edits) > 1 else []
    return ["parent", "fixed", "wrong", *partial]


def schedule(case):
    return [(rep, variant, suite) for rep in PASSES for variant in variants_for(case)
            for suite in SUITES]


def stable(row):
    return {k: v for k, v in row.items() if k not in ("pass", "duration_ms", "run_id")}


def summarize(plan, rows):
    """Rebuild the full denominator, including the ineligible multi-file control."""
    ids, groups = set(), []
    for case, spec, group in zip(CASES, plan["cases"], rows, strict=True):
        require(group["id"] == case.key, "changed case order")
        first = {}
        for key, observation in zip(schedule(case), group["runs"], strict=True):
            rep, variant, suite = key
            require((observation["pass"], observation["variant"], observation["suite"]) == key,
                    "incomplete schedule")
            run_id = observation["run_id"]
            u = UUID(run_id)
            require(str(u) == run_id and u.version == 4 and run_id not in ids, "reused run")
            ids.add(run_id)
            fields = ("revision", "observed_sha256")
            if suite == "native":
                fields += ("collection_sha256",)
            require(all(re.fullmatch("[a-f0-9]{64}", observation[k]) for k in fields)
                    and type(observation["duration_ms"]) is int and observation["duration_ms"] >= 0
                    and type(observation["matched"]) is int and type(observation["total"]) is int
                    and 0 <= observation["matched"] <= observation["total"]
                    and observation["total"] > 0, "invalid receipt")
            if rep == 1:
                first[variant, suite] = stable(observation)
            else:
                require(first[variant, suite] == stable(observation), "repetition differs")
        variants = variants_for(case)
        require(set(spec["source_sha256"]) == set(variants)
                and len(set(spec["source_sha256"].values())) == len(variants), "source collision")
        scores = {}
        for suite in SUITES:
            require(len({first[v, suite]["total"] for v in variants}) == 1, "denominator changed")
            require(len({first[v, suite]["revision"] for v in variants}) == len(variants),
                    "variant missing from snapshot")
            if suite == "native":
                require(len({first[v, suite]["collection_sha256"] for v in variants}) == 1,
                        "collection changed")
            else:
                contract = CONTRACTS[case.repository]
                expected = contract.EXPECTED[case.key]
                require(first["fixed", suite]["total"] == len(expected)
                        and first["fixed", suite]["observed_sha256"] == fingerprint(expected),
                        "fixed observations differ")
            scores[suite] = {v: first[v, suite]["matched"] for v in variants}
            scores[suite]["total"] = first["fixed", suite]["total"]
        require(all(s["parent"] < s["total"] == s["fixed"] for s in scores.values()),
                "parent must fail and repair must pass both suites")
        require(scores["independent"]["wrong"] < scores["independent"]["total"],
                "wrong control not detected")
        for partial in variants[3:]:
            require(any(s[partial] < s["total"] for s in scores.values()),
                    "partial fix already sufficient, recheck scope")
        lane = "single_file" if len(case.edits) == 1 else "multi_file_only"
        groups.append(dict(id=case.key, status="verified", lane=lane, scores=scores))
    return dict(verified=len(groups), single_file=[g["id"] for g in groups if g["lane"] == "single_file"],
                multi_file=[g["id"] for g in groups if g["lane"] == "multi_file_only"],
                runs=len(ids), model_calls=0, results=groups)


def run(root, plan, approved, output):
    check_plan(plan, approved)
    # All inputs are pinned and prepared again before the first dispatch.
    tasks = []
    for case, expected in zip(CASES, plan["cases"], strict=True):
        prepared = prepare(case, root, expected["image"])
        require(fingerprint(prepared[0]) == fingerprint(expected), "inputs changed")
        tasks.append((case, prepared))
    output.mkdir(mode=0o700)

    def measure(pair):
        case, prepared = pair
        folder = output / case.key
        folder.mkdir(mode=0o700)
        receipts = []
        for rep, variant, suite in schedule(case):
            name = folder / f"{rep}-{variant}-{suite}"
            name.with_suffix(".started").touch(exist_ok=False)
            row = {"pass": rep, **exercise(case, prepared, variant, suite)}
            save_new(name.with_suffix(".json"), row)
            receipts.append(row)
        return dict(id=case.key, runs=receipts)

    # Do not overlap snapshot locks with Docker client process creation in other threads.
    # A failed dispatch leaves its marker and no subsequent job is started.
    groups = [measure(pair) for pair in tasks]
    summary = summarize(plan, groups)
    report = dict(protocol_sha256=approved, groups=groups, summary=summary)
    save_new(output / "report.json", report)
    return summary


def replay(plan, approved, report):
    check_plan(plan, approved)
    require(report["protocol_sha256"] == approved, "wrong report")
    summary = summarize(plan, report["groups"])
    require(canonical_json(report["summary"]) == canonical_json(summary), "summary mismatch")
    return summary
