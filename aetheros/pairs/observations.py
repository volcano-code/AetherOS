"""Second pass over the frozen sources, retaining only typed values from trusted drivers."""

from dataclasses import asdict

from aetheros.evaluation.oracle import _grade_snapshot
from aetheros.integrations.hermes.workspace_client import parse_protocol_json
from aetheros.ledger.models import canonical_json
from aetheros.testing.backend import DockerTestBackend
from .audit import outcomes, verify_scores
from .grade import SUITES, TEST_IMAGE, require


class _Observed(DockerTestBackend):
    def run(self, *, run_id, snapshot_root):
        result = super().run(run_id=run_id, snapshot_root=snapshot_root)
        self.record = result
        return result


def observe(batch, scores):
    evidence = []
    for (task, _, _, source), row in zip(batch, scores, strict=True):
        new = dict(row, grades={}, values={})
        if source is not None:
            for suite in SUITES:
                backend = _Observed(TEST_IMAGE)
                grade = _grade_snapshot(task, source, backend, suite)
                new["grades"][suite] = asdict(grade)
                if grade.status in ("passed", "failed"):
                    require(backend.record.run_id == grade.run_id)
                    data = parse_protocol_json(backend.record.stdout.encode())
                    new["values"][suite] = data["values"]
        evidence.append(new)
    verify_observations(batch, scores, evidence)
    return evidence


def verify_observations(batch, scores, evidence):
    sanitized = [{k: v for k, v in row.items() if k != "values"} for row in evidence]
    verify_scores(batch, sanitized)
    require(outcomes(scores) == outcomes(sanitized), "grade drift")
    previous = {g["run_id"] for row in scores for g in row["grades"].values()}
    missed = []
    for (task, _, _, _), row in zip(batch, evidence, strict=True):
        failures = {}
        require(set(row["values"]) == {k for k, v in row["grades"].items()
                                      if v["status"] in ("passed", "failed")})
        for suite, grade in row["grades"].items():
            require(grade["run_id"] not in previous)
            if suite not in row["values"]:
                continue
            examples = getattr(task, suite)
            values = row["values"][suite]
            require(type(values) is list and len(values) == grade["total"])
            wrong = [i for i, (value, expected) in enumerate(zip(values, examples.outcomes, strict=True))
                     if canonical_json(value) != expected]
            require(len(wrong) == grade["total"] - grade["matched"], "typed observations disagree")
            failures[suite] = wrong
        missed.append(failures)
    return missed
