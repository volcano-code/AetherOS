"""Freeze the comparison before the first evaluation query or inference."""

from pathlib import Path
import subprocess

from aetheros.integrations.hermes.workspace_client import parse_protocol_json
from . import admission, locator, pair_agent as agent, pair_edit, pair_judge, pair_score, proposal
from .admission import require
from .admit_catalog import CASES
from .admit_runner import fingerprint, prepare
from .pilot import TASKS
from .pilot_batch import save
from .snapshot import digest

ROOT = Path(__file__).resolve().parents[2]
PRIOR = ROOT / "docs/evidence/r4-04"
PROTOCOL = "b3335740a5bd7ca58bfd996bdd8cf0767b582a92a599532377fe3eb91bebbb4e"
REPORT = "8ee8d24d84b2bc777d318cb516e25f8facecf58a807c557b71cbfe90ed5aaa74"
# Also bind the code interpreting the protocol, prompt construction, tools and tests.
SOURCES = [
    *("aetheros/history/" + name + ".py" for name in (
        "admission", "admit_catalog", "admit_click", "admit_dotenv", "admit_humanize",
        "admit_runner", "humanize_contract", "locator", "pair_agent", "pair_batch", "pair_edit",
        "pair_judge", "pair_protocol", "pair_rejection", "pair_score", "pilot", "pilot_batch",
        "pilot_files", "pilot_review",
        "proposal", "repository", "snapshot")),
    *("aetheros/integrations/hermes/" + name + ".py" for name in (
        "completion", "local_qwen", "proposal_runtime", "qwen_worker", "workspace_client")),
    *("aetheros/retrieval/" + name + ".py" for name in ("host", "index", "protocol")),
    "aetheros/testing/backend.py", "aetheros/testing/snapshot.py", "aetheros/security/approval.py",
    "scripts/ci/retrieval_transport.py", "scripts/ci/build_retrieval.py",
    "scripts/aetheros_oss_pairs.py",
]


def load_checked(path, expected):
    raw = path.read_bytes()
    require(digest(raw) == expected, "unapproved artifact bytes")
    return parse_protocol_json(raw)


def inputs():
    plan = parse_protocol_json((PRIOR / "protocol.json").read_bytes())
    report = load_checked(PRIOR / "report.json", REPORT)
    recorded = admission.replay(plan, PROTOCOL, report)
    require(recorded["single_file"] == [s["case"] for s in pair_score.schedule()[::2]]
            and recorded["multi_file"] == ["C2"], "changed eligibility")
    return plan, report


def pilot_policy(task):
    return dict(schedule=pair_score.schedule(True), model=proposal.model_policy(),
                prompts=[agent.FIXED_SYSTEM, locator.QUERY, locator.PICK, locator.STRICT,
                         pair_edit.EDIT_SYSTEM],
                index=task.index().index.revision, issue=task.issue, revision=task.revision,
                limits=[agent.SECONDS, agent.TURNS, agent.EVIDENCE_BYTES],
                source_sha256={m.__name__: digest(Path(m.__file__).read_bytes())
                               for m in (agent, pair_score, locator, pair_edit, pair_judge)})


