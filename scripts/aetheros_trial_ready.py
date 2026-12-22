"""Rehearse three offline trial slots, or display one card without making any decisions."""

import argparse
import csv
from hashlib import sha256
import json
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from scripts.aetheros_trial_summary import HEADER

ROOT = Path(__file__).resolve().parents[1]
EVIDENCE = ROOT / "docs/evidence"
ORDERS = ("AB", "BA", "AB")


def card_text(card):
    """Use the original participant wording, with no second prompt or model exercise."""
    source = (EVIDENCE / "r4-01/participant.md").read_text(encoding="utf-8")
    intro, first, second = source.split("\n---\n")[0].split("\n## ")
    text = {"A": first, "B": second}[card]
    if not text.startswith("卡 " + card + "　"):
        raise ValueError("participant_card_changed")
    return intro + "\n## " + text.rstrip() + "\n"


def prepare(folder):
    """Create an unused kit outside the project. Never touch an existing observation file."""
    location = folder.resolve()
    if location.is_relative_to(ROOT):
        raise ValueError("local_kit_outside_project_only")
    location.mkdir(mode=0o700)
    for card in "AB":
        (location / f"{card}.md").write_text(card_text(card), encoding="utf-8")
    (location / "consent.md").write_bytes((EVIDENCE / "r4-01/consent.md").read_bytes())
    with (location / "observations.csv").open("x", encoding="utf-8-sig", newline="") as output:
        csv.writer(output).writerow(HEADER)
    for item in location.iterdir():
        item.chmod(0o600)


def fingerprint(value):
    payload = json.dumps(value, sort_keys=True, separators=(",", ":"))
    return sha256(payload.encode()).hexdigest()


def rehearse(args, browser, session):
    """Only report fixed control fingerprints. A fresh workbench is created on each call."""
    reference = json.loads((EVIDENCE / "r4-02/controls.json").read_bytes())
    controls = {row["card"]: fingerprint(row) for row in reference["runs"]}
    checks = []
    for card in "".join(ORDERS):
        result = session(args, browser, card)
        if fingerprint(result) != controls[card]:
            raise ValueError("control_drift")
        checks.append({"card": card, "run_sha256": controls[card]})
    return {
        "kind": "scripted_browser_rehearsal",
        "provider": "offline_fixture",
        "model_calls": 0,
        "participants": 0,
        "status": "passed",
        "image": args.image_id,
        "test_image": args.test_image_id,
        "orders": list(ORDERS),
        "checks": checks,
    }


def run(args, browser, session):
    if args.mode == "check":
        print(json.dumps(rehearse(args, browser, session), indent=2))
    else:
        card = ORDERS[args.seat - 1][args.turn - 1]
        print(card_text(card), flush=True)
        # The interactive launcher signs in only. The participant controls the workbench.
        session(args, browser)


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    modes = parser.add_subparsers(dest="mode", required=True)
    kit = modes.add_parser("prepare", allow_abbrev=False)
    kit.add_argument("folder", type=Path)
    for mode in ("check", "session"):
        sub = modes.add_parser(mode, allow_abbrev=False)
        sub.set_defaults(agent=False)
        sub.add_argument("--image-id", required=True)
        sub.add_argument("--test-image-id", required=True)
        sub.add_argument("--hermes-python", type=Path, required=True)
        sub.add_argument("--chromium", default="/usr/bin/google-chrome")
        if mode == "session":
            sub.add_argument("--seat", type=int, choices=range(1, len(ORDERS) + 1), required=True)
            sub.add_argument("--turn", type=int, choices=(1, 2), required=True)
    args = parser.parse_args(argv)
    try:
        if args.mode == "prepare":
            prepare(args.folder)
        else:
            from playwright.sync_api import sync_playwright
            from scripts.aetheros_trial import session

            with sync_playwright() as browser:
                run(args, browser, session)
    except Exception:
        # Never print credential contents, input paths, or an interrupted check as a pass.
        print("准备未完成。检查新目录、浏览器依赖、镜像和临时会话清理状态。", file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
