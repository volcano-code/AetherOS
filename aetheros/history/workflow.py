"""Versioned intake and single-use approvals on the existing event ledger."""

import asyncio
from pathlib import Path
import re
import tempfile

from aetheros.ledger.models import canonical_json
from aetheros.ledger.store import GENESIS_HASH
from .contract import TEST_IMAGE, contract, run_suite
from .proposal import generate, goal_for, model_policy, render
from .snapshot import BLOB, LICENSE_SHA, PARENT, REPOSITORY, SOURCE_SHA, TARGET, TREE, checkout, digest

STREAM = "history"
ACTIONS = {"ready": "reproduce", "reproduced": "propose", "proposed": "apply",
           "applied": "test", "tested": "export"}


def manifest():
    return dict(version=1, repository=REPOSITORY, parent=PARENT, tree=TREE, target=TARGET,
                blob=BLOB, source_sha256=SOURCE_SHA, license_sha256=LICENSE_SHA,
                suites=contract(), test_image=TEST_IMAGE, inference=model_policy())


def intake(data):
    if type(data) is not dict or data.keys() - {"problem", "acceptance"}:
        raise ValueError("only problem and acceptance are accepted")
    fields = {}
    for key in ("problem", "acceptance"):
        value = data.get(key, "")
        if (type(value) is not str or len(value.encode()) > 1500
                or any(not c.isprintable() and c != "\n" for c in value)):
            raise ValueError("invalid intake")
        fields[key] = value.strip()
    questions = []
    subject = r"get_file_info|文件时间|file timestamps?"
    if (not re.search(subject, fields["problem"], re.I)
            or not re.search(r"\w", re.sub(subject, "", fields["problem"], flags=re.I))):
        questions.append("请说明 get_file_info 的文件时间异常。")
    for pattern, question in (
        (r"\bmodified\b", "是否覆盖 modified？"), (r"\bcreated\b", "是否覆盖 created？"),
        (r"毫秒|milliseconds?|\bms\b", "是否按毫秒返回？"),
        (r"整数|integer|\bint\b", "返回类型是否为整数？"),
        (r"截断|truncat", "不足一毫秒部分如何截断？"),
    ):
        if not re.search(pattern, fields["acceptance"], re.I):
            questions.append(question)
    if re.search(r"不要|不应|无需|禁止|四舍五入|微秒|\b(not|never|microseconds|rounded)\b",
                 fields["acceptance"], re.I):
        questions.append("验收描述可能有冲突，请用肯定句说明两个字段的单位和取整方式。")
    return fields, questions


