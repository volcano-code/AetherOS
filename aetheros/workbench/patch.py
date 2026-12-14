"""Only the owner of a published local-model repair can export its exact tested change."""

from difflib import unified_diff
from hashlib import sha256
import json

from aetheros.ledger import canonical_json

from aetheros.approvals import ApprovalError
from aetheros.effects.gateway import content_digest
from aetheros.evaluation.agent_cases import PUBLIC
from aetheros.integrations.hermes.qwen_worker import MODEL, PIN
from aetheros.tasks.proposal_run import proposal_stream_id
from aetheros.workspaces.files import WorkspaceEdit


def digest(text):
    return sha256(text.encode()).hexdigest()


def patch_text(before, after):
    def lines(text):
        # Git uses LF boundaries, not every Unicode separator recognized by splitlines.
        parts = text.split("\n")
        return [s + "\n" for s in parts[:-1]] + ([parts[-1]] if parts[-1] else [])

    delta = unified_diff(lines(before), lines(after), "a/solution.py", "b/solution.py")
    return "".join(line if line.endswith("\n") else line + "\n\\ No newline at end of file\n"
                   for line in delta)


def export(host, job):
    if not host.local_model or job["status"] != "published":
        raise ApprovalError("patch_unavailable", 409)
    try:
        service = host.services(job).delivery
        _, stage, ref, _ = job["reviews"][-1]
        proposal, _ = service._read(ref)
        plan = proposal.plan
        task = PUBLIC[job["case_id"]]
        source = proposal.action.arguments["source"]
        report = host.store.verify_stream(proposal_stream_id(proposal.action.scope.task_id))[-1].payload
        tested = job["rounds"][-1]
        edit = WorkspaceEdit(task.path, digest(task.before), plan.replacement)
        if not (
            stage == "awaiting_delivery" and service.read_result(ref).status == "published"
            and plan.base.commit_sha == job["base_commit"] and plan.commit_sha == job["draft_commit"]
            and plan.path == task.path == "solution.py" and plan.replacement != task.before
            and {f.path: f.content for f in plan.base.files}[task.path] == task.before
            and tested["outcome"] == "passed" and tested["evidence_digest"]
            and tested["evidence_digest"] == source["test_evidence_digest"]
            and report["status"] == "accepted" and report["model"] == MODEL
            and report["usage_source"] == "ollama" and report["inference_profile"]["manifest_sha256"] == PIN
            and report["local_inference"]["response_sha256"] == report["response_sha256"]
            and content_digest(edit.to_dict()) == report["candidate_digest"]
        ):
            raise ValueError
        patch = patch_text(task.before, plan.replacement)
        return {
            "version": 1, "case": task.slug, "issue": job["issue_number"], "model": MODEL,
            "manifest_sha256": PIN, "base_commit": plan.base.commit_sha, "draft_commit": plan.commit_sha,
            "delivery_id": plan.run_id, "committed_at": plan.committed_at, "tree": plan.tree_sha,
            "source_sha256": digest(plan.replacement),
            "snapshot_digest": tested["snapshot_digest"], "test_evidence_digest": tested["evidence_digest"],
            "patch": patch, "patch_sha256": digest(patch),
            "generation": {k: json.loads(canonical_json(report[k]))
                           for k in ("request_sha256", "response_sha256", "candidate_digest",
                                     "provider_ms", "usage", "local_inference")},
        }
    except Exception:
        raise ApprovalError("patch_integrity_error", 409) from None
