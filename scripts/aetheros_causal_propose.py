#!/usr/bin/env python3
"""Preview a public-only expression repair on one local commit. Never apply it."""

import argparse
import asyncio
import json
from dataclasses import replace
from pathlib import Path
import os
import re
from subprocess import SubprocessError
import sys
import warnings

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from aetheros.history import causal_score, reliable_study as prior  # noqa: E402
from aetheros.history.admission import require  # noqa: E402
from aetheros.history.admit_runner import fingerprint  # noqa: E402
from aetheros.history.fourteen_score import same  # noqa: E402
from aetheros.history.snapshot import digest  # noqa: E402
from aetheros.workbench import (  # noqa: E402
    auto_jobs,
    causal_context,
    causal_search,
    causal_investigate,
    causal_refine,
    causal_iterator,
    delivery_bundle,
    execution_context,
    grounded_revision,
)
from aetheros.workbench.local_repository import Repository  # noqa: E402

FORMAT = "local-public-preview.v1"
MODEL = prior.MODEL


def explain(result):
    """Project only bounded verdicts, line identifiers and counts from a verified run."""
    point = result["location"]
    if point["choice"] is None:
        if point.get("ambiguous"):
            return [
                f"已重现父版行为，但位置不唯一。另有 {point['unseen_peers']} 个同名位置未探测，停止编辑。"
            ]
        return ["没有候选重现所有父版公开结果，停止编辑。"]
    notes = [
        f"第 {point['choice'] + 1} 个候选重现了全部公开结果。A 为入口函数，B 为关联函数，行号从函数第一行算起。"
    ]

    def address(value):
        return (
            value
            if isinstance(value, str) and re.fullmatch(r"[AB]:[1-9][0-9]{0,5}", value)
            else "位置待定"
        )

    def feedback(item):
        return f"修好 {len(item['repaired'])} 个，新增失败 {len(item['regressed'])} 个，仍失败 {len(item['failed'])} 个。"

    diagnostic = result.get("investigation") or {}
    facts = []
    if diagnostic.get("exception"):
        facts.append(
            "异常类型在 " + address(diagnostic["exception"]["at"]) + " 与期望不一致。检查调用边界。"
        )
    if "operands" in diagnostic:
        facts.append(
            f"从实际执行过的语句中选出 {len(diagnostic['operands'])} 个操作数，保留外层结构，只修改其中一个。"
        )
    for f in diagnostic.get("probes", []):
        action = {True: "进入分支", False: "跳过分支", None: "反转分支"}[f["force"]]
        change = "模拟在 " + address(f["at"]) + " " + action + "。"
        if f["status"] == "measured":
            change += feedback(f)
            if f.get("new_error_at"):
                change += "新路径在 " + address(f["new_error_at"]) + " 触发类型错误。"
        else:
            change += "执行记录不完整，停止。"
        facts.append(change)
    for i, row in enumerate(result["attempts"], 1):
        if row["stage"] in ("recover", "refine"):
            notes.extend(facts)
            facts = []
        origin = {"written": "模型编写", "rule": "规则生成"}[row["origin"]]
        target = "、".join(
            address(t) for t in row.get("anchors", [row["at"]] if row.get("at") else [])
        )
        message = f"第 {i} 轮{origin}" + ("，位置 " + target if target else "") + "。"
        if row["stage"] == "refine":
            basis = row["basis"]
            if row["kind"] == "normal_assignment":
                message += f"复核第 {basis['step']} 轮的赋值路径后，重用原模型表达式。"
            elif row["kind"] == "boundary":
                message += f"第 {basis['step']} 轮只修好部分输入。核对剩余等号边界。"
            elif row["kind"] == "index_type":
                message += "在 " + address(basis["use"]) + " 发现浮点下标。回查最近赋值。"
        if row["executed"]:
            message += feedback(row["feedback"])
        elif row["status"] == "inconclusive":
            message += "执行记录不完整。"
        else:
            message += "未通过执行前检查。"
        if move := row.get("movement"):
            message += "同类异常转移到 " + address(move["to"]) + "。"
        notes.append(message)
    notes.extend(facts)
    notes.append(
        "候选通过全部公开样例，等待审阅。尚未写入仓库。"
        if result["status"] == "review"
        else "没有可交付补丁。"
    )
    return notes


