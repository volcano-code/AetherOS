"""R5-05: local review console, terminal and batch use one proposal/session engine."""

import argparse
import html
import json
from pathlib import Path
import secrets
import warnings
import sys
from tempfile import TemporaryDirectory
from http.server import BaseHTTPRequestHandler, HTTPServer

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from scripts import aetheros_reproduce as triage
from scripts import aetheros_causal_propose as engine, aetheros_causal_contract as tests
from aetheros.history.admission import require
from aetheros.history.snapshot import digest
from aetheros.workbench.local_repository import git


def read(file):
    return json.loads(Path(file).read_bytes())


def seal(value):
    return digest(json.dumps(value, ensure_ascii=False, allow_nan=False).encode())


def propose(cfg):
    if cfg.get("semantic"):
        from scripts import aetheros_semantic_session

        return aetheros_semantic_session.propose(cfg)
    args = ["--source", cfg["source"], "--ticket", cfg["ticket"], "--output", cfg["output"]]
    if "digest" in cfg:
        args = ["verify", *args, "--digest", cfg["digest"]]
    else:
        args = ["propose", *args, "--refine"]
        if cfg.get("rules"):
            args.append("--rules-only")
    with warnings.catch_warnings():
        warnings.simplefilter("ignore", SyntaxWarning)
        report = engine.run(args)
    out = Path(cfg["output"])
    evidence = read(out / "evidence.json")
    require("refinement" in evidence["binding"], "require refine strategy")
    patch = (out / "proposal.patch").read_bytes().decode() if report["patch"] else ""
    require(not patch or digest(patch.encode()) == report["patch"], "changed patch")
    return report, patch


def apply(plan, path, patch, *, coordinated=False):
    """Only the validated package subset enters the scratch copy. Reverse the whole patch."""
    import re

    headers = re.findall(r"^--- a/([^\n]+)\n\+\+\+ b/([^\n]+)$", patch, re.M)
    paths = {a for a, b in headers if a == b}
    require(
        path in plan.parent
        and len(headers) == len(paths)
        and paths
        and paths <= plan.parent.keys()
        and all(
            not Path(name).is_absolute() and ".." not in Path(name).parts and name.endswith(".py")
            for name in paths
        )
        and patch.startswith("--- a/")
        and patch.count("\n+++ ") == len(paths)
        and (len(paths) <= 2 if coordinated else paths == {path}),
        "unexpected package files",
    )
    with TemporaryDirectory() as temp:
        targets = {name: Path(temp) / name for name in paths}
        for name, target in targets.items():
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_bytes(plan.parent[name])
        git(temp, "apply", "--whitespace=nowarn", "-", data=patch.encode())
        changed = {name: t.read_bytes() for name, t in targets.items()}
        require(all(data != plan.parent[name] for name, data in changed.items()), "empty edit")
        git(temp, "apply", "--reverse", "-", data=patch.encode())
        require(
            all(t.read_bytes() == plan.parent[name] for name, t in targets.items()),
            "rollback mismatch",
        )
    return plan.parent | changed


def check(cfg, patch, private):
    contract = cfg["contract"]
    examples = read(cfg["ticket"])["examples"]
    public = [e["args"] for e in examples]
    if private:
        rows, answers = contract["rows"], contract["after"]
        require(
            rows and len(rows) == len(answers) and not any(r in public for r in rows),
            "need separate checks",
        )
    else:
        rows = public
        answers = [
            ["value", e["expected"]] if "expected" in e else ["error", e["expected_error"]]
            for e in examples
        ]
    root, rev = cfg["source"].rsplit("::", 1)
    name = contract["symbol"]
    task = dict(path=contract["path"], symbol=name, qualified=name, parent=rev, fixed=rev)
    plan = tests.package(root, task, dict(driver="return ENTRY(*x)", rows=rows, after=answers))
    modified = apply(plan, task["path"], patch, coordinated=cfg.get("semantic") is True)
    base = tests.run.run(plan, plan.parent, None)
    candidate = tests.run.run(plan, modified, None)
    require(
        base["status"] == candidate["status"] == "completed"
        and base["collection"] == candidate["collection"]
        and len(candidate["selected"]) == len(rows),
        "incomplete run",
    )
    if not private:
        expected_failures = [
            i
            for i, e in enumerate(examples)
            if seal(answers[i])
            != seal(["value", e["actual"]] if "actual" in e else ["error", e["actual_error"]])
        ]
        require(
            expected_failures and base["failed_indices"] == expected_failures, "wrong reproduction"
        )
    return dict(
        passed=not candidate["failed_indices"],
        total=len(rows),
        run=candidate["run"],
        baseline=base["run"],
        suite=plan.description["tests"],
    )


