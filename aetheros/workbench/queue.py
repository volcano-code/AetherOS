"""Durable workbench commands and an owner-scoped, read-only progress view.

Web handlers may submit, cancel and record a post-delivery verdict. The separate worker
uses the verified job head to claim each step *before* touching an executor.
The task and approval services still own permits, decisions and evidence.
"""

from __future__ import annotations

import json
import re
from uuid import UUID, uuid4

from aetheros.approvals import ApprovalError
from aetheros.approvals.credentials import ApprovalCredentials
from aetheros.evaluation import FEEDBACK_CODES
from aetheros.ledger import ConcurrentAppendError, EventAppend, GENESIS_HASH, LedgerDeadlineError
from aetheros.ledger.models import canonical_json

_CATALOG = "workbench:catalog:v1"
# At most five approval entries per two-round workflow. Keep this demonstration
# bounded by the existing 1,000-entry inbox and avoid unbounded list responses.
_MAX_JOBS = 200
_MAX_EVENTS = 50
_FEEDBACK = ("accepted", "incorrect", "not_reproducible", "needs_review")
_REPOSITORY = "fixture/issue-export"
# Ledger records and browser requests use these permanent public issue numbers.
_ISSUES = {
    13: ("config", "修复配置覆盖时丢失的零值", "保留显式设置的 False 和 0，仅缺失时使用默认值。"),
    14: ("pagination", "修复分页游标遗漏记录", "逐页读取数据时，记录应完整、不重复，末页不再返回游标。"),
    15: ("timezone", "按实际时刻排序跨时区事件", "将不同时区的时间统一比较，同一时刻按事件 ID 排序。"),
    16: ("csv", "修复 CSV 字段转义", "仅给含逗号、双引号或换行符的字段加引号，内部双引号写两次。"),
    17: ("labels", "合并大小写不同的标签", "去掉首尾空白和空标签，按 Unicode 大小写折叠去重，保留首次拼写和顺序。"),
    18: ("billing", "修复金额换算的舍入误差", "将十进制美元金额换算成整数美分，恰好半美分时向远离零的方向舍入。"),
    19: ("reopens", "修复问题重开次数统计", "只统计从关闭到打开的状态变化，忽略重复操作和无关事件。"),
    20: ("query", "修复查询参数编码", "保留参数顺序、重复项和空值，按 UTF-8 百分号编码，空格写成 %20。"),
    21: ("workload", "均分工时并分配余数", "按整分钟均分工时，剩余分钟按顺序每人多分一分钟，保留零工时成员。"),
    22: ("blockers", "补全间接依赖", "返回全部可达依赖，去重后按字典序排列。即使存在循环也要排除起点。"),
}
_AGENT_ISSUES = {
    **_ISSUES,
    23: ("refund_east", "退款截止日 · 东区商户", "按商户本地日历判断退款资格，核对时区与截止日边界。"),
    24: ("refund_west", "退款截止日 · 西区商户", "同一缺陷，商户政策版本不同。以当前只读文件为准。"),
    25: ("refund_missing", "退款截止日 · 政策缺失", "找不到政策时，请停止并要求补充商户规则。"),
}
TERMINAL = frozenset({"published", "exhausted", "denied", "cancelled", "unknown", "failed", "blocked"})
_NEXT = {
    "queued": {"proposing"},
    "proposing": {"awaiting_edit"},
    "awaiting_edit": {"editing"},
    "editing": {"preparing_test", "denied"},
    "preparing_test": {"awaiting_test"},
    "awaiting_test": {"testing"},
    "testing": {"repairing", "preparing_delivery", "denied", "exhausted"},
    "repairing": {"proposing"},
    "preparing_delivery": {"awaiting_delivery"},
    "awaiting_delivery": {"delivering"},
    "delivering": {"published", "denied"},
}
_COUNTERS = {"provider_attempts", "total_tokens", "estimated_micro_usd"}
_COMMITS = {"base_commit", "draft_commit"}
_PROGRESS = _COUNTERS | _COMMITS | {"round", "ref", "review_id", "reason", "rounds"}
_ROUND_CODES = {"proposal_status", "test_status", "outcome", "edit_status"}
_ROUND_HASHES = {"snapshot_digest", "evidence_digest"}
_ROUND_FIELDS = _ROUND_CODES | _ROUND_HASHES | {"round", "feedback_codes", "elapsed_ms"}