def _ordinary(issue, examples):
    """Handle expected exceptions without changing the frozen workbench grammar."""
    expected = {}
    if isinstance(examples, list):
        rows = []
        for i, item in enumerate(examples):
            if isinstance(item, dict) and "expected_error" in item:
                item = dict(item)
                label = item.pop("expected_error")
                require(
                    "expected" not in item
                    and isinstance(label, str)
                    and re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]{0,63}", label),
                    "invalid expected exception",
                )
                expected[i] = ["error", label]
                item["expected"] = None
            rows.append(item)
        examples = rows
    ticket = auto_jobs.ticket(issue, json.dumps(examples))
    return replace(ticket, expected=[expected.get(i, v) for i, v in enumerate(ticket.expected)])


def parse(data):
    require(type(data) is dict and set(data) == {"issue", "examples"}, "unexpected ticket")
    examples = data["examples"]
    issue = auto_jobs.issue_text(data["issue"])
    if isinstance(examples, list) and any(
        isinstance(row, dict) and "take" in row for row in examples
    ):
        t = causal_iterator.parse(issue, examples)
    else:
        t = _ordinary(issue, examples)
    require(
        t.inputs and t.actual and fingerprint(t.expected) != fingerprint(t.actual),
        "need a failing example with parent observations",
    )
    return t


async def _draft(solve, mode, recorded):
    if mode == "rules":

        async def forbidden(_):
            raise ValueError("model request in rules mode")

        return await solve(forbidden), None

    client = prior.long_agent.transport(MODEL)
    if recorded is None:
        client._mounts(MODEL.arm)
        async with client.session(MODEL.arm) as (complete, session):
            require(session["version"] == prior.VERSION, "unexpected runtime")
            result = await solve(prior.autopilot.requester(client, MODEL.arm, complete))
    else:
        session = recorded["session"]
        turns = iter(row["turn"] for row in recorded["attempts"] if row["turn"] is not None)

        async def replay(prompt):
            t = next(turns, None)
            require(t is not None, "missing inference receipt")
            return (*client.verify(prompt, t, MODEL.arm), t)

        result = await solve(replay)
        require(next(turns, None) is None, "unused inference receipt")
    require(
        session["version"] == prior.VERSION
        and session["arm"] == MODEL.arm
        and session["exited"] is True
        and session["removed"] is True
        and causal_score._sha(session["session_sha256"]),
        "invalid local session",
    )
    for row in result[0]:
        if row["turn"] is not None:
            causal_score._receipt(row["turn"])
    return result, session


async def preview(repo, ticket, binding, *, recorded=None, execute=False, capture=None):
    """Use the constant slice for both location and editing. Replay each public call in order."""
    live = recorded is None
    trace = execution_context.spectrum if live or execute else None
    probe = prior.Witness(trace, None if live else recorded["search_calls"])

    def locate(program, driver, inputs):
        return causal_context.resolve(repo, program).trace(program, driver, inputs, run=probe)

    point, encoder = prior.locate(
        repo,
        ticket,
        prior.vector_index.VectorIndex() if live else None,
        locate,
        None if live else recorded["encoder"],
    )
    keys, _ = prior.vector_index.documents(repo, encoder["profile"])
    same(encoder["documents"], fingerprint(keys))
    result = dict(
        binding=binding,
        encoder=encoder,
        location=point,
        search_calls=probe.close(),
        status="not_reproduced",
        context=None,
        attempts=[],
        calls=[],
        session=None,
        patch=None,
    )
    diff, modules = "", {}
    if point["choice"] is not None:
        hit = point["probes"][point["choice"]]
        require(hit["matched"] is True, "unconfirmed location")
        same([o["value"] for o in hit["observations"]], ticket.actual)
        scope = causal_context.resolve(repo, execution_context.bundle(repo, hit, {}))
        tests = prior.Witness(trace, None if live else recorded["calls"])

        def check(program, driver, inputs):
            observed = scope.trace(program, driver, inputs, run=tests)
            if capture is not None:
                capture.append(program)
            return observed

        async def solve(ask):
            solver = causal_investigate.solve if "investigation" in binding else causal_search.solve
            return await solver(
                repo,
                grounded_revision.ground(ticket, hit),
                hit,
                ask,
                trace=check,
                mode=binding["mode"],
                **({"version": binding["investigation"]} if "investigation" in binding else {}),
            )

        output, session = await _draft(solve, binding["mode"], recorded)
        rows, proposal = output[:2]
        if "investigation" in binding:
            result["investigation"] = output[2]
        if "refinement" in binding and not proposal:
            row, proposal = causal_refine.revise(
                repo, grounded_revision.ground(ticket, hit), hit, rows, output[2], trace=check
            )
            if row:
                rows.append(row)
        result.update(
            attempts=rows,
            session=session,
            calls=None,
            context=scope.receipt(),
            status="no_patch" if rows else "no_candidate",
        )
        if proposal:
            code, modules, diff = causal_refine.render(
                repo, hit["sites"], rows[-1], proposal["edits"]
            )
            require(
                diff
                and rows[-1]["status"] == "public_pass"
                and rows[-1]["executed"]
                and rows[-1]["patch"] == fingerprint(diff)
                and diff == proposal["diff"]
                and code == proposal["code"]
                and modules == proposal["modules"],
                "patch differs from tested candidate",
            )
            result.update(status="review", patch=digest(diff.encode()))
        elif ticket.adapter == causal_iterator.PREFIX:
            extra, pair = causal_iterator.recover(repo, ticket, hit, rows, check)
            if extra:
                rows.append(extra)
            if pair:
                modules, diff = pair["modules"], pair["diff"]
                result.update(status="review", patch=digest(diff.encode()))
        result["calls"] = tests.close()
    if not live:
        same(result, recorded)
    return result, diff.encode(), modules