class Session:
    def __init__(self, file, index=None):
        self.file = Path(file)
        self.index = index
        self.cfg = self.load()
        self.state = "start"
        self.report = {}
        self.patch = ""
        self.receipts = {}
        self.nonce = secrets.token_hex(24)
        self.binding = self.pin()
        self.issue = read(self.cfg["ticket"])["issue"]
        require(self.pin() == self.binding, "changed job")
        self.message = ""
        self.checksum = None

    def prepare(self):
        if self.cfg.get("feedback_repair"):
            require(
                self.cfg["feedback_repair"] is True
                and self.cfg.get("portfolio") is True
                and not self.cfg.get("portfolio_retry"),
                "enable feedback repair without portfolio_retry",
            )
        if self.cfg.get("portfolio_retry"):
            require(self.cfg.get("portfolio") is True, "additional round requires portfolio")
        if self.cfg.get("portfolio") or self.cfg.get("contrast") or "local_model" in self.cfg:
            require(
                ((self.cfg.get("contrast") is True) != (self.cfg.get("portfolio") is True))
                and self.cfg.get("semantic") is True
                and not any(
                    self.cfg.get(k)
                    for k in ("intervention", "selection", "refine", "branch_diagnosis")
                ),
                "contrast needs semantic mode without other strategies",
            )
            from scripts.aetheros_semantic_session import local_profile

            local_profile(self.cfg)
        if self.cfg.get("refine"):
            require(
                self.cfg.get("intervention") is True and not self.cfg.get("rules"),
                "refine requires intervention model",
            )
        if self.cfg.get("branch_diagnosis"):
            require(
                self.cfg.get("intervention") is True, "branch diagnosis requires intervention mode"
            )
        if self.cfg.get("intervention"):
            require(
                self.cfg["intervention"] is True
                and self.cfg.get("semantic") is True
                and not self.cfg.get("selection"),
                "intervention requires semantic mode without selection",
            )
        if self.cfg.get("selection"):
            require(
                self.cfg.get("semantic") is True and not self.cfg.get("rules"),
                "selection requires semantic model",
            )
        if self.cfg.get("semantic"):
            require(
                self.cfg.get("diagnose") is True, "enable public diagnosis before semantic editing"
            )
        if not self.cfg.get("diagnose"):
            return True
        require("digest" not in self.cfg, "start a fresh diagnosis")
        report, normalized = triage.diagnose(self.cfg["source"], read(self.cfg["ticket"]))
        require(self.pin() == self.binding, "input changed")
        self.report = report
        if not normalized or self.cfg.get("diagnose") == "only":
            self.state = report["status"]
            return False
        self.normalized = normalized
        self.diagnosis = report
        return True

    def execution(self):
        if not hasattr(self, "normalized"):
            return self.cfg
        if not hasattr(self, "temp"):
            self.temp = TemporaryDirectory()
        ticket = Path(self.temp.name) / "ticket.json"
        ticket.write_text(json.dumps(self.normalized))
        cfg = dict(self.cfg, ticket=str(ticket))
        if cfg.get("semantic"):
            cfg["confirmed"] = self.diagnosis["confirmed"]
        return cfg

    def step(self, op):
        require(self.pin() == self.binding, "changed inputs")
        if op == "rollback" and self.state == "delivered":
            replay(self, self.checksum)
            self.state = "restored"
            self.message = "新副本通过复验，已反向应用并核对原文件。交付包 SHA-256 " + self.checksum
            return
        result = self.action(op)
        if result:
            self.checksum = result
            self.message = "已保存 delivery.json。请单独保管 SHA-256 " + result
        else:
            self.message = " · ".join(
                k + " " + str(v["total"]) + " 项 " + ("通过" if v["passed"] else "失败")
                for k, v in self.receipts.items()
            )

    def load(self):
        raw = read(self.file)
        return raw if self.index is None else raw[self.index]

    def pin(self):
        cfg = self.load()
        require(seal(cfg) == seal(self.cfg), "changed config")
        return seal([cfg, digest(Path(cfg["ticket"]).read_bytes())])

    def action(self, op):
        require(self.pin() == self.binding, "changed inputs")
        if self.state == "start" and op == "propose":
            if not self.prepare():
                return
            self.report, self.patch = propose(self.execution())
            if hasattr(self, "diagnosis"):
                self.report["diagnosis"] = self.diagnosis
                evidence = read(Path(self.cfg["output"]) / "evidence.json")
                loc = evidence["location"]
                if loc["choice"] is not None:
                    cite = loc["probes"][loc["choice"]]["sites"]["A"]
                    require(
                        [cite["path"], cite["symbol"], cite["start"]]
                        == self.diagnosis["confirmed"],
                        "repair target changed",
                    )
            self.state = self.report["status"]
            return
        require(self.state in ("review", "public", "verified"), "invalid state")
        if op == "reject":
            self.state = "rejected"
            return
        require(
            {"review": "public", "public": "independent", "verified": "export"}[self.state] == op,
            "wrong approval",
        )
        cfg = dict(self.execution(), digest=self.report["digest"])
        _, patch = propose(cfg)
        require(patch == self.patch and self.pin() == self.binding, "changed proposal")
        if op == "export":
            payload = dict(
                version="R5-04",
                binding=self.binding,
                summary=self.report,
                patch=patch,
                checks=self.receipts,
                evidence=read(Path(cfg["output"]) / "evidence.json"),
            )
            require(
                engine.fingerprint(payload["evidence"]) == self.report["digest"], "changed receipt"
            )
            if hasattr(self, "normalized"):
                payload["normalized"] = self.normalized
                payload["version"] = delivery_version(cfg)
            target = Path(cfg["output"]) / "delivery.json"
            with target.open("x") as f:
                json.dump(payload, f)
            self.state = "delivered"
            return digest(target.read_bytes())
        receipt = check(cfg, patch, op == "independent")
        require(self.pin() == self.binding, "inputs changed during checks")
        self.receipts[op] = receipt
        self.state = ("public" if op == "public" else "verified") if receipt["passed"] else "failed"


