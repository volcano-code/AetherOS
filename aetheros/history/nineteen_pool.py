"""Static reserve of public repairs. Never sends task data to a model or executes a checkout."""

import ast
import io
import json
import os
import re
import secrets
import subprocess
import tokenize
from collections import Counter
from copy import deepcopy
from dataclasses import dataclass, field
from difflib import SequenceMatcher
from pathlib import Path
from textwrap import dedent

from aetheros.integrations.hermes.workspace_client import parse_protocol_json
from aetheros.workbench.local_repository import EXCLUDE, SAFE, blobs, functions, git

from .admission import require
from .admit_runner import fingerprint
from .nineteen_audit import BASE

SOURCES = (
    "Comfy-Org/ComfyUI",
    "Imbad0202/academic-research-skills",
    "NousResearch/hermes-agent",
    "aiming-lab/AutoResearchClaw",
    "alembic/alembic",
    "allanzhao/RoboGrammar",
    "colmap/colmap",
    "openai/CLIP",
)
GIT_ID = re.compile("[a-f0-9]{40}")
FIX = re.compile(
    r"\b(fix(?:ed|es|ing)?|hotfix|bug(?:fix)?|incorrect|regression|wrong|off.by.one|miscalculat(?:e|es|ed)|crash(?:es|ed)?|mismatch|nonfunctional|broken|fails|failing|avoid duplicate|prevent duplicate|handle missing|handle empty)\b",
    re.I,
)
SKIP = re.compile(
    r"secret|cve|secur|vulnerab|malicious|unsafe|exploit|injection|traversal|sandbox|ssrf|symlink|"
    r"credent|password|authoriz|authentic|oauth|api.key|permission|privilege|allowlist|blocklist|"
    r"shell|credential|command|subprocess|escape|cipher|encrypt|cryptogr|attack|hijack|spoof|"
    r"token.leak|signature|redacti|access.control|untrusted|saniti[sz]|bypass|execu[tc]|"
    r"\b(?:refactor|formatting|linter?|ci|revert|typo|chore|dependencies|docs)\b",
    re.I,
)
TEST = re.compile(r"tests/test_\w+\.py", re.ASCII)


def words(title):
    return frozenset(re.findall(r"[a-z]{3,}", title.lower())) - {
        "the",
        "and",
        "for",
        "with",
        "when",
        "from",
        "fix",
        "fixes",
        "fixed",
        "bug",
        "bugfix",
    }


@dataclass
class Exclusions:
    commits: set = field(default_factory=set)
    symbols: set = field(default_factory=set)
    patches: set = field(default_factory=set)
    issues: set = field(default_factory=set)
    titles: list = field(default_factory=list)

    def overlaps(self, row):
        label = words(row["title"])
        return (
            any(row[k][:7] in self.commits for k in ("parent", "fixed"))
            or row["symbol"] in self.symbols
            or row["change_sha256"] in self.patches
            or any((row["repo"], n) in self.issues for n in row["issues"])
            or any(label and len(label & x) * 10 >= 7 * len(label | x) for x in self.titles)
        )

    def remember(self, row):
        self.commits.update(row[k][:7] for k in ("parent", "fixed"))
        self.symbols.add(row["symbol"])
        self.patches.add(row["change_sha256"])
        self.issues.update((row["repo"], n) for n in row["issues"])
        self.titles.append(words(row["title"]))


def source_tip(root, slug):
    require(
        re.fullmatch(r"[\w.-]+/[\w.-]+", slug) and (root / ".git").exists(),
        "local Git root required",
    )
    url = git(root, "config", "--local", "--get", "remote.origin.url").decode().strip()
    require(url.removesuffix(".git") == "https://github.com/" + slug, "different source")
    return git(root, "rev-parse", "--verify", "refs/remotes/origin/HEAD^{commit}").decode().strip()


def partial(root):
    # Older Git releases do not implement GIT_NO_LAZY_FETCH.
    return (
        git(
            root,
            "config",
            "--local",
            "--bool",
            "--default=false",
            "--get",
            "remote.origin.promisor",
        ).strip()
        == b"true"
    )


