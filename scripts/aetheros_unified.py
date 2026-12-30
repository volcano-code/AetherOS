"""R5-04: local review console, terminal and batch use one proposal/session engine."""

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
from scripts import aetheros_causal_propose as engine, aetheros_causal_contract as tests
from aetheros.history.admission import require
from aetheros.history.snapshot import digest
from aetheros.workbench.local_repository import git


def read(file):
    return json.loads(Path(file).read_bytes())


def seal(value):
    return digest(json.dumps(value, ensure_ascii=False, allow_nan=False).encode())


def propose(cfg):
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


def apply(plan, path, patch):
    require(
        path in plan.parent
        and patch.startswith(f"--- a/{path}\n+++ b/{path}\n")
        and patch.count(chr(10) + "+++ ") == 1,
        "single package file required",
    )
    with TemporaryDirectory() as temp:
        target = Path(temp) / path
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(plan.parent[path])
        git(temp, "apply", "--whitespace=nowarn", "-", data=patch.encode())
        changed = target.read_bytes()
        require(changed != plan.parent[path], "empty edit")
        git(temp, "apply", "--reverse", "-", data=patch.encode())
        require(target.read_bytes() == plan.parent[path], "rollback mismatch")
    return plan.parent | {path: changed}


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
    modified = apply(plan, task["path"], patch)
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
            self.report, self.patch = propose(self.cfg)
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
        cfg = dict(self.cfg, digest=self.report["digest"])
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
            target = Path(cfg["output"]) / "delivery.json"
            with target.open("x") as f:
                json.dump(payload, f)
            self.state = "delivered"
            return digest(target.read_bytes())
        receipt = check(cfg, patch, op == "independent")
        require(self.pin() == self.binding, "inputs changed during checks")
        self.receipts[op] = receipt
        self.state = ("public" if op == "public" else "verified") if receipt["passed"] else "failed"


def replay(session, checksum):
    require(session.pin() == session.binding, "changed inputs")
    cfg = session.cfg
    data = (Path(cfg["output"]) / "delivery.json").read_bytes()
    require(digest(data) == checksum, "wrong delivery digest")
    bundle = json.loads(data)
    require(
        bundle["binding"] == session.binding and bundle["version"] == "R5-04", "changed contract"
    )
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


def console(job):
    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *args):
            pass

        def do_GET(self):
            if self.headers.get("Host") != host or self.path != "/" + job.nonce:
                self.send_error(403)
                return
            mode = (
                "封存回放"
                if "digest" in job.cfg
                else "纯规则"
                if job.cfg.get("rules")
                else "本地 Qwen3 8B 与规则"
            )
            buttons = ""
            if job.state in STEPS:
                op, label = STEPS[job.state]
                buttons = f'<button name="op" value="{op}">{label}</button>'
                if job.state in ("review", "public", "verified"):
                    buttons += '<button name="op" value="reject">拒绝并结束</button>'
            info = html.escape(json.dumps(job.report, ensure_ascii=False, indent=2))
            page = f"""<!doctype html><html lang="zh"><meta charset="utf-8"><meta name="viewport" content="width=device-width">
<title>AetherOS · 统一修复工作台</title><style>body{{max-width:880px;margin:5vh auto;padding:18px;background:#eff5f3;color:#153d3b;font:16px/1.65 system-ui;overflow-wrap:anywhere}}pre,article{{background:white;padding:18px;white-space:pre-wrap;border-radius:10px}}button{{background:#086759;color:white;border:none;border-radius:7px;font:inherit;padding:10px 18px;margin:8px 10px 0 0;cursor:pointer}}button+button{{background:#893e32}}</style>
<b>AetherOS　/　R5-04 · 本机工作台</b><h1>补丁审核 · {html.escape(job.state)}</h1>
<article>{html.escape(job.issue)}</article><p>{mode} · R5-03.6　{html.escape(job.cfg["source"].rsplit("::", 1)[-1])}</p><p>绑定摘要　{job.binding}</p><pre>{html.escape(job.patch or "暂无补丁")}</pre>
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
    p.add_argument("mode", choices=["web", "review", "propose", "batch", "grade", "verify"])
    p.add_argument("config")
    p.add_argument("--checksum")
    a = p.parse_args(argv)
    if a.mode in ("batch", "grade"):
        return batch(a.config, a.mode == "grade")
    s = Session(a.config)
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