def delivery_version(cfg):
    for flag, version in [
        ("feedback_repair", "R5-10"),
        ("portfolio", "R5-09"),
        ("contrast", "R5-08"),
        ("intervention", "R5-07"),
        ("semantic", "R5-06"),
        ("diagnose", "R5-05"),
    ]:
        if cfg.get(flag):
            return version
    return "R5-04"


def replay(session, checksum):
    require(session.pin() == session.binding, "changed inputs")
    cfg = session.cfg
    data = (Path(cfg["output"]) / "delivery.json").read_bytes()
    require(digest(data) == checksum, "wrong delivery digest")
    bundle = json.loads(data)
    require(
        bundle["binding"] == session.binding and bundle["version"] == delivery_version(cfg),
        "changed contract",
    )
    if cfg.get("diagnose"):
        session.normalized = bundle["normalized"]
        session.diagnosis = bundle["summary"]["diagnosis"]
        cfg = session.execution()
    with TemporaryDirectory() as folder:
        (Path(folder) / "proposal.patch").write_text(bundle["patch"])
        (Path(folder) / "evidence.json").write_text(json.dumps(bundle["evidence"]))
        report, patch = propose(dict(cfg, output=folder, digest=bundle["summary"]["digest"]))
    require(report["status"] == "review" and patch == bundle["patch"], "wrong candidate")
    for phase in ("public", "independent"):
        row = check(cfg, patch, phase == "independent")
        old = bundle["checks"][phase]
        require(
            row["passed"] and old["passed"] and row["suite"] == old["suite"], "verification failed"
        )
    require(session.pin() == session.binding, "changed inputs")
    return dict(verified=True, rollback=True, patch=report["patch"])


def batch(file, grade=False):
    jobs = []
    manifest = read(file)
    require(isinstance(manifest, list) and manifest, "empty batch")
    for i in range(len(manifest)):
        try:
            job = Session(file, i)
            require(seal(job.cfg) == seal(manifest[i]), "manifest changed")
            job.action("propose")
            jobs.append(job)
        except Exception:
            jobs.append(None)
    results = []
    for job in jobs:
        if grade and job and job.state == "review":
            try:
                job.action("public")
                if job.state == "public":
                    job.action("independent")
            except Exception:
                job.state = "blocked"
        results.append(dict(state=job.state, summary=job.report) if job else dict(state="blocked"))
    return dict(
        total=len(results), verified=sum(r["state"] == "verified" for r in results), results=results
    )


