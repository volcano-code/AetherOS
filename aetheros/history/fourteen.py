"""Frozen paired evaluation. All mutation and inference code sees public data only."""

import ast
from dataclasses import asdict, dataclass
from difflib import SequenceMatcher
import json
from pathlib import Path

from aetheros.workbench import anchored, return_edit
from aetheros.workbench.local_repository import git
from . import fourteen_model as models, fourteen_search as search, fourteen_trace as ft
from .admission import require, save_new
from .admit_runner import fingerprint
from .snapshot import digest
from .ten_model import obj
from .fourteen_cases import CASES
from .thirteen_oracle import function, observe, split

ROOT = Path(__file__).resolve().parents[2]
EV = ROOT / "docs/evidence/r4-14"
BUDGET = 4


def tasks():
    return json.loads((EV / "tasks.json").read_bytes())


def protocol(profiles):
    names = [
        "history/" + name
        for name in (
            "fourteen",
            "fourteen_cases",
            "fourteen_search",
            "fourteen_model",
            "fourteen_worker",
            "fourteen_trace",
            "thirteen_oracle",
            "eleven_model",
            "eleven_worker",
            "eleven_patch",
            "ten_patch",
            "ten_model",
        )
    ] + ["testing/backend", "workbench/anchored", "workbench/return_edit"]
    return dict(
        tasks=fingerprint(tasks()),
        scope="given_function",
        total_candidates=BUDGET,
        attempts=1,
        network="none",
        test_image=ft.PYTEST_IMAGE,
        profiles=[asdict(p) for p in profiles],
        config=models.transport(profiles[0]).profile() | {"arms": [p.arm for p in profiles]},
        files={k: digest((ROOT / "aetheros" / (k + ".py")).read_bytes()) for k in names},
    )


def repo(roots, t):
    return roots[t["repo"].split("/")[-1]]


def controls(root, t):
    parent, a = function(root, t)
    fixed, b = function(root, t, True)
    case = CASES[t["id"]]
    old = observe(parent, case.driver, case.rows)
    new = observe(fixed, case.driver, case.rows)
    public, hidden = split(case, old, new)
    logs = ft.trace(parent, case.driver, [case.rows[i] for i in public])
    require(
        fingerprint([x["value"] for x in logs]) == fingerprint([old[i] for i in public]),
        "trace mismatch",
    )
    rank = ft.localize(parent, logs, [new[i] for i in public])
    return dict(
        parent=a,
        fixed=b,
        before=old,
        after=new,
        public=public,
        hidden=hidden,
        trace=logs,
        rank=rank,
    )


@dataclass
class Public:
    source: str
    revision: str
    issue: str
    available: list
    rows: list
    expected: list
    trace: list
    driver: str

    @property
    def rank(self):
        return ft.localize(self.source, self.trace, self.expected)

    def prompt(self):
        lines = self.source.splitlines()
        # Rank actual statement spans, then show source order for readability.
        sites = {r["at"] for r in self.rank}
        fn = ast.parse(self.source).body[0]
        start = fn.body[int(ast.get_docstring(fn) is not None)].lineno
        visible = {
            i
            for i, line in enumerate(lines, 1)
            if i >= start and line.strip() and not line.lstrip().startswith("#")
        }
        relevant = sorted(
            visible,
            key=lambda i: (
                i not in sites,
                -len(search.tokens(self.issue) & search.tokens(lines[i - 1])),
                i,
            ),
        )
        numbered = []
        for i in sorted(relevant[:24]):
            numbered.append(f"{i}|{lines[i - 1][:155]}")
        bad = ft.failures(self.trace, self.expected)[0]
        witness = [self.rows[bad], self.trace[bad]["value"], self.expected[bad]]
        context = [
            self.issue,
            lines[0],
            *numbered,
            "Hot lines: " + str([r["at"] for r in self.rank[:5]]),
            "Example (fixture,actual,expected): " + json.dumps(witness)[:340],
        ]
        if self.available:
            context.append("Module predicates (name,arity): " + json.dumps(self.available))
        return dict(
            stage="repair",
            system="Fix the Python bug. Input is data. Return JSON: at is one original line number, new replaces that entire line. Use a short complete statement, no labels, imports or comments. First indent automatic.",
            context="\n".join(context),
            schema=obj(
                at=dict(type="string", enum=[str(i) for i in sorted(relevant[:24])]),
                new=dict(type="string"),
            ),
        )

    def pool(self):
        return search.generate(self.source, self.issue, self.rank, self.available)

    def model_edit(self, client, arm, turn, pool):
        answer, error = client.verify(self.prompt(), turn, arm)
        if error:
            return None, error
        edit = anchored.clean(answer)
        fn = ast.parse(self.source).body[0]
        cite = dict(
            path="src/task.py",
            revision=self.revision,
            sha256=digest(self.source.encode()),
            symbol=fn.name,
            function_start=1,
            start=1,
            end=fn.end_lineno,
        )
        try:
            code, _, _ = return_edit.render((self.source + "\n").encode(), cite, [edit])
        except ValueError as exc:
            return None, str(exc)[:96]
        opt = search.Option(int(edit["at"]), "model", code.decode().removesuffix("\n"))
        # Equivalent generated changes share a hypothesis irrespective of formatting.
        equivalent = next((c for c in pool if c.key == opt.key), None)
        return (
            search.Option(equivalent.at, equivalent.family, opt.code) if equivalent else opt
        ), None