class Replay:
    def __init__(self, store):
        self.store = store
        self.events = store.verify_stream(STREAM)
        self.head = self.events[-1].event_hash if self.events else GENESIS_HASH
        self.stage = self.events[-1].event_type if self.events else "new"

    def _record(self, stage, payload, actor="host"):
        event = self.store.append(stream_id=STREAM, actor_id=actor, event_type=stage,
                                  payload=payload, expected_previous_hash=self.head)
        self.events += (event,)
        self.head, self.stage = event.event_hash, stage

    def _get(self, stage):
        return next(x.payload for x in reversed(self.events) if x.event_type == stage)

    def submit(self, data, previous=None):
        if (self.stage not in {"new", "clarify"}
                or previous != (None if self.stage == "new" else self.head)):
            raise ValueError("stale request")
        request, questions = intake(data)
        self._record("clarify" if questions else "ready",
                     dict(version=len(self.events) + 1, request=request, questions=questions,
                          manifest=manifest()), "operator")

    def next_action(self):
        # A known Git apply error in the disposable checkout can be re-reviewed
        # once. Neither uncertain dispatch nor inference nor grading is retryable.
        if (self.stage == "failed" and self.events[-1].payload ==
                {"action": "apply", "reason": "CalledProcessError"}
                and sum(e.event_type == "failed" for e in self.events) == 1):
            return "apply"
        return ACTIONS.get(self.stage)

    def status(self):
        result = dict(stage=self.stage, head=self.head, next=self.next_action())
        if self.stage in {"clarify", "ready", "reproduced", "proposed", "applied", "tested",
                          "exported", "failed"}:
            result["details"] = self.events[-1].payload
        if self.stage == "failed" and self.next_action():
            result["review_again"] = self._get("proposed")
        return result

    def advance(self, action, head, repo: Path, output=None, *, reject=False, reviewer="operator"):
        if (head != self.head or action not in ACTIONS.values()
                or self.next_action() != action
                or reviewer not in ("operator", "assistant")):
            raise ValueError("stale or unexpected decision")
        decision = dict(action=action, reviewed=head)
        if reject:
            self._record("rejected", decision, reviewer)
            return
        if canonical_json(self._get("ready")["manifest"]) != canonical_json(manifest()):
            raise ValueError("policy drift")
        if action == "export" and (not output or output.exists()):
            raise ValueError("a new output directory is required")
        # Commit before dispatch. A crash leaves a spent approval, never an automatic retry.
        self._record("approved", decision, reviewer)
        try:
            self._run(action, repo, output)
        except Exception as exc:
            self._record("failed", {"action": action, "reason": type(exc).__name__})
            raise

    def _run(self, action, repo, output):
        with checkout(repo) as root:
            source = (root / TARGET).read_bytes()
            if action == "reproduce":
                baseline = run_suite(root, "regression", original=True)
                self._record("reproduced", baseline)
                return
            goal = goal_for(self._get("ready")["request"], source)
            if action == "propose":
                turn = asyncio.run(generate(goal))
                self._record("generated", turn, "hermes")
                candidate, patch = render(source, turn["response"])
                self._record("proposed", dict(patch=patch.decode(), patch_sha256=digest(patch),
                                              candidate_sha256=digest(candidate), metrics=turn["metrics"]))
                return
            turn = self._get("generated")
            candidate, patch = render(source, turn["response"])
            proposed = self._get("proposed")
            if (turn["prompt_sha256"] != digest(goal.encode())
                    or turn["metrics"]["local_inference"]["response_sha256"] != digest(turn["response"].encode())
                    or proposed["patch_sha256"] != digest(patch)
                    or proposed["candidate_sha256"] != digest(candidate)):
                raise ValueError("candidate mismatch")
        with checkout(repo, patch) as clean:
            if (clean / TARGET).read_bytes() != candidate:
                raise ValueError("reapplication mismatch")
            if action == "apply":
                self._record("applied", dict(candidate_sha256=digest(candidate), suites=contract()))
                return
            grades = [run_suite(clean, key) for key in contract()]
            if not all(g["matched"] == g["total"] for g in grades):
                self._record("failed", dict(action=action, grades=grades))
                return
            if action == "test":
                self._record("tested", dict(grades=grades, patch_sha256=digest(patch)))
                return
            export(output, clean, patch, self.events, grades)
            self._record("exported", dict(grades=grades, patch_sha256=digest(patch)))


def export(output, clean, patch, events, grades):
    """Write a new delivery only after all fresh observations match."""
    with tempfile.TemporaryDirectory(dir=output.parent) as folder:
        bundle = Path(folder) / "delivery"
        bundle.mkdir()
        (bundle / "fix.patch").write_bytes(patch)
        (bundle / "LICENSE").write_bytes((clean / "LICENSE").read_bytes())
        report = dict(events=[dict(e.hash_body(), event_hash=e.event_hash) for e in events],
                      clean=grades)
        # Omit source context. Reconstruct it from the pinned parent when checking the ledger.
        proposal = next(e for e in report["events"] if e["event_type"] == "proposed")
        proposal["payload"] = dict(proposal["payload"])
        del proposal["payload"]["patch"]
        (bundle / "report.json").write_text(canonical_json(report) + "\n", encoding="utf8")
        (bundle / "README.md").write_text(f"""# ComfyUI · Local historical replay

Base [{PARENT}](https://github.com/{REPOSITORY}/commit/{PARENT}).
The patch changes two timestamp expressions in `{TARGET}`. Upstream code and
patch context are subject to the included upstream license. No upstream write.

Patch SHA-256 `{digest(patch)}`.

From the AetherOS root, supply your local ComfyUI clone and this directory.

```sh
python -IB scripts/aetheros_history.py verify --repo "$COMFY" --bundle "$BUNDLE"
```

Verification uses the pinned local Docker test image. It does not run a model.
It replays the failing parent, rebuilds the patch from the saved model response,
checks the bytes of fix.patch, applies it to a fresh index and runs both suites.
The module loads with inert Web and configuration imports and controlled clocks.
The check covers file metadata only, not full server behavior.
""", encoding="utf8")
        bundle.rename(output)