STEPS = {
    "start": ("propose", "授权生成或复核提案"),
    "review": ("public", "批准公开测试"),
    "public": ("independent", "批准独立验收"),
    "verified": ("export", "导出交付包"),
    "delivered": ("rollback", "新副本复验与回滚"),
}


def intervention_notes(report):
    facts = report.get("evidence", {})
    if not isinstance(facts, dict) or "samples" not in facts:
        return []
    notes = [f"动态追踪 · {sum(bool(v) for v in facts['samples'])} 个公开输入有变量快照"]
    if "attempts" in facts:
        for i, r in enumerate(facts["attempts"]):
            if i == facts.get("round_two_start") or r.get("round") == 2:
                notes.append("根据首轮失败反馈再次生成")
            origin = "模型" if r["origin"] == "model" else "规则"
            chosen = " · 已选中" if i == facts["choice"] else ""
            notes.append(f"候选 {i + 1} · {origin} · {r['error'] or '公开通过'}{chosen}")
    for row in [] if "attempts" in facts else facts["probes"]:
        feedback = row.get("feedback", {})
        notes.append(
            f"规则试跑 · {row['selected'][0]['at']} · {row['error'] or '公开通过'} · 修复 {len(feedback.get('repaired', []))} 项，回归 {len(feedback.get('regressed', []))} 项"
        )
    diag = facts.get("branch_diagnosis") or facts.get("diagnosis")
    if diag:
        notes.append(f"分支诊断（不交付） · {diag.get('predicate', '')} · {diag['status']}")
        for item in diag.get("runs", []):
            notes.append(
                f"强制 {item['force']} · 修复样例 {item['repaired']} · 回归样例 {item['regressed']}"
            )
    if "attempts" in facts:
        runs = sum(r["executed"] for r in facts["attempts"] if r["origin"] == "model")
        notes.append(
            f"模型请求 {report['requests']} 次，执行模型候选 {runs} 次 · 提案来源 "
            + {"written": "模型编写", "rule": "规则"}.get(report.get("origin"), "无")
        )
        return notes
    notes.append(
        f"模型请求 {report['requests']} 次，实际执行 {report['executions']} 次 · 提案来源 "
        + {"written": "模型编写", "rule": "规则"}.get(report.get("origin"), "无")
    )
    return notes


