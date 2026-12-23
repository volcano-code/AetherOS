"""Cross-check published R4-10 results before presenting them. No model or Git subprocess."""
from pathlib import Path
import runpy

from . import ten_interrupted, ten_study as study
from .admission import require
from .admit_runner import fingerprint
from .snapshot import digest

INDEX = "a9b4635c45d7d8d9d8d73db20aae8dfa768263fb6894a9a77bc33cb3d932d930"


def checked():
    root = study.PUBLIC
    require(digest((root / "SHA256SUMS").read_bytes()) == INDEX, "unexpected evidence index")
    recount = runpy.run_path(str(Path(root) / "recount.py"))
    catalog, plan, frozen, report = recount["checked"](root)
    require(fingerprint(plan) == fingerprint(study.policy()), "changed runtime")
    require(fingerprint(ten_interrupted.score(catalog, frozen, report["batch_sha256"], report["grades"]))
            == fingerprint(report), "source recount differs")
    return catalog, plan, frozen, report
