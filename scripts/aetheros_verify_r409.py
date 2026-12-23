"""Recheck R4-09 evidence. Only --execute runs public and independent checks in local images."""
import argparse
from hashlib import sha256
import os
from pathlib import Path
import subprocess
import sys

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from aetheros.history import study_v4 as study  # noqa: E402
from aetheros.history.admission import require  # noqa: E402
from aetheros.workbench import repair_runs  # noqa: E402
from scripts import aetheros_bundle_repairs as bundle  # noqa: E402

SUPPLEMENT = "786a6c970c977839b72ab59b765fbfdb89e62a99ebff8443538f505cf9c865cb"


def verify(repo, execute):
    folder = study.PUBLIC
    require(sha256((folder / "SUPPLEMENT.sha256").read_bytes()).hexdigest() == SUPPLEMENT,
            "unexpected supplementary manifest")
    data = bundle.build(folder)
    require(repair_runs.replay()["index_sha256"] == bundle.INDEX
            and study._read(ROOT / "aetheros/workbench/repair_runs.json") == data,
            "workbench drift")
    if repo is None:
        return

    def run(script, *args):
        command = [sys.executable, "-IB", ROOT / "scripts" / f"aetheros_{script}.py", *args]
        env = dict(LANG="C.UTF-8", PATH="/usr/local/bin:" + os.defpath, GIT_ALLOW_PROTOCOL="", GIT_NO_LAZY_FETCH="1",
                   GIT_NO_REPLACE_OBJECTS="1")
        subprocess.run(command, cwd=ROOT, env=env, check=True)

    def pin(path):
        return sha256(path.read_bytes()).hexdigest()

    for cohort in ("", *bundle.GROUPS):
        path = folder / cohort
        extra = ["--cohort", cohort] if cohort else []
        run("adaptive" if cohort else "feedback", "verify" if execute else "replay", *extra,
            "--repo", repo, "--plan", path / "plan.json", "--plan-sha256", pin(path / "plan.json"),
            "--batch", path, "--batch-sha256", pin(path / "frozen.json"),
            "--report", path / "report.json", "--report-sha256", pin(path / "report.json"))
    if execute:
        for group, script in [("witness", "counterexample"), ("fault", "fault_probe"),
                              ("contracts", "contract_probe")]:
            extra = [] if group == "witness" else ["--repo", repo]
            run(script, "verify", *extra, "--dir", folder / group, "--report-sha256",
                pin(folder / group / "report.json"))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--repo", type=Path, help="existing parent of ComfyUI and AutoResearchClaw")
    parser.add_argument("--execute", action="store_true", help="also run isolated candidate verification")
    options = parser.parse_args()
    if options.execute and options.repo is None:
        parser.error("--execute needs --repo")
    verify(options.repo.resolve() if options.repo else None, options.execute)
    print("R4-09 verification passed")