def console(job):
    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *args):
            pass

        def do_GET(self):
            if self.headers.get("Host") != host or self.path != "/" + job.nonce:
                self.send_error(403)
                return
            mode = (
                "只做复现与定位"
                if job.cfg.get("diagnose") == "only"
                else "封存回放"
                if "digest" in job.cfg
                else "纯规则"
                if job.cfg.get("rules")
                else "本地 Qwen3 8B 与规则"
            )
            version = (
                job.report.get("diagnosis", job.report).get("version", triage.VERSION)
                if job.cfg.get("diagnose")
                else "R5-03.6"
            )
            if job.cfg.get("semantic"):
                version = "R5-06 · 候选选择" if job.cfg.get("selection") else "R5-06 · 语义编辑"
            if job.cfg.get("intervention"):
                version = "R5-07 · 反事实验证"
            if job.cfg.get("contrast"):
                version = "R5-08 · 执行证据对照"
                if not job.cfg.get("rules"):
                    mode = (
                        "本地 "
                        + html.escape(
                            str((job.cfg.get("local_model") or {}).get("name", "Qwen3 8B"))
                        )
                        + " · 无规则回退"
                    )
            if job.cfg.get("portfolio"):
                version = "R5-09 · 多候选执行与择优"
                if not job.cfg.get("rules"):
                    mode = (
                        "本地 "
                        + html.escape(
                            str((job.cfg.get("local_model") or {}).get("name", "Qwen3 8B"))
                        )
                        + " 与规则协同"
                    )
            if job.cfg.get("feedback_repair"):
                version = "R5-10 · 语句编辑与执行反馈"
            buttons = ""
            if job.state in STEPS:
                op, label = STEPS[job.state]
                if job.state == "start" and job.cfg.get("diagnose") == "only":
                    label = "授权隔离复现与定位"
                buttons = f'<button name="op" value="{op}">{label}</button>'
                if job.state in ("review", "public", "verified"):
                    buttons += '<button name="op" value="reject">拒绝并结束</button>'
            info = html.escape(json.dumps(job.report, ensure_ascii=False, indent=2))
            report = job.report.get("diagnosis", job.report)
            notes = []
            if report.get("question"):
                notes.append(report["question"])
            if report.get("inferred"):
                notes.append(f"已从原版本自动获取 {report['inferred']} 组实际输出")
            if report.get("confirmed"):
                path, name, line = report["confirmed"]
                notes.append(f"两次复现一致 · {path}:{line} · {name}")
            for row in report.get("executed", []):
                notes.append(f"实际执行 · {row['path']} · {row['symbol']} · {row['lines']}")
            for edge in report.get("chain", [])[:8]:
                a, b = edge["caller"], edge["callee"]
                notes.append(f"静态调用 · {a[0]}:{edge['line']} {a[1]} → {b[0]} {b[1]}")
            if job.cfg.get("intervention") or job.cfg.get("contrast") or job.cfg.get("portfolio"):
                notes.extend(intervention_notes(job.report))
            panel = "<pre>" + html.escape(chr(10).join(notes)) + "</pre>" if notes else ""
            page = f"""<!doctype html><html lang="zh"><meta charset="utf-8"><meta name="viewport" content="width=device-width">
<title>AetherOS · 统一修复工作台</title><style>body{{max-width:880px;margin:5vh auto;padding:18px;background:#eff5f3;color:#153d3b;font:16px/1.65 system-ui;overflow-wrap:anywhere}}pre,article{{background:white;padding:18px;white-space:pre-wrap;border-radius:10px}}button{{background:#086759;color:white;border:none;border-radius:7px;font:inherit;padding:10px 18px;margin:8px 10px 0 0;cursor:pointer}}button+button{{background:#893e32}}</style>
<b>AetherOS　/　R5-10 · 本机工作台</b><h1>复现与修复 · {html.escape(job.state)}</h1>
<article>{html.escape(job.issue)}</article><p>{mode} · {version}　{html.escape(job.cfg["source"].rsplit("::", 1)[-1])}</p><p>绑定摘要　{job.binding}</p>{panel}<pre>{html.escape(job.patch or "暂无补丁")}</pre>
<form method="post">{buttons}</form><p>{html.escape(job.message)}</p>
<details open><summary>提案与执行记录</summary><pre>{info}</pre></details></html>"""
            self.send_response(200)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.send_header("Cache-Control", "no-store")
            self.send_header("Referrer-Policy", "same-origin")
            self.send_header(
                "Content-Security-Policy",
                "default-src 'none'; style-src 'unsafe-inline'; frame-ancestors 'none'; form-action 'self'",
            )
            self.end_headers()
            self.wfile.write(page.encode())

        def do_POST(self):
            if (
                self.headers.get("Host") != host
                or self.headers.get("Origin") != "http://" + host
                or self.path != "/" + job.nonce
                or not self.headers.get("Content-Length", "").isdigit()
                or int(self.headers["Content-Length"]) > 64
            ):
                self.send_error(403)
                return
            op = self.rfile.read(int(self.headers["Content-Length"])).decode("ascii", "ignore")
            job.nonce = secrets.token_hex(24)
            try:
                job.step(op.removeprefix("op="))
            except Exception:
                job.state = "blocked"
                job.message = "检查未完成，已停止。请核对本地依赖、输入与摘要。"
            self.send_response(303)
            self.send_header("Location", "/" + job.nonce)
            self.end_headers()

    server = HTTPServer(("127.0.0.1", 0), Handler)
    host = "127.0.0.1:" + str(server.server_port)
    return server, "http://" + host + "/" + job.nonce


def main(argv=None):
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument(
        "mode", choices=["diagnose", "web", "review", "propose", "batch", "grade", "verify"]
    )
    p.add_argument("config")
    p.add_argument("--checksum")
    a = p.parse_args(argv)
    if a.mode in ("batch", "grade"):
        return batch(a.config, a.mode == "grade")
    s = Session(a.config)
    if a.mode == "diagnose":
        return triage.diagnose(s.cfg["source"], read(s.cfg["ticket"]))[0]
    if a.mode == "verify":
        return replay(s, a.checksum)
    if a.mode == "web":
        server, url = console(s)
        print(url, flush=True)
        with server:
            server.serve_forever()
    if a.mode == "propose":
        s.action("propose")
        return s.report
    print(s.issue, s.binding)
    while s.state in STEPS:
        op, title = STEPS[s.state]
        if input(f"{title} [{op}] ") != op:
            break
        s.step(op)
        print(s.state, s.message)
        if op == "propose":
            print(s.patch, s.report)
    return s.state


if __name__ == "__main__":
    print(json.dumps(main(), ensure_ascii=False))