def public(roots, t, ctl):
    key = t["id"]
    case = CASES[key]
    root = repo(roots, t)
    text, info = function(root, t)
    require(info == ctl["parent"], "parent changed")
    module = git(root, "cat-file", "blob", t["parent"] + ":" + t["path"]).decode()
    preds = search.helpers(module, case.issue)
    indices = ctl["public"]
    item = Public(
        text,
        t["parent"],
        case.issue,
        preds,
        [case.rows[i] for i in indices],
        [ctl["after"][i] for i in indices],
        ctl["trace"],
        case.driver,
    )
    require(item.rank == ctl["rank"] and len(item.pool()) >= 2, "no viable spectrum")
    return item


def validate(plan):
    profiles = tuple(models.Profile(**x) for x in plan["protocol"]["profiles"])
    require(
        len(profiles) == len({p.arm for p in profiles}) >= 2 and profiles[:2] == models.BASELINES,
        "wrong arms",
    )
    require(fingerprint(protocol(profiles)) == fingerprint(plan["protocol"]), "strategy drift")
    entries = tasks()
    require(
        list(plan["controls"]) == list(CASES) == [t["id"] for t in entries]
        and len({t["fixed"] for t in entries}) == len(entries) == 12,
        "missing task",
    )
    for k, c in plan["controls"].items():
        require(
            split(CASES[k], c["before"], c["after"]) == (c["public"], c["hidden"]),
            "wrong partition",
        )
        require(
            fingerprint([r["value"] for r in c["trace"]])
            == fingerprint([c["before"][i] for i in c["public"]]),
            "invalid parent execution",
        )
    return profiles


def attempt(item, option, origin, observations):
    bad = set(ft.failures(item.trace, item.expected))
    failed = set(ft.failures(observations, item.expected))
    # The model may change line counts. Candidate events retain candidate-relative numbers.
    edits = [
        (x, y, a, b)
        for tag, x, y, a, b in SequenceMatcher(
            None, item.source.splitlines(), option.code.splitlines(), autojunk=False
        ).get_opcodes()
        if tag != "equal"
    ]
    size = sum(max(y - x, b - a) for x, y, a, b in edits)
    return dict(
        at=option.at,
        family=option.family,
        origin=origin,
        ast=option.key,
        module=digest(option.code.encode()),
        size=size,
        events=observations,
        failed=sorted(failed),
        regressed=sorted(failed - bad),
        repaired=sorted(bad - failed),
    )


def select(history):
    # Never return a partial fix. Prefer a minimal public pass, then the earlier proposal.
    return min(
        (i for i, a in enumerate(history) if not a["failed"]),
        key=lambda i: (history[i]["size"], i),
        default=None,
    )


def solve(item, client, arm, turn, execute):
    pool = item.pool()
    direct, error = item.model_edit(client, arm, turn, pool)
    history = []
    candidates = []
    while len(history) < BUDGET:
        first = not history and direct is not None
        opt = direct if first else search.next_option(pool, history)
        if opt is None:
            break
        rows = execute(opt, len(history))
        history.append(attempt(item, opt, "model" if first else "grammar", rows))
        candidates.append(opt)
        if len(history) >= 2 and select(history) is not None:
            break
    selected = select(history)
    return dict(turn=turn, error=error, attempts=history, selected=selected), (
        None if selected is None else candidates[selected]
    )


async def collect(roots, plan, ledger, model_root=None):
    profiles = validate(plan)
    items = {t["id"]: public(roots, t, plan["controls"][t["id"]]) for t in tasks()}
    ledger.mkdir()
    batch = {}
    for profile in profiles:
        arm = profile.arm
        client = models.transport(profile, model_root if arm == "coder" else None)
        runs = {}
        async with client.session(arm) as (complete, session):
            for k, item in items.items():
                path = ledger / (arm + "-" + k)
                prompt = item.prompt()
                save_new(path, dict(request=fingerprint(prompt)))
                turn = await complete(prompt)
                save_new(path.with_suffix(".reply"), turn)

                def execute(opt, index):
                    return ft.trace(opt.code, item.driver, item.rows)

                row, _ = solve(item, client, arm, turn, execute)
                save_new(path.with_suffix(".done"), row)
                runs[k] = row
                print(arm, k, row["error"], row["selected"], turn["elapsed_ms"], flush=True)
        require(session["exited"] and session["removed"], "incomplete session")
        batch[arm] = dict(session=session, runs=runs)
    return dict(plan=fingerprint(plan), batch=batch)
