"""Offline R4-11 verifier. Supply local repositories to reconstruct every proposal."""
import argparse
import json
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from aetheros.history import eleven_study as study, eleven_recount
from aetheros.history.admission import require
from scripts import aetheros_eleven_validation as development


def verify(repo=None, execute=False):
    require(repo or not execute, "supply parent repositories to execute tests")
    plan, frozen, report = eleven_recount.checked()
    prior = study.s.pair_protocol.load_checked(study.PUBLIC/"validation.json", eleven_recount.DEVELOPMENT)
    if repo:
        study.replay(repo, frozen["plan_sha256"], study.PUBLIC, report["batch_sha256"], report, execute)
    if execute:
        seen = set()
        study.validate_controls(plan["controls"], seen)
        for case in study.cohort():
            old = plan["controls"][case.key]
            runs = case.admit(repo)
            for side in ("parent", "fixed"):
                for original, actual in zip([old["public"][side], *old[side]],
                                            [runs["public"][side], *runs[side]], strict=True):
                    require(study.s.equivalent(actual) == study.s.equivalent(original)
                            and actual["run_id"] not in seen, "different control")
                    seen.add(actual["run_id"])
            print(case.key, "six admission receipts reproduced", flush=True)
        development.run(repo, prior)
    return dict(index=eleven_recount.INDEX, replay=bool(repo), execute=execute, summary=report["summary"],
                diagnostic=development.counter_diagnostic(repo, frozen) if repo else None)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--repo", type=Path, help="parent of local ComfyUI and AutoResearchClaw repositories")
    parser.add_argument("--execute", action="store_true", help="run pinned tests again in isolated containers")
    args = parser.parse_args()
    if args.execute and not args.repo:
        parser.error("--execute requires --repo")
    print(json.dumps(verify(args.repo, args.execute), indent=2))
