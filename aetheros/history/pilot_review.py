"""Grade an exact batch, export passing patches and replay without inference."""

from uuid import UUID

from aetheros.integrations.hermes.workspace_client import parse_protocol_json
from aetheros.ledger.models import canonical_json
from .pilot import TASKS
from .pilot_batch import save, validate, write_new
from .pilot_files import verify_export
from .snapshot import digest


def require(condition, message):
    if not condition:
        raise ValueError(message)


def summary(rows, results):
    require([r["id"] for r in rows] == [r["id"] for r in results] ==
            [t.slug for t in TASKS], "incorrect denominator")
    turns = [turn for row in rows for turn in row["turns"]]
    usage = {k: sum(t["metrics"]["usage"][k] for t in turns)
             for k in ("prompt_tokens", "completion_tokens", "total_tokens")}
    return dict(tasks=len(rows), located=sum("lines" in r for r in rows),
                proposed=sum(r["status"] == "proposed" for r in rows),
                passed=sum(r["status"] == "passed" for r in results),
                local_calls=len(turns), paid_calls=0, usage=usage,
                proposal_ms=sum(row["elapsed_ms"] + row.get("recovery_ms", 0) for row in rows),
                provider_ms=sum(t["metrics"]["provider_ms"] for t in turns))


def equivalent(row):
    return {key: val for key, val in row.items() if key not in ("run_id", "duration_ms")}


def measure(task, repo, row, patch, *, export=None, bundle=None):
    def grade(module, original=False):
        return [task.assess(repo, module, key, original)
                for key in ("development", "independent")]

    with task.checkout(repo) as (root, tree):
        require(tree == task.tree, "wrong parent")
        before = grade((root / task.target).read_bytes(), original=True)
        license_data = (root / task.license_path).read_bytes()
    require(all(v["matched"] < v["total"] for v in before), "unreproduced defect")
    result = dict(id=task.slug, status=row["status"], before=before)
    if patch is None:
        return result
    require(digest(patch) == row["patch_sha256"], "unapproved patch")

    def apply(raw):
        with task.checkout(repo, raw) as (root, tree):
            module = (root / task.target).read_bytes()
            require(tree != task.tree and digest(module) == row["candidate_sha256"],
                    "wrong candidate")
            return tree, grade(module)

    tree, after = apply(patch)
    result.update(candidate_tree=tree, after=after)
    if not all(v["matched"] == v["total"] for v in after):
        return dict(result, status="failed_checks")
    if export:
        # Stage in a separate directory. Only a complete receipt denotes a verified export.
        folder = export / task.slug
        folder.mkdir(mode=0o700)
        write_new(folder / "fix.patch", patch)
        write_new(folder / task.license_path, license_data)
        bundle = export
    if bundle:
        folder = bundle / task.slug
        require((folder / task.license_path).read_bytes() == license_data, "wrong license")
        raw = (folder / "fix.patch").read_bytes()
        require(raw == patch, "export mismatch")
    else:
        raw = patch
    clean_tree, clean = apply(raw)
    require(tree == clean_tree and [equivalent(v) for v in after] ==
            [equivalent(v) for v in clean], "fresh review diverged")
    return dict(result, status="passed", clean=clean)


def check_observations(results):
    identities = set()
    for result in results:
        for group in ("before", "after", "clean"):
            for row in result.get(group, []):
                run_id = UUID(row["run_id"])
                require(run_id not in identities and run_id.version == 4, "duplicate run")
                identities.add(run_id)
                require(type(row["duration_ms"]) is int and row["duration_ms"] >= 0,
                        "invalid elapsed time")


def review(repos, folder, approved, export):
    frozen = parse_protocol_json((folder / "frozen.json").read_bytes())
    prepared = validate(frozen, repos, approved, folder)
    export.mkdir(mode=0o700)
    results = []
    for task, row, patch in prepared:
        result = measure(task, repos[task.repo], row, patch, export=export)
        save(export / (task.slug + ".json"), result)
        results.append(result)
    check_observations(results)
    report = dict(batch_sha256=approved, scope="offline_only", network="none",
                  approval="assistant_digest", frozen=frozen, results=results,
                  summary=summary(frozen["proposals"], results))
    save(export / "report.json", report)
    verify_export(export, report)
    return report["summary"]


def stable(results):
    return [{key: [equivalent(row) for row in value] if key in ("before", "after", "clean")
             else value for key, value in result.items()} for result in results]


def verify(repos, report, approved, bundle=None):
    require(set(report) == {"batch_sha256", "scope", "network", "approval", "frozen",
                            "results", "summary"} and report["scope"] == "offline_only"
            and report["network"] == "none" and report["approval"] == "assistant_digest"
            and approved == report["batch_sha256"], "wrong review scope")
    prepared = validate(report["frozen"], repos, approved)
    if bundle:
        verify_export(bundle, report)
    check_observations(report["results"])
    actual = [measure(t, repos[t.repo], row, patch, bundle=bundle)
              for t, row, patch in prepared]
    check_observations(actual)
    require(canonical_json(stable(actual)) == canonical_json(stable(report["results"])),
            "grade mismatch")
    counts = summary(report["frozen"]["proposals"], actual)
    require(canonical_json(counts) == canonical_json(report["summary"]), "summary mismatch")
    return dict(status="verified", model_calls=0, original_batch=counts)