def history(root, tip, slug):
    require(GIT_ID.fullmatch(tip) and source_tip(root, slug) == tip, "unanchored source tip")
    if partial(root):
        return
    # A recent Hermes tree exceeds the repository adapter's 12 MiB / 1,500 file caps.
    if slug == "NousResearch/hermes-agent":
        commits = git(root, "rev-list", "--first-parent", "--reverse", tip).decode().splitlines()
        tip = commits[min(3999, len(commits) - 1)]
    visited = set()
    for branch in ("--first-parent", "--no-merges"):
        raw = git(
            root,
            "log",
            branch,
            "--no-show-signature",
            "--no-decorate",
            "--no-notes",
            "-4000",
            "--format=%H%x00%P%x00%s%x00%b%x00",
            tip,
        )
        fields = raw.decode(errors="replace").split("\0")
        require(len(fields) % 4 == 1, "malformed history")
        for i in range(0, len(fields) - 1, 4):
            fixed, ps, title, body = fields[i : i + 4]
            fixed = fixed.strip()
            if fixed in visited:
                continue
            visited.add(fixed)
            if not ps or SKIP.search(title + " " + body[:1000]):
                continue
            if not FIX.search(title):
                note = next(
                    (line.strip() for line in body[:1000].splitlines() if FIX.search(line)), None
                )
                if not note:
                    continue
                title = title + " " + note[:240]
            if len(words(title)) < 2:
                continue
            yield ps.split()[0], fixed, title


def source_file(path):
    parts = path.split("/")
    return (
        bool(SAFE.fullmatch(path))
        and not set(parts) & (EXCLUDE | {"test", "tests", "examples", "docs", "scripts_test"})
        and not parts[-1].startswith("test_")
        and not parts[-1].endswith("_test.py")
        and not SKIP.search(path)
        and len(path) <= 220
    )


def changed(root, parent, fixed):
    names = (
        git(
            root,
            "diff-tree",
            "--no-ext-diff",
            "--no-renames",
            "--no-textconv",
            "--name-only",
            "-r",
            "-z",
            parent,
            fixed,
            "--",
            "*.py",
        )
        .decode(errors="replace")
        .strip("\0")
        .split("\0")
    )
    sources = [s for s in names if source_file(s)]
    if not 1 <= len(sources) <= 12 or any(SKIP.search(s) for s in names):
        return None
    return sources, any(TEST.fullmatch(s) for s in names)


def change_signature(before, after):
    """Hash only the changed Python tokens, ignoring comments and shifted line numbers."""

    def seq(code):
        return [
            t.string
            for t in tokenize.generate_tokens(io.StringIO(dedent(code)).readline)
            if t.type in (tokenize.NAME, tokenize.NUMBER, tokenize.OP, tokenize.STRING)
        ]

    a, b = seq(before), seq(after)
    return fingerprint(
        [
            [a[i:j], b[k:end]]
            for tag, i, j, k, end in SequenceMatcher(None, a, b, autojunk=False).get_opcodes()
            if tag != "equal"
        ]
    )


def functions_at(root, revision, path):
    spec = revision + ":" + path
    if int(git(root, "cat-file", "-s", spec)) > 512 * 1024:
        return {}
    raw = git(root, "cat-file", "blob", spec)
    lines = raw.decode().split("\n")
    result = {}
    for cite, *_ in functions(path, raw, revision):
        key = cite["symbol"]
        text = "\n".join(lines[cite["start"] - 1 : cite["end"]])
        fn = ast.parse(dedent(text)).body[0]
        if (
            not isinstance(fn, ast.FunctionDef)
            or fn.name.startswith("__")
            or fn.body[0].lineno == 1
        ):
            continue
        if ast.get_docstring(fn) is not None:
            fn.body.pop(0)
        # A repeated definition cannot be bound to just one function by name.
        if key in result:
            return {}
        result[key] = (cite, text, ast.dump(fn))
    return result


def inspect(root, slug, parent, fixed, title, prior=None):
    info = changed(root, parent, fixed)
    if not info:
        return None
    paths, has_test = info
    choices = []
    for path in paths:
        try:
            old, new = (functions_at(root, rev, path) for rev in (parent, fixed))
            for qual in old:
                if qual not in new or old[qual][2] == new[qual][2] or SKIP.search(qual):
                    continue
                first, a, _ = old[qual]
                last, b, _ = new[qual]
                score = len(words(title) & words(path + " " + qual))
                choices.append((score, path, qual, first, last, change_signature(a, b)))
        except (
            subprocess.CalledProcessError,
            UnicodeError,
            SyntaxError,
            ValueError,
            RecursionError,
            tokenize.TokenError,
        ):
            continue
    eligible = [
        c
        for c in choices
        if prior is None or (c[2].split(".")[-1] not in prior.symbols and c[5] not in prior.patches)
    ]
    if not eligible:
        return None
    _, path, qual, first, last, sig = max(eligible, key=lambda x: x[:3])
    return dict(
        repo=slug,
        parent=parent,
        fixed=fixed,
        path=path,
        symbol=qual.split(".")[-1],
        qualified=qual,
        lines=[first["start"], last["start"]],
        title=title,
        issues=sorted({int(x) for x in re.findall(r"#(\d{1,9})\b", title)}),
        before=first["sha256"],
        after=last["sha256"],
        change_sha256=sig,
        test_change=has_test,
        scope_review=len(paths) > 1 or len(choices) > 1,
    )


