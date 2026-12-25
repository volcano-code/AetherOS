"""Additional tasks after a wider historical deduplication, using the frozen R4-17 pair."""

import json
from pathlib import Path

from . import seventeen as base
from .admission import require, save_new
from .admit_runner import fingerprint
from .snapshot import digest
from .thirteen_cases import Case

EXCLUDE = ("D03", "D06", "D09")
CASES = {
    "D11": Case(
        "Cross attention conditioning concatenation accepts items on incompatible devices and later crashes. Reject mixed devices even if shapes match. Keep batch and embedding checks and the existing length padding limit.",
        [
            [a, b, c, d]
            for a, b, c, d in [
                ("cpu", "cuda", 3, 3),
                ("cuda", "cpu", 2, 4),
                ("cpu", "cpu", 2, 4),
                ("cuda:0", "cuda:1", 3, 6),
                ("cpu", "cpu", 1, 6),
                ("cuda", "cuda", 2, 8),
                ("cuda:0", "cuda:0", 4, 4),
                ("cpu", "cuda", 4, 8),
                ("cuda", "cuda", 5, 6),
                ("cpu", "cpu", 7, 7),
                ("cuda:1", "cpu", 2, 2),
                ("cpu", "cpu", 3, 4),
            ]
        ],
        """
global logging,math
import math
logging=N(warning=lambda *_:None)
def obj(device,size):return N(cond=N(shape=(1,size,64),device=device))
return ENTRY(obj(x[0],x[2]),obj(x[1],x[3]))
""",
    ),
    "D12": Case(
        "Cosmos prediction fails processing timestep with an image denoise mask. Skip video reduction on masks of four dimensions or fewer, just as for a missing mask. Preserve temporal reduction for five dimensions.",
        [[n, k] for n in (4, 3, None, 5, 2, 1) for k in (0.3, 0.7)],
        """
class Time(float):
    shape=(1,)
    def reshape(self,*dims):return float(self)
class Scaled(float):
    def __radd__(self,v):return Scaled(v+float(self))
    def squeeze(self,dim):return float(self)
class Weight(float):
    def __rmul__(self,v):return Scaled(float(v)*float(self))
class Mask:
    ndim=x[0]
    def mean(self,dim,keepdim):
        if max(dim)>=self.ndim:raise IndexError()
        return Weight(0.5)
return ENTRY(None,Time(x[1]),None,None if x[0] is None else Mask())
""",
    ),
    "D13": Case(
        "Empty noise generation fails on nested latent samples of varying sizes. Keep the nested layout and return zeros on CPU matching each component's shape and dtype. Preserve regular dense behavior.",
        [
            [dims, kind]
            for dims in ([2, 4], [1, 3, 2], [5], [2, 2], [7, 1], [4])
            for kind in ("half", "float")
        ],
        """
global torch,comfy
torch=N(zeros=lambda shape,dtype,layout,device:[shape,dtype,layout,device])
comfy=N(nested_tensor=N(NestedTensor=lambda parts:dict(parts=parts)))
def tensor(n):return N(shape=(1,n),dtype=x[1],layout='dense',is_nested=False)
parts=[tensor(n) for n in x[0]]
v=parts[0] if len(parts)==1 else N(is_nested=True,unbind=lambda:parts)
return ENTRY(None,dict(samples=v))
""",
    ),
}


def tasks():
    return json.loads((base.EV / "additional.json").read_bytes())


def strategy():
    return dict(
        base=base.strategy(),
        driver=digest(Path(__file__).read_bytes()),
        extra=fingerprint(tasks()),
        excluded=list(EXCLUDE),
    )


def admit(roots):
    controls = {}
    for t in tasks():
        case = CASES[t["id"]]
        driver = case.driver.replace("ENTRY", t["symbol"])
        root = roots[t["repo"]]
        a, old = base.function(root, t)
        b, new = base.function(root, t, True)
        before = base.observe(a, driver, case.rows)
        after = base.observe(b, driver, case.rows)
        public, hidden = base.split(case, before, after)
        require(all(v[0] == "value" for v in after), "reference error")
        controls[t["id"]] = dict(
            before=before, after=after, parent=old, fixed=new, public=public, hidden=hidden
        )
    return dict(strategy=strategy(), controls=controls)


def validate(plan):
    entries = base.tasks() + tasks()
    require(
        plan["strategy"] == strategy()
        and list(plan["controls"]) == list(CASES) == [t["id"] for t in tasks()],
        "extra strategy drift",
    )
    require(
        len({t["fixed"] for t in entries})
        == len({t["symbol"] for t in entries})
        == len(entries)
        == 13,
        "duplicate",
    )
    for t in tasks():
        k = t["id"]
        case = CASES[k]
        c = plan["controls"][k]
        require(t["symbol"] not in case.issue and t["path"] not in case.issue, "leaked target")
        require(
            base.split(case, c["before"], c["after"]) == (c["public"], c["hidden"]), "partition"
        )


def public(t, roots, plan):
    case = CASES[t["id"]]
    c = plan["controls"][t["id"]]

    def pick(a):
        return [a[i] for i in c["public"]]

    return base.Repository.open(str(roots[t["repo"]]) + "::" + t["parent"]), base.agent.Ticket(
        case.issue, pick(case.rows), pick(c["after"]), pick(c["before"]), case.driver
    )


async def run(roots, plan, ledger):
    validate(plan)
    ledger.mkdir()
    client = base.linked.transport(base.MODEL)
    records = {}
    async with client.session(base.MODEL.arm) as (complete, session):
        ask = base.agent.requester(client, base.MODEL.arm, complete)
        for t in tasks():
            k = t["id"]
            print("Running", k, flush=True)
            stream = []

            def trace(text, driver, rows):
                result = base.linked.ctx.spectrum(text, driver, rows)
                stream.append(dict(request=fingerprint([text, driver, rows]), result=result))
                return result

            repo, ticket = public(t, roots, plan)
            audit, _ = await base.pair(
                repo, ticket, ask, base.agent.engine.read, trace, base.linked.call_search.bge._run
            )
            records[k] = dict(audit=audit, stream=stream)
            save_new(ledger / (k + ".json"), records[k])
    require(session["removed"] and session["exited"], "unclean session")
    return dict(plan=fingerprint(plan), session=session, records=records)
