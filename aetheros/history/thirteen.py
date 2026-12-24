"""One stateless Qwen3 session. The editor receives only an issue, parent and public examples."""
from dataclasses import dataclass
import json
from pathlib import Path

from aetheros.workbench import anchored
from . import eleven_model, eleven_patch
from .admission import require, save_new
from .admit_catalog import PYTEST_IMAGE
from .admit_runner import fingerprint
from .snapshot import digest
from .thirteen_cases import CASES
from .thirteen_oracle import control, function, observe, split

ARM = "q8"
ROOT = Path(__file__).resolve().parents[2]
EVIDENCE = ROOT/"docs/evidence/r4-13"


def tasks():
    return json.loads((EVIDENCE/"tasks.json").read_bytes())


def protocol():
    files = ["workbench/anchored", "history/thirteen", "history/thirteen_cases", "history/thirteen_oracle",
             "history/eleven_model", "history/eleven_patch", "history/ten_patch", "history/ten_model",
             "testing/backend"]
    return dict(version=1, tasks=fingerprint(tasks()), scope="given_function", arm=ARM,
                model=eleven_model.profile(), image=PYTEST_IMAGE, attempts=2, stop="first_public_pass",
                score="all_public_then_all_hidden", network="none", fallback=False,
                files={f: digest((ROOT/"aetheros"/(f+".py")).read_bytes()) for f in files})


def repo(roots, task):
    return roots[task["repo"].split("/")[-1]]


def plan(roots):
    return dict(protocol=protocol(), controls={t["id"]: control(repo(roots, t), t) for t in tasks()})


def validate(data):
    items = tasks()
    require(fingerprint(data["protocol"]) == fingerprint(protocol()), "protocol drift")
    require(len(items) == len({t["fixed"] for t in items}) == len(CASES) == 20
            and len({t["repo"] for t in items}) >= 3
            and [t["id"] for t in items] == list(CASES) and data["controls"].keys() == CASES.keys(),
            "task set changed")
    for key, entry in data["controls"].items():
        pub, hidden = split(CASES[key], entry["before"], entry["after"])
        require(entry["public"] == pub and entry["hidden"] == hidden, "wrong split")


@dataclass
class Problem:
    issue: str
    source: bytes
    cite: dict
    examples: list
    driver: str

    def prompt(self, feedback):
        return anchored.request(self.issue, self.source, self.cite, feedback, self.examples)

    def run(self, text):
        return observe(text, self.driver, [x[0] for x in self.examples])


def problem(roots, task, entry):
    case = CASES[task["id"]]
    text, signature = function(repo(roots, task), task)
    require(signature == entry["parent"], "parent mismatch")
    cite = dict(path="target.py", revision=task["parent"], sha256=signature["source"],
                symbol=task["symbol"], function_start=1, start=1, end=len(text.splitlines()))
    examples = [[case.rows[i], entry["after"][i], entry["before"][i]] for i in entry["public"]]
    return Problem(case.issue, (text+"\n").encode(), cite, examples, case.driver)


def candidate(item, prompt, receipt, seen):
    edits, error = anchored.response(prompt, receipt, ARM)
    attempt = dict(turn=receipt, edits=edits, error=error)
    if error:
        return attempt, None
    try:
        code, _, _ = eleven_patch.render(item.source, dict(item.cite, path="src/target.py"), edits)
    except ValueError as exc:
        attempt.update(error=str(exc)[:80])
        return attempt, None
    sha = digest(code)
    if sha in seen:
        attempt.update(error="duplicate")
        return attempt, None
    seen.add(sha)
    attempt.update(module=sha)
    return attempt, code.decode()


def compare(item, attempt, observations):
    failures = []
    for n, ((x, expected, old), got) in enumerate(zip(item.examples, observations, strict=True)):
        if fingerprint(expected) != fingerprint(got):
            failures.append(dict(index=n, actual=got, regression=fingerprint(old) == fingerprint(expected)))
    attempt.update(public=observations, failures=failures, error="wrong_result" if failures else None)


def feedback(attempt):
    if not attempt["error"]:
        return None
    return dict(error=attempt["error"], previous=json.dumps(attempt["edits"])[:440],
                failed_checks=json.dumps(attempt.get("failures", []))[:480])


async def solve(item, complete, path):
    history, seen, prior = [], set(), None
    for index in range(2):
        prompt = item.prompt(prior)
        mark = path/str(index)
        save_new(mark, dict(prompt=fingerprint(prompt)))
        turn = await complete(prompt)
        save_new(mark.with_suffix(".reply"), turn)
        result, text = candidate(item, prompt, turn, seen)
        if text is not None:
            compare(item, result, item.run(text))
        save_new(mark.with_suffix(".done"), result)
        history.append(result)
        prior = feedback(result)
        if prior is None:
            break
    return history


async def batch(roots, data, ledger):
    validate(data)
    items = [(t["id"], problem(roots, t, data["controls"][t["id"]])) for t in tasks()]
    for _, item in items:
        eleven_model.payload(item.prompt(None), ARM)
    ledger.mkdir()
    results = {}
    async with eleven_model.session(ARM) as (complete, session):
        for key, item in items:
            directory = ledger/key
            directory.mkdir()
            results[key] = await solve(item, complete, directory)
            print(key, [a["error"] for a in results[key]], flush=True)
    require(session["removed"] and session["exited"], "incomplete session")
    return dict(plan=fingerprint(data), session=session, results=results)
