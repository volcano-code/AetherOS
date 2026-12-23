"""Verify both public scores without starting Docker, Git or a model."""
import runpy

from . import eleven_study as study
from .admission import require
from .admit_runner import fingerprint
from .snapshot import digest

INDEX = "c70d9f5d45cfdf3cd9359fc1c4302e0aed914d85944a32e710bba92a712b662e"
DEVELOPMENT = "376da41037bb156e07c47c485d1defe9db017f8a147a57360410ff8d240c92eb"


def checked():
    root = study.PUBLIC
    require(digest((root/"SHA256SUMS").read_bytes()) == INDEX, "changed R4-11 evidence index")
    plan, frozen, report = runpy.run_path(str(root/"recount.py"))["checked"](root)
    policy = study.policy()
    require(fingerprint({k: plan[k] for k in policy}) == fingerprint(policy), "policy drift")
    require(fingerprint(study.score(plan, frozen, report["batch_sha256"], report["grades"])) ==
            fingerprint(report), "production and independent scores differ")
    return plan, frozen, report
