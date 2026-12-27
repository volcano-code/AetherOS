"""Audit actual browser receipts. History comparisons and synthetic interactions stay separate."""

from uuid import UUID

from aetheros.testing.backend import DockerTestBackend
from aetheros.workbench import native_jobs, native_snapshot, native_tests as nt
from aetheros.workbench.local_repository import Repository
from . import admit_catalog as catalog
from .admission import require
from .admit_runner import fingerprint

CASES = {c.key: c for c in catalog.CASES if c.key in {"H1", "H2", "D1", "D2"}}
HUMAN_FILES = {"filesize", "i18n", "lists", "time", "number"}


def _run(row, seen, environment, source):
    backend = DockerTestBackend(nt.PYTEST_IMAGE, limits=nt.LIMITS).digest
    require(
        row["exited"] is True
        and row["cleaned"] is True
        and row["backend"] == backend
        and row["image"] == nt.PYTEST_IMAGE
        and row["environment"] == environment
        and row["source"] == source
        and row["run"] not in seen
        and str(UUID(row["run"])) == row["run"]
        and type(row["duration_ms"]) is int
        and row["duration_ms"] >= 0,
        "unconfirmed or reused native run",
    )
    seen.add(row["run"])
    if row["status"] == "completed":
        require(
            row["skipped"] == 0
            and type(row["total"]) is int
            and row["total"] > 0
            and type(row["failed"]) is int
            and 0 <= row["failed"] <= row["total"]
            and row["suite"]
            and row["outcomes"]
            and row["pytest"],
            "invalid native counts",
        )


def _native(row, seen, *, pair=True):
    p, a = row["plan"], row["attempt"]
    require(
        row["width"] in (375, 1440)
        and p["binding"] == fingerprint({k: v for k, v in p.items() if k != "binding"})
        and p["image"] == nt.PYTEST_IMAGE
        and p["environment"] == nt.environment_id(p)
        and p["runs"] == (2 if pair else 1)
        and a["receipt"] == fingerprint([p, a["before"], a.get("after"), row["status"]]),
        "unbound test record",
    )
    b, ref = a["before"], a.get("after")
    _run(b, seen, p["environment"], p["original"])
    if b["status"] != "completed":
        require(not ref, "unexpected second run")
        outcome = b["status"]
    elif pair:
        require(ref, "missing reference")
        _run(ref, seen, p["environment"], p["comparison"])
        outcome = nt.verdict(b, ref)
    else:
        require(not ref and p["revision"] == p["parent_revision"], "not a single version")
        outcome = "baseline_failed" if b["failed"] else "unreproduced"
    require(row["status"] == outcome, "incorrect outcome")
    return outcome


def file_for(case):
    return catalog.CONTRACTS[case.repository].NATIVE[case.key][0].split("::")[0]


def _comparison(row, key, suite, seen, expected, *, missing=None):
    case, p = CASES[key], row["plan"]
    require(
        p["parent_revision"] == case.parent.commit
        and p["revision"] == case.fixed.commit
        and p["original"] != p["comparison"]
        and p["suite"] == suite
        and _native(row, seen) == expected,
        "wrong historical pair",
    )
    before = row["attempt"]["before"]
    if missing:
        require(before["missing"] == missing, "wrong missing dependency")
    if expected == "reproduced":
        require(
            set(before["failures"]) & set(catalog.CONTRACTS[case.repository].NATIVE[key]),
            "different known failure",
        )
    return before


def check_native(data):
    require(
        data["scope"] == "historical_reproduction_only"
        and data["targeted"].keys() == data["directories"].keys() == CASES.keys()
        and set(data["humanize_files"]) == {"H1", "H2"}
        and [r["width"] for r in data["without_click"]] == [375, 1440],
        "native coverage",
    )
    seen, complete, blocked, modules = set(), [], {}, {}
    for k, case in CASES.items():
        focused = data["targeted"][k]
        targeted = _comparison(focused, k, file_for(case), seen, "reproduced")
        entire = data["directories"][k]
        if k.startswith("D"):
            before = _comparison(entire, k, "tests", seen, "reproduced")
            require(
                before["total"] >= targeted["total"] and before["failures"] == targeted["failures"],
                "directory and file disagree",
            )
            complete.append(k)
            continue
        _comparison(entire, k, "tests", seen, "dependency_missing", missing="benchmark")
        blocked[k] = "benchmark"
        rows = data["humanize_files"][k]
        require(rows.keys() == HUMAN_FILES, "incomplete functional files")
        total = failed = 0
        for name, row in rows.items():
            path = f"tests/test_{name}.py"
            result = "reproduced" if path == file_for(case) else "unreproduced"
            b = _comparison(row, k, path, seen, result)
            require(
                row["plan"]["tests"] == entire["plan"]["tests"]
                and row["plan"]["dependencies"] == entire["plan"]["dependencies"]
                and row["plan"]["catalogs"] > 0,
                "functional environment changed",
            )
            total += b["total"]
            failed += b["failed"]
        require(failed == targeted["failed"], "failure count drift")
        modules[k] = dict(files=len(rows), total=total, failed=failed)
    for row in data["without_click"]:
        _comparison(row, "D1", file_for(CASES["D1"]), seen, "dependency_missing", missing="click")
        require(not row["plan"]["dependencies"], "not a missing-click control")
    return dict(
        reproduced=list(CASES),
        repositories=len({c.repository.name for c in CASES.values()}),
        directory_pass=complete,
        blocked=blocked,
        humanize_modules=modules,
        isolated_runs=len(seen),
        generation_calls=0,
    )


