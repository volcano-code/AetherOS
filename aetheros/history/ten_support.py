"""Common admission and isolated, host-scored observations for R4-10."""
from dataclasses import dataclass
from textwrap import indent

from aetheros.ledger.models import canonical_json
from aetheros.testing.backend import DockerTestBackend
from . import admit_runner as runner, search_v3
from .admission import require
from .admit_catalog import PYTEST_IMAGE
from .checks_v4 import DRIVER
from .holdout import Case
from .holdout_v4 import CrossCase
from .reserve_cases import _check_complete
from .snapshot import digest

MINIMUM = {"public": 3, "regression": 4, "independent": 5}


@dataclass(frozen=True)
class HistoryCase(CrossCase):
    script: str
    stubs: dict
    examples: dict
    license_file: str | None = None
    license_digest: str | None = None

    @property
    def license_path(self):
        return self.license_file or super().license_path

    @property
    def license_sha256(self):
        return self.license_digest or super().license_sha256

    def check_split(self):
        require(self.examples.keys() == MINIMUM.keys(), "wrong suites")
        seen = set()
        for suite, n in MINIMUM.items():
            inputs = [canonical_json(item) for item, _ in self.examples[suite]]
            require(len(set(inputs)) == len(inputs) >= n and seen.isdisjoint(inputs), "overlapping inputs")
            seen.update(inputs)
        require(self.target not in self.stubs and not set(self.stubs) & {"independent.py", *runner.envelope(())},
                "shadowed test input")

    def spec(self, repo):
        self.check_split()
        return dict(super().spec(repo), harness_sha256=runner.fingerprint(
            dict(script=self.script, stubs=runner.hashes(self.stubs), suites=self.examples)))

    def run(self, module, suite):
        require(type(module) is bytes and 0 < len(module) <= 512*1024, "invalid module")
        inputs, expected = zip(*self.examples[suite], strict=True)
        expected = [canonical_json(v) for v in expected]
        head = f"cases = {inputs!r}\ntry:\n"
        code = (head + indent(self.script.rstrip()+"\nobserve = call\n", "    ") + DRIVER).encode()
        files = {**runner.envelope(()), **self.stubs, self.target: module, "independent.py": code}
        observed, receipt = runner.execute(PYTEST_IMAGE, files, self.target)
        require(isinstance(observed, list) and len(observed) == len(expected) and all(
            type(x) is str and len(x.encode()) <= 1024 for x in observed), "invalid response")
        result = dict(receipt, suite=suite, backend_digest=DockerTestBackend(PYTEST_IMAGE).digest,
                      collection_sha256=runner.fingerprint([digest(code), runner.hashes(self.stubs), expected]),
                      **runner.grade_independent(observed, expected))
        if suite == "public":
            result["examples"] = [dict(input=canonical_json(item), expected=wanted, actual=value,
                                       passed=wanted == value)
                                  for item, wanted, value in zip(inputs, expected, observed, strict=True)]
        return result

    def assess(self, module, native):
        require(native is None, "unexpected native tests")
        return [self.run(module, suite) for suite in ("regression", "independent")]

    def probe(self, module):
        return self.run(module, "public")

    def admit(self, repo):
        self.check_split()
        view = self.inputs(repo)
        require(len(view.files) == 5, "expected five files")
        search_v3._project(view)
        _check_complete(view.files[self.target], self.symbol)
        controls = Case.admit(self, repo)
        fixed, _ = self.judge_files(repo)
        public = dict(parent=self.probe(view.files[self.target]), fixed=self.probe(fixed))
        for side in ("parent", "fixed"):
            rows = [public[side], *controls[side]]
            require(len({r["collection_sha256"] for r in rows}) == 3
                    and all(0 < r["matched"] <= r["total"] and
                            (r["matched"] == r["total"]) == (side == "fixed") for r in rows),
                    "inconclusive controls")
        require(public["parent"]["collection_sha256"] == public["fixed"]["collection_sha256"],
                "public drift")
        return dict(controls, public=public)