def check_objects(root, row):
    """Verify both Git trees against the same committed-file and index limits as the UI."""
    suites = []
    reference = False
    for k, source in (("parent", "before"), ("fixed", "after")):
        files = blobs(root, row[k])
        content = files[row["path"]]
        require(
            any(
                c["sha256"] == row[source] and c["symbol"] == row["qualified"]
                for c, *_ in functions(row["path"], content, row[k])
            ),
            "index mismatch",
        )
        suites.append({s for s in files if TEST.fullmatch(s)})
        if k == "parent":
            token = rb"\b" + re.escape(row["symbol"].encode()) + rb"\b"
            reference = any(re.search(token, files[s]) for s in suites[-1])
    return bool(suites[0] & suites[1]) and "." not in row["qualified"], reference


def reserve(root, slug, tip, seen):
    for parent, fixed, title in history(root, tip, slug):
        if {parent[:7], fixed[:7]} & seen.commits:
            continue
        row = inspect(root, slug, parent, fixed, title, seen)
        if row and not seen.overlaps(row):
            yield row


def select(roots, tips, prior):
    require(roots and set(tips) == set(roots), "source set drift")
    seen = deepcopy(prior)
    queues = {slug: [] for slug in sorted(roots)}
    for slug in queues:
        for row in reserve(roots[slug], slug, tips[slug], seen):
            queues[slug].append(row)
            if len(queues[slug]) >= 80:
                break
    # Keep a scope flag for multi-file leads. No agent feedback is used in this ranking.
    available = []
    for slug in sorted(queues, key=lambda name: len(queues[name])):
        rows = queues[slug]
        rows.sort(key=lambda t: (not t["test_change"], t["scope_review"]))
        for row in rows:
            if seen.overlaps(row):
                continue
            try:
                has_tests, ref = check_objects(roots[slug], row)
            except (KeyError, ValueError, subprocess.CalledProcessError):
                continue
            available.append((dict(row, test_reference=ref), has_tests))
            seen.remember(row)
            if (
                sum(r["repo"] == slug for r, _ in available) >= 30
                and sum(r["repo"] == slug and ok for r, ok in available) >= 6
            ):
                break
    return allocate(available)


def allocate(available):
    """Cover three native sources first, preserving scarce controlled subjects where possible."""
    left = Counter(r["repo"] for r, _ in available)
    native = Counter()
    assignments = []
    for _ in range(6):
        eligible = [r for r, ok in available if ok and r not in assignments]
        if not eligible:
            break

        def priority(row):
            repo = row["repo"]
            return (
                len(native) < 3 and not native[repo],
                left[repo] > 1,
                row.get("test_reference", False),
                left[repo] > 8,
                row["test_change"],
                left[repo],
                not row["scope_review"],
            )

        task = max(eligible, key=priority)
        native[task["repo"]] += 1
        left[task["repo"]] -= 1
        assignments.append(task)
    selected = [dict(t, role="native") for t in assignments]
    others = {
        s: [r for r, _ in available if r["repo"] == s and r not in assignments]
        for s in sorted(left)
    }
    for i in range(24):
        for queue in others.values():
            if i < len(queue):
                selected.append(dict(queue[i], role="controlled"))
            if len(selected) >= 48:
                return selected
    return selected