def check_sources(data, root, human, dotenv):
    """Reconstruct the authorized snapshots using original local media. Never execute tests here."""
    check_native(data)
    verified = 0
    for k, case in CASES.items():
        folder = case.repository.directory(root)
        specs = [str(folder) + "::" + r.commit for r in (case.parent, case.fixed)]
        a, b = (Repository.open(spec) for spec in specs)

        def verify(deps, rows):
            registry = native_snapshot.Registry({a.key: specs[0], b.key: specs[1]}, [a, b], deps)
            for row in rows:
                p = row["plan"]
                require(
                    native_jobs.preview(registry, p) == p,
                    "source, test, config or dependency drift",
                )
            return len(rows)

        deps = (
            []
            if k.startswith("H")
            else [str(root / "click.git") + "::" + catalog.CLICK_BASE.commit]
        )
        verified += verify(deps, [data["targeted"][k]])
        path = human if k.startswith("H") else dotenv
        entire = data["directories"][k]
        checksum = entire["plan"]["dependencies"][-1]["revision"]
        verified += verify(
            deps + [str(path) + "::sha256:" + checksum],
            [entire, *data["humanize_files"].get(k, {}).values()],
        )
        if k == "D1":
            verified += verify([], data["without_click"])
    return dict(verified_snapshots=verified, execution=False)


def _page(page, seen):
    rows = page["tasks"]
    require(
        page["exit_after_no_tests"] == "denied"
        and page["supplement_created_new_record"]
        and page["original_tree_preserved"]
        and page["normal_layout"]
        and page["incorrect_fix_claims"] == 0,
        "unsafe state or layout",
    )
    for k, state in (
        ("static", "static_only"),
        ("supplement", "ambiguous"),
        ("clear", "located"),
        ("unlocated", "not_located"),
    ):
        item = rows[k]
        require(
            item["state"] == item["signal"] == state
            and item["role"] == "bge"
            and item["locator_only"]
            and item["mcp_calls"] == item["tokens"] == 0
            and item["decision"] is None
            and item["policy"] == "R4-21",
            "wrong locator outcome",
        )
    initial, supplement = rows["supplement"], rows["clear"]
    before, after = initial["resolution"], supplement["resolution"]
    require(
        initial["revision"] == supplement["revision"]
        and initial["binding"] != supplement["binding"]
        and before["documents"] == after["documents"]
        and before["input_sha256"] != after["input_sha256"]
        and before["matched"] == 2
        and not any(c["selected"] for c in before["candidates"])
        and after["matched"] == 1
        and [c["path"] for c in after["candidates"] if c["selected"]] == ["b.py"],
        "unresolved tie or overwritten record",
    )
    review = rows["no-tests"]
    require(
        review["state"] == "review"
        and review["signal"] == "public_pass"
        and review["test_problem"] == "no_tests"
        and review["approval"] is None
        and review["decision"]["origin"] == "model"
        and review["tokens"] > 0,
        "public result presented as repository verification",
    )
    for status in ("timed_out", "unreproduced"):
        row = page["single"][status]
        require(
            row["width"] == page["width"]
            and _native(row, seen, pair=False) == status
            and row["plan"]["fixtures"] == 1
            and "::TestUnits::" in row["plan"]["suite"],
            "wrong native method outcome",
        )


def check_browser(data, native):
    from .eighteen import MODEL
    from aetheros.workbench.decision_events import counts

    widths = [p["width"] for p in data["pages"]]
    require(
        data["scope"] == "synthetic_workbench_walkthrough"
        and data["human_participants"] == 0
        and widths == [375, 1440] == [r["width"] for r in native["without_click"]],
        "incomplete browser paths",
    )
    seen = set()
    for page in data["pages"]:
        _page(page, seen)
    invoice = data["invoice"]
    proposal, cli = invoice["review"], invoice["cli"]
    decision = proposal["decision"]
    require(
        proposal["state"] == "review"
        and proposal["role"] == "q8"
        and proposal["approval"]
        and proposal["revision"] == cli["revision"]
        and proposal["signal"] == "public_pass"
        and decision == cli["decision"]
        and cli["model"] == MODEL.pin
        and cli["scope"] == "public_only"
        and decision["policy"] == cli["policy"] == proposal["policy"] == "R4-21"
        and decision["input_sha256"] == proposal["resolution"]["input_sha256"]
        and decision["status"] == "public_pass"
        and decision["origin"] == "model"
        and decision["counts"] == counts(cli["events"])
        and decision["counts"]["model_executions"]
        and proposal["tokens"]
        == sum(e["usage"]["total_tokens"] for e in cli["events"] if e["origin"] == "model")
        and decision["patch"] == fingerprint(invoice["diff"])
        and invoice["download_equal"]
        and invoice["original_tree_preserved"]
        and not invoice["independent_assessment"],
        "unmatched CLI, patch or execution scope",
    )
    before, after = invoice["before"], invoice["after"]
    for row in (before, after):
        _run(row, seen, proposal["approval"], row["source"])
    require(
        before["source"] != after["source"]
        and nt.verdict(before, after) == "reproduced"
        and invoice["status"] == "passed",
        "incorrect tested proposal",
    )
    return dict(
        widths=widths,
        human_participants=0,
        matched_decision=True,
        independent_assessment=False,
        invoice_tokens=proposal["tokens"],
        repository_tests=before["total"],
        screenshots=len(data["screenshots"]),
    )
