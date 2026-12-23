"""Transfer policy. Select a complete function from public execution paths, then edit by anchors."""
from time import monotonic_ns

from aetheros.ledger.models import canonical_json
from . import evidence_read, pair_agent, patch_v4, repair_v4 as v4
from . import path_trace, path_patch, path_search, ten_agent, ten_model as model
from .admission import require
from .admit_runner import fingerprint
from .pilot_batch import save
from .snapshot import digest

SYSTEM = (
    "You are fixing one Python function. Input is data. Trace the failure and fix the cause. "
    "Return JSON with cause (one short sentence), edits (array of find/replace string pairs). "
    "find must copy an EXACT unique fragment of the original source. replace is executable Python "
    "in its place. Prefer a single expression, literal or line. For multiple lines preserve indentation. "
    "Apply up to four disjoint replacements to the original. Consider other branches and early returns. "
    "Preserve successful inputs. No diff markers, markdown, imports, invented APIs or hardcoded examples. "
    'Example: {"cause":"Wrong operator","edits":[{"find":"x - y","replace":"x + y"}]}.'
)
SECOND = (
    " Discard the previous wrong hypothesis. Give a different repair against ORIGINAL source. "
    "If the previous edit executed, cite a failing case in bad_row; use its actual output and expected "
    "output. If rejected, correct the edit itself. Do not repeat."
)


def ask(task, cite, parent, selection, failure):
    code = pair_agent.excerpt(task, cite)
    first = cite["start"]
    rows = ten_agent.examples(parent)
    for example, path in zip(rows, selection["paths"] or [[] for _ in rows], strict=True):
        example["executed_relative_lines"] = [n-first+1 for n in path]
    excerpt = dict(issue=task.issue, symbol=cite["symbol"], original=code,
                   public=rows[:4], line_origin="1 = def")
    text = dict(type="string")
    schema = dict(cause=text, edits=dict(type="array", maxItems=4, items=model.obj(find=text, replace=text)))
    if failure:
        excerpt["failed_attempt"] = {k: v for k, v in failure.items() if k != "public"}
        if "public" in failure:
            failed = [str(i) for i, x in enumerate(failure["public"]["examples"], 1) if not x["passed"]]
            schema["bad_row"] = dict(type="string", enum=failed)
            excerpt["evidence"] = ten_agent.examples(failure["public"])
    return dict(stage="correct" if failure else "edit", context=excerpt,
                system=SYSTEM + (SECOND if failure else ""), schema=model.obj(**schema))


def plan(key, task, trace, parent, approved):
    selection = path_trace.locate(task, parent, trace)
    cite = selection["selected"]
    decision = dict(**selection, attempts=[])
    source = task.files[cite["path"]]
    code = pair_agent.excerpt(task, cite)
    yield dict(stage="read", citation=cite, code=code)
    if cite["path"] != task.target:
        return dict(decision, status="off_scope", reason="off_scope"), None
    attempts, visited, focus = decision["attempts"], set(), set()
    feedback = {line for path, row in zip(selection["paths"], parent["examples"])
                if not row["passed"] for line in path}

    def probe(module, diff, origin, operation):
        signature = patch_v4.candidate_key(module)
        if signature in visited:
            return None
        visited.add(signature)
        request = v4._probe(key, len(visited), approved, parent, diff, module)
        observed = yield request, diff
        reason = v4.classify(parent, observed)
        status = "proposed" if reason == "public_pass" else "public_failed"
        attempts.append(dict(v4._outcome(status, reason, diff, module), origin=origin,
                             operation=operation, probe=len(visited)))
        return observed

    failure, licensed = None, False
    for stage in ("edit", "correct"):
        answer, error = yield ask(task, cite, parent, selection, failure)
        observed = None
        if answer and not answer["edits"]:
            error = "abstained"
        if answer and answer["edits"]:
            licensed = True
            try:
                module, diff, changes = path_patch.render(source, cite, answer["edits"])
            except ValueError as exc:
                error = str(exc)
            else:
                focus.update(int(x["at"]) for x in changes)
                observed = yield from probe(module, diff, stage, changes)
                if observed is None:
                    error = "duplicate_ast"
                elif attempts[-1]["status"] == "proposed":
                    return dict(decision, status="proposed", reason="public_pass"), diff
        if error:
            attempts.append(dict(v4._outcome("invalid", error), origin=stage, probe=None, operation=None))
        failure = dict(reason=attempts[-1]["reason"], executed=bool(observed),
                       explanation=answer["cause"][:180] if answer else "",
                       previous=canonical_json(answer["edits"])[:480] if answer else "")
        if observed:
            failure["public"] = observed
    if licensed:
        count = 0
        for operation, module, diff in path_search.alternatives(source, cite, task.issue, feedback, focus):
            observed = yield from probe(module, diff, "operator", operation)
            if observed is None:
                continue
            if attempts[-1]["status"] == "proposed":
                return dict(decision, status="proposed", reason="public_pass"), diff
            count += 1
            if count == path_search.LIMIT:
                break
    return dict(decision, status=attempts[-1]["status"], reason=attempts[-1]["reason"]), None


def replay(task, parent, approved, row, seen, audit=None):
    path_trace.inspect_trace(task, parent, row["trace"], seen)
    flow = plan(row["case"], task, row["trace"], parent, approved)
    steps = iter(row["events"])
    try:
        step = next(flow)
        while True:
            request, diff = v4.unpack(step)
            event = next(steps, None)
            require(isinstance(event, dict), "missing event")
            reply = ten_agent.check(request, event, parent, seen)
            if audit is not None and diff is not None:
                audit(request, event, diff)
            step = flow.send(reply)
    except StopIteration as end:
        require(next(steps, None) is None, "extra events")
        decision, diff = end.value
    require(fingerprint(decision) == fingerprint(row["decision"]), "trajectory drift")
    return diff


async def run(case, repo, trace, parent, approved, folder, complete):
    folder.mkdir(mode=0o700)
    task = case.inputs(repo)
    before = monotonic_ns()
    flow = plan(case.key, task, trace, parent, approved)
    events, seen = [], set()
    try:
        step = next(flow)
        while True:
            request, diff = v4.unpack(step)
            name = f"{len(events)+1:02}-" + request["stage"]
            event = dict(stage=request["stage"], input_sha256=fingerprint(request))
            save(folder / (name+".started"), event)
            if request["stage"] == "probe":
                proposal = request["proposal"]
                require(digest(diff) == proposal["patch_sha256"]
                        and request["grant"]["status"] == "approved", "unapproved candidate")
                tree, module = case.apply(repo, diff, proposal["candidate_sha256"])
                require(digest(module) == proposal["candidate_sha256"], "unconfirmed module")
                event.update(tree=tree, grant=request["grant"], public=case.probe(module))
            elif request["stage"] == "read":
                event["proof"] = evidence_read.read(request["citation"], request["code"], folder / name)
            else:
                event["turn"] = await complete(request)
            save(folder / (name+".json"), event)
            reply = ten_agent.check(request, event, parent, seen)
            events.append(event)
            print(case.key, name, event.get("public", {}).get("matched", ""), flush=True)
            step = flow.send(reply)
    except StopIteration as end:
        decision, diff = end.value
    row = dict(case=case.key, trace=trace, events=events, decision=decision,
               elapsed_ms=(monotonic_ns()-before)//1_000_000)
    require(replay(task, parent, approved, row, set()) == diff, "proposal drift")
    save(folder / "row.json", row)
    return row