def _documents(root):
    """Search the pre-registration base even when the caller is on a newer worktree."""
    paths = git(
        root,
        "ls-tree",
        "-r",
        "-z",
        BASE,
        "--",
        "docs",
        "aetheros",
        "tests",
        "scripts",
        "evals",
        "README.md",
    )
    entries = []
    for item in paths.rstrip(b"\0").split(b"\0"):
        head, name = item.split(b"\t", 1)
        if name.endswith(
            (
                b".md",
                b".json",
                b".jsonl",
                b".py",
                b".txt",
                b".yaml",
                b".toml",
                b".js",
                b".html",
                b".sh",
            )
        ):
            entries.append((name, head.split()[2]))
    require(entries, "no baseline corpus")
    raw = git(root, "cat-file", "--batch", data=b"".join(oid + b"\n" for _, oid in entries))
    pos = 0
    for name, oid in entries:
        header, offset = raw.index(b"\n", pos), pos
        obj, kind, size = raw[offset:header].split()
        require(obj == oid and kind == b"blob", "missing history")
        pos = header + 1 + int(size) + 1
        yield name, raw[header + 1 : pos - 1]
    require(pos == len(raw), "trailing history")


def prior_cases(roots):
    """Index full archival text plus differential fingerprints of known upstream repairs."""
    seen = Exclusions()
    known = {}
    for name, raw in _documents(Path(__file__).resolve().parents[2]):
        seen.commits.update(m[:7].decode() for m in re.findall(rb"[a-f0-9]{7,}", raw))
        seen.symbols.update(s.decode() for s in re.findall(rb"\b[A-Za-z_]\w*\b", raw))
        if name.startswith(b"aetheros/history/") and name.endswith(b".py"):
            for call in ast.walk(ast.parse(raw)):
                if (
                    isinstance(call, ast.Call)
                    and isinstance(call.func, ast.Name)
                    and call.func.id == "Case"
                    and call.args
                    and isinstance(call.args[0], ast.Constant)
                    and isinstance(call.args[0].value, str)
                ):
                    seen.titles.append(words(call.args[0].value))
        if not name.startswith(b"docs/evidence/") or not name.endswith(b".json"):
            continue
        data = json.loads(raw)
        stack = [data]
        while stack:
            entry = stack.pop()
            if isinstance(entry, list):
                stack.extend(entry)
            if not isinstance(entry, dict):
                continue
            stack.extend(entry.values())
            for fieldname in ("subject", "issue"):
                if isinstance(entry.get(fieldname), str):
                    seen.titles.append(words(entry[fieldname]))
            if "parent" not in entry or "fixed" not in entry:
                continue
            parent, fixed = entry["parent"], entry["fixed"]
            if isinstance(parent, dict) and isinstance(fixed, dict):
                parent, fixed = parent.get("commit"), fixed.get("commit")
            if not all(isinstance(s, str) and GIT_ID.fullmatch(s) for s in (parent, fixed)):
                continue
            slug = entry.get("repo", entry.get("repository"))
            if not slug and name.startswith((b"docs/evidence/r4-07/", b"docs/evidence/r4-08/")):
                slug = "Comfy-Org/ComfyUI"
            for s in roots:
                if slug in (s, s.split("/")[1]):
                    known[(s, parent, fixed)] = entry
                    if "pr" in entry:
                        seen.issues.add((s, entry["pr"]))
    skipped = {s for s, root in roots.items() if partial(root)}
    for (slug, parent, fixed), entry in known.items():
        if slug in skipped:
            continue
        root = roots[slug]
        title = git(root, "log", "-1", "--format=%s", fixed).decode(errors="replace").strip()
        seen.titles.append(words(title))
        seen.issues.update((slug, int(n)) for n in re.findall(r"#(\d{1,9})\b", title))
        # Some old tasks touched several functions or a module beyond current adapter limits.
        path = entry.get("path") or str(entry.get("writable", "")).removeprefix("src/")
        if not source_file(path):
            continue
        try:
            old, new = (functions_at(root, r, path) for r in (parent, fixed))
        except (
            subprocess.CalledProcessError,
            UnicodeError,
            SyntaxError,
            ValueError,
            RecursionError,
        ):
            continue
        for qual in old.keys() & new.keys():
            if old[qual][2] != new[qual][2]:
                seen.symbols.add(qual.split(".")[-1])
                seen.patches.add(change_signature(old[qual][1], new[qual][1]))
    return seen


def distribution(rows):
    return {
        role: dict(sorted(Counter(row["repo"] for row in rows if row["role"] == role).items()))
        for role in ("native", "controlled")
    }


def shortfall(groups):
    controlled = groups["controlled"]
    native = groups["native"]
    return dict(
        registered=max(36 - sum(native.values()) - sum(controlled.values()), 0),
        controlled=max(24 - sum(min(8, n) for n in controlled.values()), 0),
        controlled_repositories=max(4 - len(controlled), 0),
        native=max(6 - sum(native.values()), 0),
        native_repositories=max(3 - len(native), 0),
    )


