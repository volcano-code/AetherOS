"""Connect the reviewed repository catalog to the bounded read-only local locator."""

import argparse
import asyncio
import json
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from aetheros.history import locator
from aetheros.history.admission import replay
from aetheros.history.admit_catalog import CASES, CONTRACTS
from aetheros.history.admit_runner import fingerprint
from aetheros.history.snapshot import digest
from aetheros.integrations.hermes.workspace_client import parse_protocol_json


def inventory(root):
    """Capacity check, no task query, no model, no correctness measurement."""
    results = []
    for case in CASES:
        files = case.model_files(root)
        refs = locator.References(files, case.parent.commit)
        refs.focus("offline capacity check")
        represented = {value[0]["path"] for value in refs.records.values()}
        if represented != files.keys():
            raise ValueError("incomplete module projection")
        results.append(dict(id=case.key, revision=case.parent.commit,
                            modules=len(files), functions=len(refs.functions),
                            projected=len(refs.records), manifest_sha256=fingerprint(refs.manifest)))
    return dict(mode="capacity_only", model_calls=0, results=results)


def accepted_case(plan, approved, raw, report_sha256, key):
    if digest(raw) != report_sha256:
        raise ValueError("changed admission receipts")
    summary = replay(plan, approved, parse_protocol_json(raw))
    if key not in summary["single_file"]:
        raise ValueError("not admitted for a single-file proposal")
    return next(case for case in CASES if case.key == key)


def main():
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    modes = parser.add_subparsers(required=True, dest="mode")
    for mode in ("inventory", "run", "verify"):
        cmd = modes.add_parser(mode, allow_abbrev=False)
        cmd.add_argument("--repos", type=Path, required=True)
        if mode == "inventory":
            continue
        cmd.add_argument("--case", choices=[case.key for case in CASES], required=True)
        cmd.add_argument("--plan", type=Path, required=True)
        cmd.add_argument("--protocol-sha256", required=True)
        cmd.add_argument("--admission", required=True, type=Path)
        cmd.add_argument("--report-sha256", required=True)
        cmd.add_argument("--state" if mode == "run" else "--receipt", type=Path, required=True)
    args = parser.parse_args()
    if args.mode == "inventory":
        return inventory(args.repos)
    case = accepted_case(parse_protocol_json(args.plan.read_bytes()), args.protocol_sha256,
                         args.admission.read_bytes(), args.report_sha256, args.case)
    issue = CONTRACTS[case.repository].ISSUE[case.key]
    if args.mode == "run":
        # Expose only the parent allowlist, issue and revision. No writable target hint.
        report = asyncio.run(locator.locate(case.model_files(args.repos), case.parent.commit,
                                            issue, state=args.state))
    else:
        report = parse_protocol_json(args.receipt.read_bytes())
    matches = case.authorize(args.repos, issue, report)
    return dict(id=case.key, status=report["status"], citation=report["citation"],
                reason=report["reason"], matches_scope=matches, writes=0, usage=report["usage"])


if __name__ == "__main__":
    print(json.dumps(main(), indent=2))