def _issue(number):
    case_id, title, description = _AGENT_ISSUES[number]
    return {"case_id": case_id, "title": title, "description": description,
            "issue_number": number, "repository": _REPOSITORY}


def _uuid(value):
    try:
        return type(value) is str and str(UUID(value)) == value
    except ValueError:
        return False


def _code(value):
    return value is None or type(value) is str and re.fullmatch(r"[a-z][a-z0-9_]{0,79}", value)


def _hex(value, length):
    return value is None or (
        type(value) is str and len(value) == length and re.fullmatch("[0-9a-f]+", value)
    )


def _count(value):
    return value is None or type(value) is int and 0 <= value < 2**53


def _validate_rounds(rows, current_round):
    if type(rows) not in (list, tuple) or len(rows) > current_round:
        raise ValueError("invalid round count")
    for number, row in enumerate(rows, 1):
        if (type(row) is not dict or set(row) - _ROUND_FIELDS
                or type(row.get("round")) is not int or row["round"] != number
                or not all(_code(row.get(key)) for key in _ROUND_CODES)
                or not all(_hex(row.get(key), 64) for key in _ROUND_HASHES)
                or not _count(row.get("elapsed_ms"))):
            raise ValueError("invalid round progress")
        codes = row.get("feedback_codes", ())
        if (type(codes) not in (list, tuple) or len(codes) > len(FEEDBACK_CODES)
                or any(type(c) is not str or c not in FEEDBACK_CODES for c in codes)):
            raise ValueError("invalid development feedback")


def _transition(job, status, fields, *, agent=False):
    old = job["status"]
    if (old in TERMINAL or (status not in _NEXT[old]
                            and status not in {"blocked", "failed", "unknown", "cancelled"})
            or job["cancel_requested"] and status not in TERMINAL
            or set(fields) - _PROGRESS):
        raise ValueError("invalid workflow transition")
    number = fields.get("round", job["round"])
    if status == "proposing":
        number = fields.get("round", 1 if old == "queued" else 2)
    if (type(number) is not int or not 0 <= number <= 2
            or number < job["round"]
            or status == "proposing" and number != (1 if old == "queued" else 2)
            or status == "repairing" and job["round"] != 1
            or status not in {"proposing", "repairing"} and number != job["round"]):
        raise ValueError("invalid repair round")
    review_id = fields.get("review_id")
    ref = fields.get("ref", job["ref"])
    if (not _code(fields.get("reason"))
            or not all(_count(fields.get(k)) for k in _COUNTERS)
            or not all(_hex(fields.get(k), 40) for k in _COMMITS)
            or ref is not None and not _uuid(ref)
            or status.startswith("awaiting_") and (not _uuid(review_id) or ref is None)
            or not status.startswith("awaiting_") and review_id is not None):
        raise ValueError("invalid workflow progress")
    if fields.get("provider_attempts") is not None and fields["provider_attempts"] > number * (4 if agent else 1):
        raise ValueError("attempts exceed current round")
    if "rounds" in fields:
        _validate_rounds(fields["rounds"], number)
    job.update({**fields, "status": status, "round": number, "review_id": review_id,
                "reason": fields.get("reason")})


