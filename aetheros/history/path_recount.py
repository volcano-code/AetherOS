"""Check transfer receipts against their own strategy, never the primary cohort."""
import runpy

from . import path_study as study
from .admission import require
from .admit_runner import fingerprint
from .snapshot import digest

INDEX = "02f25345722f0dc83548495863b3873a4d3d5b9410a1f80b77707d99249a9acf"


def checked():
    root = study.PUBLIC
    require(digest((root/"SHA256SUMS").read_bytes()) == INDEX, "unexpected transfer evidence index")
    replay = runpy.run_path(str(root.parent/"recount.py"))
    catalog, plan, frozen, report = replay["checked"](root, transfer=True)
    policy = study.policy()
    require(fingerprint({k: plan[k] for k in policy}) == fingerprint(policy), "different transfer policy")
    require(fingerprint(study.score(catalog, frozen, report["batch_sha256"], report["grades"]))
            == fingerprint(report), "transfer recount differs")
    return catalog, plan, frozen, report