def arguments(argv):
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="op", required=True)
    propose = commands.add_parser("propose", help="run local BGE and isolated public probes")
    verify = commands.add_parser(
        "verify", help="rebuild and compare the proposal without inference"
    )
    for p in (propose, verify):
        p.add_argument("--source", required=True, metavar="GIT_DIR::FULL_SHA")
        p.add_argument("--ticket", required=True, type=Path, metavar="PUBLIC_JSON")
        p.add_argument("--output", required=True, type=Path, metavar="PREVIEW_DIR")
        p.add_argument(
            "--explain",
            action="store_true",
            help="include a concise, verified public decision trace",
        )
    propose.add_argument(
        "--refine",
        action="store_true",
        help="include investigation, then test at most one evidence-based correction without new inference",
    )
    propose.add_argument(
        "--investigate",
        action="store_true",
        help="after a failed search allow two branch tests and one additional edit",
    )
    propose.add_argument(
        "--rules-only", action="store_true", help="skip Qwen and use local search rules"
    )
    verify.add_argument(
        "--digest", required=True, help="independently retained digest printed by propose"
    )
    verify.add_argument(
        "--execute", action="store_true", help="also repeat the isolated Python executions"
    )
    verify.add_argument(
        "--path-report",
        action="store_true",
        help="save a private interactive paths.html in the preview directory, including code and public input values",
    )
    return parser.parse_args(argv)


