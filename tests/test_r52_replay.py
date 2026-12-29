"""Exercise both sides of the evidence boundary with synthetic values, no inference or execution."""

import asyncio
from contextlib import asynccontextmanager
from copy import deepcopy
from dataclasses import asdict
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch

from aetheros.history import reliable_study as s, reliable_score as score
from aetheros.workbench import autopilot
from test_21_vectors import snapshot


def inputs(_, item):
    f = item["issue"].split()[0]
    repo = snapshot({"calc.py": f"def {f}(x, y):\n    return x - y\n"}, item["parent"][0])
    return repo, autopilot.Ticket(**{k: v for k, v in item.items() if k not in ("repo", "parent")})


def fixtures(count=10):
    rows = [[4, 1], [4, 2], [5, 3], [5, 0], [6, 0], [8, 9], [8, 10], [8, 2], [5, 5]]
    before = [["value", x - y] for x, y in rows]
    after = [["value", x + y] for x, y in rows]
    answer = dict(base=s.BASELINE, sources={}, native={}, tasks={}, controls={})
    data = dict(scope="blind", tickets={})
    for i in range(1, count + 1):
        key = f"F{i:02}"
        repo = ["one", "two", "three"][i % 3]
        symbol = "plus" + chr(96 + i) * 4
        rev = f"{i:x}" * 40
        issue = symbol + " should add instead of subtracting"
        ticket = autopilot.Ticket(issue, rows[:4], after[:4], before[:4])
        data["tickets"][key] = dict(repo=repo, parent=rev, **asdict(ticket))
        answer["tasks"][key] = dict(
            id=key,
            parent=rev,
            fixed=f"bcdef{i:02}" + "0" * 33,
            repo="fixtures/" + repo,
            qualified=symbol,
            symbol=symbol,
            path="calc.py",
            lines=[1, 1],
            change_sha256=s.fingerprint(symbol),
            issues=[],
            title=symbol,
        )
        answer["controls"][key] = dict(
            issue=issue,
            driver=ticket.adapter,
            rows=rows,
            before=before,
            after=after,
            mutated=after[:4] + before[4:],
            public=list(range(4)),
            hidden=list(range(4, 9)),
        )
    data["commitment"] = s.fingerprint(answer)
    return data, answer


def trace(text, driver, rows):
    return [
        dict(value=["value", x + y if "x + y" in text else x - y], events=[[2, "line", ""]])
        for x, y in rows
    ]


def vectors(self, repo, issue):
    return dict(
        cosines=[0],
        query=s.digest(issue.encode()),
        profile=self.namespace,
        hits=0,
        misses=1,
        batches=1,
        documents=s.fingerprint(list(repo.files)),
    )


def transport():
    client = s.long_agent.transport(s.MODEL)
    sessions = []

    @asynccontextmanager
    async def session(arm):
        stamp = s.fingerprint(["fixture", len(sessions)])
        sessions.append(stamp)

        async def complete(prompt):
            fix = dict(at="A:2", python="return x + y")
            if "edits" in prompt["schema"]["properties"]:
                reply = dict(edits=[dict(at="A:2", op="replace", new=fix["python"])])
            else:
                reply = dict(
                    fix=fix,
                    revision=dict(at="A:2", expression="x + y"),
                    guard=dict(at="A:2", when="True", value="None"),
                )
            raw = dict(
                manifest=s.MODEL.pin,
                version=s.VERSION,
                elapsed_ns=1500,
                response=dict(
                    model=s.MODEL.name,
                    done=True,
                    done_reason="stop",
                    message=dict(role="assistant", content=json.dumps(reply)),
                    prompt_eval_count=25,
                    eval_count=30,
                ),
            )
            return client.inspect(raw, prompt, s.VERSION, 5, arm)

        yield (
            complete,
            dict(version=s.VERSION, arm=arm, session_sha256=stamp, exited=True, removed=True),
        )

    client.session = session
    client._mounts = lambda *_: None
    return client, sessions


class Replay(TestCase):
    def test_round_trip_and_reject_changed_evidence(self):
        data, answer = fixtures()
        client, sessions = transport()
        with (
            TemporaryDirectory() as tmp,
            patch.object(s, "EV", Path(tmp)),
            patch.object(s.long_agent, "transport", return_value=client),
            patch.object(s.base.protocol, "inputs", inputs),
            patch.object(s.vector_index.VectorIndex, "score", vectors),
            patch.object(s.execution_context, "spectrum", trace),
            patch("builtins.print"),
        ):
            s.write(s.EV / "policy.json", s.policy())
            plan = s.register(data, "blind")
            folder = s.EV / "run"
            asyncio.run(s.generate(data, plan, {}, folder))
            batch = s.read(folder / "frozen.json")
            self.assertEqual(len(sessions), 10)
            with patch.object(client, "session", side_effect=AssertionError("no replay inference")):
                programs = asyncio.run(score.replay(data, plan, batch, {}, execute=True))
                self.assertEqual(programs, asyncio.run(score.replay(data, plan, batch, {})))
            self.assertEqual(len(programs), 20)
            with patch.object(
                score.blind_score.oracle,
                "observe",
                lambda code, driver, rows: [r["value"] for r in trace(code, driver, rows)],
            ):
                hidden = score.hidden(programs, answer, batch)
            result = score.summarize(data, plan, batch, answer, hidden)
            self.assertEqual(result["totals"]["reliable"]["independent"], 10)
            self.assertEqual(result["paired"]["independent"]["both"], plan["tasks"])
            self.assertEqual(
                result["totals"]["reliable"]["public_effects"],
                dict(same_output=0, improved=10, new_regression=0, net_improvement=10),
            )
            changed = deepcopy(batch)
            changed["records"]["F01"]["arms"]["reliable"]["attempts"][0]["turn"]["response"] = "{}"
            changed["seal"] = s.fingerprint(changed["records"])
            with self.assertRaises(ValueError):
                score.verify_generation(data, plan, changed)
            changed = deepcopy(batch)
            changed["records"]["F01"]["calls"][1]["request"] = "0" * 64
            changed["seal"] = s.fingerprint(changed["records"])
            with self.assertRaises(ValueError):
                asyncio.run(score.replay(data, plan, changed, {}))
            answer["controls"]["F01"]["hidden"] = []
            with self.assertRaises(ValueError):
                score.summarize(data, plan, batch, answer, hidden)
