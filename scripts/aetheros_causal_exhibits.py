#!/usr/bin/env python3
"""Verify the historical path viewer. Optionally rerun all forty public inputs offline."""

import argparse
import asyncio
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
import os

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from aetheros.history import causal_exhibits as display  # noqa: E402
from aetheros.history.admission import require  # noqa: E402
from aetheros.history.fourteen_score import same  # noqa: E402
from aetheros.workbench import atomic_edit, execution_context  # noqa: E402
from scripts import aetheros_causal_followup as follow  # noqa: E402


async def check(roots, execute=False):
    examples = display.examples()
    same([e["key"] for e in examples], list(display.CASES))
    examples.extend(display.reviews())
    count = 0
    for e in examples:
        before, after = (e["variants"][k] for k in ("parent", "candidate"))
        same([before["passed"], after["passed"]], [1, 4])
        for view in e["variants"].values():
            for r in view["rows"]:
                require(
                    0 <= r["focus"] < len(r["path"]) == len(r["edges"]) == len(r["exception"]),
                    "bad path",
                )
                count += 1
    same(count, 68)
    require(roots or not execute, "provide local histories for execution")
    if roots:
        study = display.study
        data, plan, batch = follow.inputs()
        record = study.read(follow.FILE)
        _, supplement, _ = await follow.check_cases(data, plan, batch, roots, record)
        client = study.prior.long_agent.transport(study.MODEL)
        for k, item, hit, paths, header in display.records():
            repo, ticket = study.prior.base.protocol.inputs(roots, item)
            same(atomic_edit.sources(repo, hit["sites"]), paths["parent"][0])
            if header["original"]:
                _, programs, _ = await study._run(
                    k, item, plan["order"][k], roots, client, None, recorded=batch["records"][k]
                )
                selected = programs["adaptive"]
            else:
                selected = supplement[k, follow.ARM]
            for name, (blocks, obs, _) in paths.items():
                program = execution_context.bundle(repo, hit, blocks)
                if name == "candidate":
                    same(program, selected)
                if execute:
                    result = execution_context.spectrum(
                        program, ticket.driver(hit["sites"]["A"]), ticket.inputs
                    )
                    same(result, obs)
                print(k, name, len(obs), "executed" if execute else "reconstructed", flush=True)
        for k, item, hit, paths, _ in display.review_records():
            repo, ticket = study.prior.base.protocol.inputs(roots, item)
            same(atomic_edit.sources(repo, hit["sites"]), paths["parent"][0])
            for name, (blocks, obs, _) in paths.items():
                program = execution_context.bundle(repo, hit, blocks)
                if execute:
                    result = execution_context.spectrum(
                        program, ticket.driver(hit["sites"]["A"]), ticket.inputs
                    )
                    same(result, obs)
                print(
                    "C", k, name, len(obs), "executed" if execute else "reconstructed", flush=True
                )
    print(len(examples), "published examples,", count, "public traces checked")


def preview_reports(roots, folder, *, execute):
    """Rebuild two read-only demos from reviewed receipts. Never consume user previews."""
    study = display.study
    samples = study.EV / "preview"
    followup = study.read(follow.FILE)
    same(follow.fingerprint(followup), follow.SEAL)
    require(roots and not folder.exists(), "use local histories and a fresh destination")
    rendered = {}
    for example, project in (("number", "packaging"), ("iterator", "boltons")):
        src = samples / example
        record = study.read(src / "evidence.json")
        delta = (
            (src / "proposal.patch").read_bytes()
            if example == "iterator"
            else followup["records"]["F09"]["diff"].encode()
        )
        same(follow.digest(delta), record["patch"])
        same([r["status"] for r in record["attempts"]], ["failed"] * 3 + ["public_pass"])
        commit = record["binding"]["revision"]
        spec = str(roots[project]) + "::" + commit
        with TemporaryDirectory() as temp:
            tmp = Path(temp)
            (tmp / "evidence.json").write_bytes((src / "evidence.json").read_bytes())
            (tmp / "proposal.patch").write_bytes(delta)
            result = follow.preview.run(
                [
                    "verify",
                    "--source",
                    spec,
                    "--ticket",
                    str(src / "ticket.json"),
                    "--output",
                    temp,
                    "--digest",
                    follow.fingerprint(record),
                    "--path-report",
                    *(["--execute"] if execute else []),
                ]
            )
            raw = (tmp / "paths.html").read_bytes()
            same(follow.digest(raw), result["path_report"]["sha256"])
            rendered[project] = raw
    folder.mkdir(mode=0o700)
    for name, raw in rendered.items():
        with open(
            folder / (name + ".html"), "xb", opener=lambda p, flags: os.open(p, flags, 0o600)
        ) as stream:
            stream.write(raw)
        print(name, follow.digest(raw))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--roots", type=Path, nargs="+", default=[])
    parser.add_argument("--execute", action="store_true")
    parser.add_argument(
        "--previews", type=Path, help="export two verified path reports to a fresh directory"
    )
    cfg = parser.parse_args()
    roots = {p.stem: p for p in cfg.roots}
    require(len(roots) == len(cfg.roots), "duplicate root")
    asyncio.run(check(roots, cfg.execute))
    if cfg.previews:
        preview_reports(roots, cfg.previews, execute=cfg.execute)
