"""Run the existing isolated executor only on the eight separately screened fixtures."""

from concurrent.futures import ThreadPoolExecutor
from dataclasses import asdict

from aetheros.evaluation.catalog import _sha
from aetheros.evaluation.oracle import _grade_snapshot, _assess
from aetheros.testing.backend import DockerTestBackend
from .cases import CASES, screen

TEST_IMAGE = "sha256:5c801d7062c6effeeeb24f12f1865568c059304864377eabd9b786212a4588f8"
SUITES = ("development", "independent")
VARIANTS = ("before", "first", "reference", "equivalent")


def require(condition, code="invalid paired evidence"):
    if not condition:
        raise ValueError(code)


def grade(job):
    task, source, suite = job
    require(any(task is c.task for c in CASES) and suite in SUITES)
    return asdict(_grade_snapshot(task, source, DockerTestBackend(TEST_IMAGE), suite))


def validate_grade(task, source, suite, row):
    spec = _assess(task, suite, None)
    require(row.keys() == asdict(spec).keys() and row["suite_sha256"] == spec.suite_sha256
            and row["task"] == task.slug and row["suite"] == suite and row["total"] == spec.total
            and row["source_sha256"] == _sha(source) and row["run_id"]
            and row["backend_digest"] == DockerTestBackend(TEST_IMAGE).digest)
    if row["status"] in ("passed", "failed"):
        require(type(row["matched"]) is int and 0 <= row["matched"] <= spec.total
                and (row["matched"] == spec.total) == (row["status"] == "passed")
                and row["reason"] == ("all_matched" if row["status"] == "passed" else "assertion_mismatch"))
    else:
        require(row["status"] in ("blocked", "invalid") and row["matched"] is None)


def check_qa(rows):
    require(len(rows) == len(CASES) * len(VARIANTS) * 2)
    ids = set()
    for row, (task, kind, suite) in zip(rows, qa_jobs(), strict=True):
        validate_grade(task, getattr(task, kind), suite, row)
        require(row["run_id"] not in ids)
        ids.add(row["run_id"])
        expected = "failed" if kind == "before" or (kind == "first" and suite == "independent") else "passed"
        require(row["status"] == expected, task.slug + ":" + kind + ":" + suite + ":" + row["reason"])


def qa_jobs():
    return [(c.task, k, s) for c in CASES for k in VARIANTS for s in SUITES]


def qa():
    screen()
    with ThreadPoolExecutor(max_workers=1) as pool:
        rows = list(pool.map(grade, [(task, getattr(task, k), s) for task, k, s in qa_jobs()]))
    check_qa(rows)
    return rows