def protocol():
    plan, _ = inputs()
    tasks = []
    for slot in pair_score.schedule()[::2]:
        spec = next(s for s in plan["cases"] if s["case"]["key"] == slot["case"])
        case = spec["case"]
        tasks.append(dict(case=slot["case"], repo=case["repository"]["name"],
                          parent=case["parent"], readable=case["repository"]["readable"],
                          issue_sha256=spec["issue_sha256"], contract_sha256=fingerprint(spec),
                          image=spec["image"], dependencies_sha256=spec["dependencies_sha256"],
                          judge=[spec["native_sha256"], spec["independent_sha256"]]))
    model = proposal.model_policy()
    del model["system_sha256"]  # All systems supplied explicitly below.
    return dict(
        version="R4-05.1", dataset="public_historical_development", pilot_excluded="P0",
        admission=dict(protocol_sha256=PROTOCOL, report_sha256=REPORT, excluded=["C2"]),
        schedule=pair_score.schedule(), tasks=tasks, model=model, mcp_image=locator.MCP_IMAGE,
        prompts=dict(fixed=agent.FIXED_SYSTEM, query=locator.QUERY, rank=locator.PICK,
                     select=locator.STRICT, edit=pair_edit.EDIT_SYSTEM),
        comparison=dict(A="host_bm25_issue_top3_select_then_edit",
                        B="agent_query_mcp_search_rank_read_decide_then_edit",
                        common_index="parent_issue_projection_before_query", k=3,
                        editor="one_unique_replacement_inside_selected_parent_excerpt",
                        approval="scripted_digest_after_batch_freeze",
                        gates=["apply", "native", "independent", "reapply_and_repeat_both"]),
        limits=dict(network="none", paid_calls=0, retries=0, turns=agent.TURNS,
                    per_turn_output_tokens=proposal.BUDGET.output_tokens,
                    wall_seconds=agent.SECONDS, autonomous_locator_seconds=300,
                    source_bytes_including_repeats=agent.EVIDENCE_BYTES, mcp_searches=1,
                    mcp_reads=1, inference_calls_in_full_batch=agent.TURNS * len(pair_score.schedule()),
                    edited_files=1, human_edits=0),
        metrics=dict(denominator=5, primary="100 * (only_B - only_A) / 5",
                     diagnostic="both_arms_have_observed_test_outcomes",
                     incomplete="not_passed_keep_denominator_unknown_usage_null",
                     interruption="seal_without_retry_and_mark_later_slots_missing",
                     secondary=["located", "applied", "calls", "tokens", "elapsed_ms", "by_repo"],
                     hypothesis="B passes more tasks than A within the same ceilings",
                     decision="positive: optional B; zero: compare cost and stability; negative: keep A"),
        source_sha256={name: digest((ROOT / name).read_bytes()) for name in SOURCES},
    )


def freeze(path):
    save(path, protocol())
    return digest(path.read_bytes())


def check(path, approved):
    actual = load_checked(path, approved)
    require(fingerprint(actual) == fingerprint(protocol()), "comparison protocol drift")
    return actual


def preflight(repo, *, images=False):
    """Review all dependencies without querying either strategy on a formal task."""
    plan, _ = inputs()
    checks = []
    for key in (s["case"] for s in pair_score.schedule()[::2]):
        case = next(c for c in CASES if c.key == key)
        entry = next(s for s in plan["cases"] if s["case"]["key"] == key)
        spec, *_ = prepare(case, repo, entry["image"])
        require(fingerprint(entry) == fingerprint(spec), "fixture drift")
        task = agent.view(key, repo)
        refs = locator.References(task.files, task.revision)
        refs.focus("offline capacity check")
        require({item[0]["path"] for item in refs.records.values()} == task.files.keys(),
                "missing module projection")
        checks.append(dict(id=key, manifest_sha256=fingerprint(refs.manifest),
                           modules=len(task.files), contract_sha256=fingerprint(spec)))
    checked = []
    if images:
        from aetheros.integrations.hermes.local_qwen import _mounts
        _mounts()  # hashes local CPU libraries, Ollama and the model files
        policy = protocol()
        ids = {locator.MCP_IMAGE, proposal.HERMES, policy["model"]["local"]["image_id"],
               *(s["image"] for s in policy["tasks"])}
        for image in sorted(ids):
            output = subprocess.check_output(
                ["docker", "image", "inspect", "--format", "{{.Id}}", image],
                env={"PATH": "/usr/bin:/bin"}, timeout=20)
            require(output.decode().strip() == image, "missing local image")
            checked.append(image)
    return dict(tasks=checks, images=checked, model_calls=0, formal_runs=0)


def pilot_spec():
    t = TASKS[0]
    return dict(parent=dict(commit=t.parent, tree=t.tree), suites=t.suites(), image=t.image)
