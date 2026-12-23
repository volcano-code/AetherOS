"""Explicitly enabled, single-flight local runs. No remote repositories or provider selection."""
import asyncio
from copy import deepcopy
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Lock, Thread
from time import monotonic_ns

from aetheros.approvals import ApprovalError
from aetheros.history import study_v4 as study
from aetheros.history.admission import require
from .repair_view import event_step, live_steps

PLAN = "85bc405ba7433b2d1da824ceed9fd7dc8ca9f99b418ca3176defaa10c2b4a5e4"


def _agent():
    from aetheros.history import adaptive
    return adaptive


def evaluate(case, root, plan, row, folder, *, agent, approved):
    """Seal a single demonstration, then independently check only its final eligible edit."""
    controls = plan["controls"][case.key]
    parent = controls["public"]["parent"]
    seen = set()
    study.validate_controls(plan["controls"], seen)
    require(agent.binding(PLAN) == approved and row.get("reused", 0) == 0, "unexpected live binding")
    proposal, patches = agent.replay(case.key, case.inputs(root), parent, approved, row, seen)
    require(proposal == row["proposal"] and row["case"] == case.key
            and len(patches) == len(proposal["attempts"]), "live replay mismatch")
    steps = live_steps(row)
    final = study._final(row)
    if final["proposal"]["status"] != "proposed":
        steps.append(dict(label="独立判题", text="最终方案未满足准入条件，未执行独立判题和干净复验。"))
        return final["proposal"]["status"], steps
    event = row["events"][-1]
    require(event["stage"] == "probe" and "public" in event and "failure" not in event
            and event["public"]["matched"] == event["public"]["total"] > 0
            and study.agent.classify(parent, event["public"]) == "public_pass"
            and patches[-1] and study.digest(patches[-1]) == final["proposal"]["patch_sha256"],
            "unconfirmed candidate")
    frozen = folder / "frozen.json"
    study.save(frozen, dict(plan_sha256=PLAN, strategy_sha256=approved, rows=[row]))
    batch = study.digest(frozen.read_bytes())
    grant = study.pair_batch.approval(final, batch)
    require(grant["status"] == "approved", "missing approval")
    study.save(folder / "grade.started", grant)
    expected = final["proposal"]["candidate_sha256"]
    tree, module = case.apply(root, patches[-1], expected)
    require(event["tree"] == tree and study.digest(module) == expected, "candidate changed")
    _, native = case.judge_files(root)
    after = case.assess(module, native)
    clean = []
    if all(r["matched"] == r["total"] for r in after):
        fresh = case.apply(root, patches[-1], expected)
        require(fresh == (tree, module), "inconsistent fresh copy")
        clean = case.assess(fresh[1], native)
    grade = dict(grant=grant, tree=tree, after=after, clean=clean)
    status = study._grade(final, grade, batch, controls["fixed"], seen)
    steps.extend(
        dict(label=label, text=" · ".join(f"{r['suite']} {r['matched']}/{r['total']}" for r in runs))
        for label, runs in (("独立判题", after), ("干净复验", clean)) if runs
    )
    return status, steps


def execute(root, key, progress):
    # This part cannot dispatch a model or a test. A setup error is safe to retry.
    try:
        cases = {case.key: case for case in study.holdout.cohort()}
        if not all(case.directory(root).is_dir() for case in cases.values()):
            return "setup_failed", [dict(label="仓库准备失败", text=(
                "请检查配置目录下的 ComfyUI 和 AutoResearchClaw。未启动推理，可在修复目录后重试。"
            ))]
        agent = _agent()
        approved = agent.binding(PLAN)
        plan = study.approved_plan(root, study.PUBLIC / "plan.json", PLAN)
        case = cases[key]
        parent = plan["controls"][key]["public"]["parent"]
        workspace = TemporaryDirectory(prefix="aetheros-live-")
    except Exception:
        return "setup_failed", [dict(label="启动检查失败", text=(
            "请检查本机策略、冻结计划、上游仓库版本和临时目录权限。未启动推理，可修复后重试。"
        ))]
    with workspace as tmp:
        folder = Path(tmp)
        row = asyncio.run(agent.run(case, root, parent, approved, folder / key, progress=progress))
        return evaluate(case, root, plan, row, folder, agent=agent, approved=approved)


class RepairLive:
    """Expose only the latest ephemeral job to the local demo operator."""

    def __init__(self, credentials, root):
        self.credentials = credentials
        self.root = Path(root).expanduser().resolve()
        self.lock = Lock()
        self.job = dict(enabled=True, case="", state="idle", steps=[], status="", tokens=None, elapsed_ms=0)

    def _check(self, principal):
        self.credentials.guard(principal)
        if principal.owner_id != "demo:operator":
            raise ApprovalError("forbidden", 403)

    def snapshot(self, principal):
        self._check(principal)
        with self.lock:
            result = deepcopy(self.job)
            if result["state"] == "running":
                result["elapsed_ms"] = (monotonic_ns() - self.start) // 1_000_000
            return result

    def submit(self, principal, data):
        if type(data) is not dict or set(data) != {"case"} or data["case"] not in study.SCHEDULE:
            raise ApprovalError("invalid_repair_case")
        key = data["case"]
        with self.lock:
            self._check(principal)
            if self.job["state"] in ("running", "unknown"):
                raise ApprovalError("repair_live_busy", 409)
            self.start = monotonic_ns()
            self.job = dict(enabled=True, case=key, state="running", steps=[], status="", tokens=None, elapsed_ms=0)
            try:
                Thread(target=self._work, args=(key,), daemon=False, name="local-repair").start()
            except (RuntimeError, OSError):
                self.job.update(state="failed", status="setup_failed", steps=[
                    dict(label="启动失败", text="后台线程未启动，请检查系统资源后重试。")
                ])
                raise ApprovalError("repair_start_failed", 503) from None
            return deepcopy(self.job)

    def _work(self, key):
        costs = []

        def progress(event, elapsed):
            step = event_step(event)
            if event["stage"] not in ("read", "probe"):
                metrics = event["turn"]["metrics"] if "turn" in event else event["error"]
                costs.append((metrics["usage"] or {}).get("total_tokens"))
            with self.lock:
                self.job["steps"].append(step)
                self.job["tokens"] = sum(costs) if costs and None not in costs else None

        try:
            status, steps = execute(self.root, key, progress)
        except Exception:
            status, steps = "unknown", None
        state = status if status in ("passed", "unknown") else "failed"
        with self.lock:
            if steps is not None:
                self.job["steps"] = steps
            if state == "unknown":
                self.job["steps"].append(dict(label="执行结果待核实", text=(
                    "已停止接受新任务，避免重复执行。请先核实本机容器和任务记录，再重启工作台。"
                )))
            self.job.update(status=status, state=state, elapsed_ms=(monotonic_ns() - self.start) // 1_000_000)