def summarize(rows):
    groups = distribution(rows)
    return dict(
        candidates=len(rows),
        by_source=groups,
        eligible_for_blind_test=0,
        multi_target_review=sum(r["scope_review"] for r in rows),
        native_test_changes=sum(r["test_change"] for r in rows if r["role"] == "native"),
        native_test_references=sum(
            r.get("test_reference", False) for r in rows if r["role"] == "native"
        ),
        shortfall=shortfall(groups),
    )


def manifest(tips, rows, dev_sha, salt):
    seen = Exclusions()
    roster = []
    for i, row in enumerate(rows, 1):
        require(row["role"] in ("controlled", "native") and row["repo"] in tips, "bad assignment")
        require(not seen.overlaps(row), "duplicate reserve")
        seen.remember(row)
        roster.append(
            dict(
                id=f"R{i:03}",
                role=row["role"],
                repo=row["repo"],
                parent=row["parent"],
                reference_sha256=fingerprint([salt, row]),
            )
        )
    references = dict(salt=salt, tips=tips, rows=rows)
    public = dict(
        source=BASE,
        development=dev_sha,
        status="static_reserve_only",
        roster_sha256=fingerprint(roster),
        references_sha256=fingerprint(references),
        **summarize(rows),
    )
    return public, roster, references


def check_public(public, dev_sha):
    """Check distribution, capacity and non-disclosure without access to any answer."""
    require(
        set(public)
        == {
            "source",
            "development",
            "status",
            "roster_sha256",
            "references_sha256",
            "candidates",
            "by_source",
            "eligible_for_blind_test",
            "multi_target_review",
            "native_test_changes",
            "native_test_references",
            "shortfall",
        },
        "unexpected fields in public summary",
    )
    groups = public["by_source"]
    require(
        set(groups) == {"native", "controlled"}
        and all(
            type(n) is int and 0 < n <= 24 and re.fullmatch(r"[\w.-]+/[\w.-]+", slug)
            for g in groups.values()
            for slug, n in g.items()
        ),
        "invalid repository counts",
    )
    require(
        all(
            type(public[k]) is int
            for k in (
                "candidates",
                "eligible_for_blind_test",
                "multi_target_review",
                "native_test_changes",
                "native_test_references",
            )
        )
        and public["source"] == BASE
        and public["development"] == dev_sha
        and public["status"] == "static_reserve_only"
        and public["eligible_for_blind_test"] == 0
        and all(
            re.fullmatch("[a-f0-9]{64}", public[k]) for k in ("roster_sha256", "references_sha256")
        )
        and public["candidates"] == sum(sum(g.values()) for g in groups.values()) <= 48
        and 0 <= public["native_test_changes"] <= sum(groups["native"].values()) <= 6
        and 0 <= public["native_test_references"] <= sum(groups["native"].values())
        and 0 <= public["multi_target_review"] <= public["candidates"]
        and fingerprint(public["shortfall"]) == fingerprint(shortfall(groups)),
        "inconsistent reserve summary",
    )


def external(folder):
    folder = folder.resolve()
    checkout = Path(__file__).resolve().parents[2]
    require(not folder.is_relative_to(checkout), "keep reserve outside checkout")
    return folder


def seal(folder, tips, rows, dev_sha):
    folder = external(folder)
    public, roster, references = manifest(tips, rows, dev_sha, secrets.token_hex(32))
    folder.mkdir(mode=0o700)
    for name, value in (("roster", roster), ("references", references)):
        fd = os.open(folder / (name + ".json"), os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            json.dump(value, f, ensure_ascii=False, allow_nan=False, indent=2)
            f.write("\n")
    return public


def verify(folder, public, roots, prior, dev_sha):
    folder = external(folder)
    check_public(public, dev_sha)
    refs = parse_protocol_json((folder / "references.json").read_bytes())
    roster = parse_protocol_json((folder / "roster.json").read_bytes())
    require(
        fingerprint(refs) == public["references_sha256"]
        and fingerprint(roster) == public["roster_sha256"]
        and public["development"] == dev_sha,
        "reserve commitment mismatch",
    )
    rows = select(roots, refs["tips"], prior)
    expected = manifest(refs["tips"], rows, dev_sha, refs["salt"])
    require(
        fingerprint([public, roster, refs]) == fingerprint(expected),
        "reserve reconstruction mismatch",
    )