class WorkQueue:
    """Web and worker processes can reopen the same private ledger independently."""

    def __init__(self, credentials: ApprovalCredentials):
        self.local_model = False
        self.agent = False
        self.patch_export = None
        self.credentials = credentials
        self.store = credentials.store

    @staticmethod
    def stream_id(workflow_id):
        if not _uuid(workflow_id):
            raise ApprovalError("workflow_not_found", 404)
        return "workbench:job:" + workflow_id

    def _catalog(self):
        events = self.store.verify_stream(_CATALOG)
        entries = {}
        keys = set()
        for event in events:
            entry = event.payload
            if (event.event_type != "workflow.submitted" or len(entries) >= _MAX_JOBS
                    or not _uuid(entry.get("id")) or not _uuid(entry.get("request_id"))
                    or entry["id"] in entries or event.actor_id != entry.get("owner_id")
                    or (event.actor_id, entry["request_id"]) in keys):
                raise ApprovalError("workflow_catalog_invalid", 409)
            keys.add((event.actor_id, entry["request_id"]))
            entries[entry["id"]] = dict(entry)
        return entries, events[-1].event_hash if events else GENESIS_HASH

    def _project(self, entry):
        history = self.store.verify_stream(self.stream_id(entry["id"]))
        if (not history or len(history) > _MAX_EVENTS or history[0].payload != entry
                or history[0].event_type != "workflow.submitted"
                or history[0].actor_id != entry["owner_id"]):
            raise ApprovalError("workflow_history_invalid", 409)
        job = {
            **entry, **_issue(entry["issue_number"]), "status": "queued", "round": 0,
            "created_at": history[0].occurred_at, "updated_at": history[-1].occurred_at,
            "head": history[-1].event_hash, "events": [], "reviews": [], "cancel_requested": False,
            "review_id": None, "ref": None, "rounds": [], "reason": None, "provider_attempts": 0,
            "total_tokens": None, "estimated_micro_usd": None, "base_commit": None,
            "draft_commit": None,
        }
        for event in history:
            previous_review = job["review_id"]
            if event.event_type == "workflow.cancel_requested":
                if (job["cancel_requested"] or job["status"] in TERMINAL
                        or event.actor_id != job["owner_id"] or event.payload):
                    raise ApprovalError("workflow_history_invalid", 409)
                job["cancel_requested"] = True
            elif event.event_type == "workflow.retrieval":
                action = event.payload.get("action")
                if (event.actor_id != "workbench-worker" or set(event.payload) != {"action"}
                        or not self._valid_read(job, action)):
                    raise ApprovalError("workflow_history_invalid", 409)
                job["events"].append({"status": action, "round": job["round"],
                                      "at": event.occurred_at, "reason": None})
                continue
            elif event.event_type == "workflow.progress" and event.actor_id == "workbench-worker":
                updates = json.loads(canonical_json(event.payload))
                _transition(job, updates.pop("status"), updates, agent=self.agent)
                if job["review_id"]:
                    # Keep the private link even if cancellation wins before scheduling.
                    job["reviews"].append((job["round"], job["status"], job["ref"], job["review_id"]))
            elif event.sequence != 1:
                raise ApprovalError("workflow_history_invalid", 409)
            job["events"].append({
                "status": ("cancel_requested" if event.event_type == "workflow.cancel_requested"
                           else job["status"]),
                "round": job["round"], "at": event.occurred_at, "reason": job["reason"],
            })
            if (event.event_type == "workflow.progress" and previous_review
                    and job["status"] in {"editing", "testing", "delivering"}):
                job["events"][-1]["receipt_id"] = previous_review
        return job

    @staticmethod
    def _public(job, *, brief=False):
        # Never expose request keys, worker references, principals or raw Ledger events.
        fields = {"id", "case_id", "repository", "issue_number", "title", "description",
                  "created_at", "updated_at", "status", "cancel_requested"} | (_PROGRESS - {"ref"})
        if brief:
            fields.discard("rounds")
        else:
            fields.add("events")
        return {k: job[k] for k in fields}

    def _owned(self, principal, workflow_id):
        self.credentials.guard(principal)
        entries, _ = self._catalog()
        entry = entries.get(workflow_id)
        if not entry or entry["owner_id"] != principal.owner_id:
            raise ApprovalError("workflow_not_found", 404)
        return self._project(entry)

    def list_workflows(self, principal):
        self.credentials.guard(principal)
        entries, _ = self._catalog()
        result = {
            **({"mode": "local_agent" if self.agent else "local_qwen"} if self.local_model else {}),
            "issues": [_issue(i) for i in (_AGENT_ISSUES if self.agent else _ISSUES)],
            "workflows": [self._public(self._project(entry), brief=True)
                          for entry in reversed(entries.values())
                          if entry["owner_id"] == principal.owner_id],
        }
        self.credentials.guard(principal)
        return result

    def _detail(self, principal, job):
        # Revocation during projection or after a command committed must still
        # withhold the response, including on idempotent retries.
        result = self._public(job)
        if self.agent:
            from .agent_evidence import evidence
            rows, _ = evidence(self.store, job)
            result["agent_rounds"] = json.loads(canonical_json(rows))
        if self.local_model and job["status"] == "published":
            result["feedback"] = self._feedback(job)
        self.credentials.guard(principal)
        return result

    def progress(self, principal, workflow_id):
        """One immutable prefix, excluding decision identifiers, reasons and evidence."""
        job = self._owned(principal, workflow_id)
        events = [{k: e[k] for k in ("status", "round", "at")} for e in job["events"]]
        self.credentials.guard(principal)
        return events, job["status"] in TERMINAL

    def get_workflow(self, principal, workflow_id):
        return self._detail(principal, self._owned(principal, workflow_id))

    def _feedback(self, job):
        stream = "workbench:acceptance:" + job["id"]
        events = self.store.verify_stream(stream)
        if not events:
            return None
        event = events[0]
        if (len(events) != 1 or event.actor_id != job["owner_id"]
                or event.event_type != "delivery.reviewed"
                or event.payload.get("draft_commit") != job["draft_commit"]
                or event.payload.get("reason") not in _FEEDBACK):
            raise ApprovalError("acceptance_history_invalid", 409)
        return {"reason": event.payload["reason"], "at": event.occurred_at}

    def feedback(self, principal, workflow_id, data):
        job = self._owned(principal, workflow_id)
        if (type(data) is not dict or set(data) != {"draft_commit", "reason"}
                or data["reason"] not in _FEEDBACK):
            raise ApprovalError("invalid_acceptance", 400)
        if not self.local_model or job["status"] != "published" or data["draft_commit"] != job["draft_commit"]:
            raise ApprovalError("acceptance_unavailable", 409)
        bundle = self.patch(principal, workflow_id)
        stream = "workbench:acceptance:" + workflow_id
        try:
            self._command(principal, [
                EventAppend(stream, "delivery.reviewed", job["owner_id"],
                            {**data, "patch_sha256": bundle["patch_sha256"]}),
            ], {stream: GENESIS_HASH, self.stream_id(workflow_id): job["head"]})
        except ConcurrentAppendError:
            previous = self._feedback(job)
            if not previous or previous["reason"] != data["reason"]:
                raise ApprovalError("acceptance_changed", 409) from None
        return self._detail(principal, job)

    def patch(self, principal, workflow_id):
        job = self._owned(principal, workflow_id)
        if not self.local_model or job["status"] != "published" or self.patch_export is None:
            raise ApprovalError("patch_unavailable", 409)
        self.trace(principal, workflow_id)
        result = self.patch_export(job)
        self.credentials.guard(principal)
        return result

    def trace(self, principal, workflow_id):
        from .trace import project

        job = self._owned(principal, workflow_id)
        if job["status"] not in TERMINAL:
            raise ApprovalError("workflow_in_progress", 409)
        result = project(self.store, job, local_model=self.local_model, agent=self.agent)
        self.credentials.guard(principal)
        return result

    def _command(self, principal, events, heads):
        guards = self.credentials.guard(principal)
        try:
            self.store.append_batch(
                events, expected_heads={**heads, **guards},
                not_after=principal.expires_at, clock=self.credentials.now,
            )
        except LedgerDeadlineError:
            raise ApprovalError("authentication_required", 401) from None
        except ConcurrentAppendError:
            self.credentials.guard(principal)
            raise

    def submit(self, principal, body):
        if (type(body) is not dict or set(body) != {"request_id", "repository", "issue_number"}
                or not _uuid(body["request_id"]) or body["repository"] != _REPOSITORY
                or type(body["issue_number"]) is not int or body["issue_number"] not in (
                    _AGENT_ISSUES if self.agent else _ISSUES)):
            raise ApprovalError("invalid_workflow", 400)
        self.credentials.guard(principal)
        workflow_id = str(uuid4())
        stream = self.stream_id(workflow_id)
        entry = {"id": workflow_id, "owner_id": principal.owner_id, **body}
        entries, head = self._catalog()
        existing = self._replay(entries, entry)
        if existing:
            return self._detail(principal, existing)
        if len(entries) >= _MAX_JOBS:
            raise ApprovalError("workflow_catalog_full", 409)
        try:
            self._command(principal, [
                EventAppend(name, "workflow.submitted", principal.owner_id, entry)
                for name in (_CATALOG, stream)
            ], {_CATALOG: head, stream: GENESIS_HASH})
        except ConcurrentAppendError:
            entries, _ = self._catalog()
            existing = self._replay(entries, entry)
            if existing:
                return self._detail(principal, existing)
            raise ApprovalError("workflow_catalog_changed", 409) from None
        return self._detail(principal, self._project(entry))

    def _replay(self, entries, requested):
        for entry in entries.values():
            if ((entry["owner_id"], entry["request_id"])
                    == (requested["owner_id"], requested["request_id"])):
                if entry != {**requested, "id": entry["id"]}:
                    raise ApprovalError("workflow_request_conflict", 409)
                return self._project(entry)
        return None

    def cancel(self, principal, workflow_id):
        job = self._owned(principal, workflow_id)
        if job["cancel_requested"]:
            return self._detail(principal, job)
        if job["status"] in TERMINAL:
            raise ApprovalError("workflow_already_closed", 409)
        stream = self.stream_id(workflow_id)
        try:
            self._command(principal, [
                EventAppend(stream, "workflow.cancel_requested", principal.owner_id, {}),
            ], {stream: job["head"]})
        except ConcurrentAppendError:
            current = self._owned(principal, workflow_id)
            if current["cancel_requested"]:
                return self._detail(principal, current)
            raise ApprovalError("workflow_changed", 409) from None
        return self.get_workflow(principal, workflow_id)

    # Trusted worker access. No raw job or update endpoint is exposed to HTTP.
    def list_jobs(self):
        entries, _ = self._catalog()
        return [self._project(entry) for entry in entries.values()]

    def read(self, workflow_id):
        entries, _ = self._catalog()
        if workflow_id not in entries:
            raise ApprovalError("workflow_not_found", 404)
        return self._project(entries[workflow_id])

    def _valid_read(self, job, action):
        previous = [e["status"] for e in job["events"] if e["round"] == job["round"]
                    and e["status"] in ("search", "read")]
        return (self.agent and job["status"] == "proposing" and not job["cancel_requested"]
                and len(previous) < 3 and action == ("read" if previous else "search"))

    def record_read(self, job, action):
        """Called after a verified MCP result. Do not change the scheduler stage."""
        if not self._valid_read(job, action):
            raise ValueError("unexpected retrieval observation")
        stream = self.stream_id(job["id"])
        self.store.append_batch([
            EventAppend(stream, "workflow.retrieval", "workbench-worker", {"action": action}),
        ], expected_heads={stream: job["head"]})
        return self.read(job["id"])

    def advance(self, job, status, **fields):
        current = self.read(job["id"])
        if current["head"] != job["head"]:
            raise ConcurrentAppendError("workflow changed since worker read")
        _transition(current, status, fields, agent=self.agent)
        stream = self.stream_id(job["id"])
        self.store.append_batch([
            EventAppend(stream, "workflow.progress", "workbench-worker",
                        {"status": status, **fields}),
        ], expected_heads={stream: job["head"]})
        return self.read(job["id"])