def run(argv=None):
    args = arguments(argv)
    path, sep, pin = args.source.rpartition("::")
    require(path and sep and re.fullmatch("[a-f0-9]{40}", pin), "pin the complete commit ID")
    root = Path(path).expanduser().resolve(strict=True)
    out = args.output
    require(
        not out.is_symlink() and not out.resolve().is_relative_to(root),
        "keep previews outside the source",
    )
    patch = out / "proposal.patch"
    evidence = out / "evidence.json"
    data = delivery_bundle.load(args.ticket)
    ticket = parse(data)
    repo = Repository.open(args.source)
    require(repo.revision == pin, "commit changed")
    live = args.op == "propose"
    if live:
        mode = "rules" if args.rules_only else "adaptive"
        recorded = None
        require(
            not ((args.investigate or args.refine) and ticket.adapter == causal_iterator.PREFIX),
            "choose one extension",
        )
        out.mkdir(mode=0o700)
    else:
        recorded = delivery_bundle.load(evidence)
        require(args.digest == fingerprint(recorded), "preview digest mismatch")
        mode = recorded["binding"]["mode"]
        require(mode in ("adaptive", "rules"), "unknown mode")
    binding = dict(
        format=FORMAT,
        search=causal_search.VERSION,
        context=causal_context.VERSION,
        repo=repo.key,
        revision=pin,
        ticket=fingerprint(data),
        mode=mode,
        model=MODEL.pin if mode == "adaptive" else None,
    )
    refine = args.refine if live else "refinement" in recorded["binding"]
    investigate = (args.investigate or refine) if live else "investigation" in recorded["binding"]
    if investigate:
        require(ticket.adapter != causal_iterator.PREFIX, "choose one extension")
        version = causal_investigate.VERSION if live else recorded["binding"]["investigation"]
        require(
            version in causal_investigate.VERSIONS,
            "unknown investigation version",
        )
        binding["investigation"] = version
    if refine:
        require(binding.get("investigation") == causal_investigate.VERSION, "incompatible review")
        binding["refinement"] = causal_refine.VERSION
    if ticket.adapter == causal_iterator.PREFIX:
        binding["iterator"] = causal_iterator.VERSION
    if not live:
        same(binding, recorded["binding"])
    export = not live and args.path_report
    capture = [] if export else None
    from contextlib import nullcontext
    from scripts.aetheros_causal_replay import operand_format

    with operand_format() if refine else nullcontext():
        result, diff, _ = asyncio.run(
            preview(
                repo,
                ticket,
                binding,
                recorded=recorded,
                execute=not live and args.execute,
                capture=capture,
            )
        )
    if live:
        prior.write(evidence, result)
        same(result, delivery_bundle.load(evidence))
        if diff:
            with patch.open("xb") as f:
                f.write(diff)
    require(
        not patch.is_symlink()
        and (
            patch.is_file() and patch.stat().st_size == len(diff) and patch.read_bytes() == diff
            if diff
            else not patch.exists()
        ),
        "patch mismatch",
    )
    rows = result["attempts"]
    turns = [r["turn"] for r in rows if r["turn"] is not None]
    report = dict(
        status="ambiguous" if result["location"].get("ambiguous") else result["status"],
        mode=mode,
        digest=fingerprint(result),
        revision=pin,
        origin=rows[-1]["origin"] if diff else None,
        attempts=len(rows),
        probes=len(result["search_calls"]),
        locations_considered=len(result["location"]["probes"]),
        executions=len(result["calls"]),
        requests=len(turns),
        tokens=sum(t["usage"]["total_tokens"] for t in turns),
        public_examples=len(ticket.inputs),
        patch=result["patch"],
        linked=any(r["stage"] == "linked" for r in rows),
        elapsed_ms=sum(t["elapsed_ms"] for t in turns),
        errors=[r["error"] for r in rows if r["error"]],
        verification="generated" if live else "executed" if args.execute else "replayed",
    )
    if investigate:
        report["interventions"] = len(result.get("investigation", {}).get("probes", []))
        report["candidate_executions"] = sum(r["executed"] for r in rows)
        report["recovery_attempted"] = any(r["stage"] == "recover" for r in rows)
    if refine:
        report["refinement"] = rows[-1]["kind"] if rows and rows[-1]["stage"] == "refine" else None
    if args.explain:
        report["explanation"] = explain(result)
    if export:
        from aetheros.workbench import causal_local_view
        from scripts.aetheros_causal_report import render

        local = causal_local_view.build(
            repo, ticket, result, capture, explain(result), execute=args.execute
        )
        body = render(dict(local=local)).encode()
        # Never overwrite an existing file, including a link outside the preview.
        path = out / "paths.html"
        with open(path, "xb", opener=lambda p, flags: os.open(p, flags, 0o600)) as stream:
            stream.write(body)
        report["path_report"] = dict(filename=path.name, sha256=digest(body))
    return report


if __name__ == "__main__":
    try:
        with warnings.catch_warnings():
            # Historical parents can emit the same parser warning on every
            # candidate. Don't echo source excerpts into the terminal.
            warnings.simplefilter("ignore", SyntaxWarning)
            print(json.dumps(run(), ensure_ascii=False))
    except (
        OSError,
        ValueError,
        TypeError,
        KeyError,
        RuntimeError,
        IndexError,
        OverflowError,
        SubprocessError,
    ) as exc:
        # Neither source code nor the ticket should accidentally enter CI logs.
        sys.exit(
            f"Preview failed ({type(exc).__name__}). Check the local prerequisites, inputs and digest."
        )
