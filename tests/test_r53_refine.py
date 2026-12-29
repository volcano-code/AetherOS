"""Counterexample-directed review. Reuse witnessed proposals without another request."""

from copy import deepcopy
import json
from unittest import TestCase
from aetheros.history.admit_runner import fingerprint
from aetheros.workbench import (
    atomic_edit as atom,
    causal_refine as review,
    causal_fragments as fragments,
    causal_evidence as evidence,
    reliable_agent as reliable,
)
from test_r53_interventions import scenario
from test_r53_evidence import events
from test_r53_proof import PARENT, RIGHT


def slicing(source="def f(seq, total):\n    stop = total / 3\n    return seq[-stop:]"):
    bad = events(2, 3, (3, "TypeError"), exc="TypeError")
    bad["frames"] = [[3, {"total": "int", "stop": "float", "seq": "list"}]]
    return scenario(
        source,
        "Use integral chunks.",
        [[[1, 2, 3, 4], 4], [[4, 5, 6], 3]],
        [bad, deepcopy(bad)],
        [["value", [4]], ["value", [6]]],
    )


def sample(case, at, expr, observations=None):
    repo, ticket, hit = case
    body = dict(at=at, expr=expr)
    response = json.dumps({"fix": body, "other": body})
    entry = dict(
        role="fix",
        at=at,
        request=fingerprint([at, expr]),
        error="unbound_local" if observations is None else None,
    )
    row = dict(
        status="rejected" if observations is None else "failed",
        stage="edit",
        turn={"response": response, "finish": "stop"},
        candidates=[entry],
        origin="written",
        executed=observations is not None,
        error=entry["error"],
        selected=None,
    )
    if observations is not None:
        src = atom.sources(repo, hit["sites"])
        profile = evidence.Profile(src, hit["observations"], ticket.expected, ticket.issue)
        proposal = fragments.compile_change(repo, hit["sites"], src, profile, at, expr)
        row.update(
            at=at,
            selected="fix",
            syntax=fragments.identity(proposal),
            patch=fingerprint(proposal["diff"]),
            observed=observations,
        )
        row["error"], row["feedback"] = reliable._diagnose(
            ticket, hit["observations"], observations, []
        )
    return row


def threshold():
    case = scenario(
        "def f(n):\n    if not 1 <= n <= 9:\n        raise ValueError('outside')\n    return n",
        "Reject at the upper boundary.",
        [[7], [8], [3]],
        [events(2, 4, outcome=i) for i in (7, 8, 3)],
        [["error", "ValueError"], ["error", "ValueError"], ["value", 3]],
    )
    row = sample(
        case,
        "A:2",
        "if not 1 <= n <= 7: raise ValueError('outside')",
        [
            events(2, 3, 5, outcome=7),
            events(2, (2, "ValueError"), exc="ValueError"),
            events(2, 3, 5, outcome=3),
        ],
    )
    return case, row


def conversion():
    case = scenario(
        PARENT.replace("parse(", "f("),
        "Accept parsed values.",
        [[3], ["abc"]],
        [
            events(2, 3, (3, "TypeError"), exc="TypeError"),
            events(2, 3, (3, "ValueError"), 4, 5, outcome="abc"),
        ],
        [["value", ["0", "1", "2"]], ["value", "abc"]],
    )
    return case, sample(case, "A:3", RIGHT)


class Refine(TestCase):
    def run_case(self, case, prior=(), observations=None, probes=()):
        self.programs = []

        def run(code, driver, inputs):
            self.programs.append(code)
            self.assertEqual(inputs, case[1].inputs)
            if observations is not None:
                return observations
            return [dict(value=out, events=[[2, "line", ""]]) for out in case[1].expected]

        return review.revise(*case, list(prior), dict(probes=list(probes)), trace=run)

    def test_follows_last_assignment_of_a_float_used_as_a_slice(self):
        case = slicing()
        row, candidate = self.run_case(case)
        self.assertEqual(len(self.programs), 1)
        self.assertEqual(
            (row["at"], row["basis"]["use"], row["kind"]), ("A:2", "A:3", "index_type")
        )
        self.assertIn("stop = total // 3", candidate["diff"])
        self.assertEqual(row["origin"], "rule")
        self.assertEqual(row["status"], "public_pass")
        self.assertEqual(
            review.render(case[0], case[2]["sites"], row, candidate["edits"])[2], candidate["diff"]
        )

    def test_missing_or_disagreeing_type_evidence_stops(self):
        for name in ("stop", "total", "seq", "frame", "error"):
            case = slicing()
            last = case[2]["observations"][-1]
            if name == "frame":
                last.pop("frames")
            elif name == "error":
                last["events"][-1][-1] = "IndexError"
            else:
                last["frames"][0][1][name] = "custom"
            with self.subTest(name=name):
                self.assertEqual(self.run_case(case), (None, None))
                self.assertFalse(self.programs)

    def test_provenance_must_reach_exactly_one_indexed_use(self):
        for line in (
            "return seq[:2]",
            "return stop * 4",
            "return seq[other + stop:]",
            "return seq[int(stop):]",
        ):
            case = slicing("def f(seq, total):\n    stop = total / 3\n    " + line)
            self.assertEqual(self.run_case(case), (None, None))
        case = slicing(
            "def f(seq, total):\n    stop = total / 3\n    stop = 1.5\n    return seq[stop:]"
        )
        for obs in case[2]["observations"]:
            obs["events"] = [
                [2, "line", ""],
                [3, "line", ""],
                [4, "line", ""],
                [4, "exception", "TypeError"],
            ]
            obs["frames"][0][0] = 4
        self.assertEqual(self.run_case(case), (None, None))

    def test_partial_guard_uses_the_remaining_counterexample(self):
        case, old = threshold()
        snapshot = deepcopy(old)
        row, patch = self.run_case(case, [old])
        self.assertEqual(old, snapshot)
        self.assertEqual(row["kind"], "boundary")
        self.assertEqual(row["origin"], "rule")
        self.assertTrue(row["executed"])
        self.assertEqual(row["basis"]["step"], 1)
        self.assertIn("1 <= n < 7", patch["code"]["A"])
        self.assertEqual(patch["code"]["A"].count("raise"), 1)

    def test_no_boundary_guess_without_matching_failed_input_and_witness(self):
        for reason in ("rejected", "regressed", "patch", "input", "reply", "digest"):
            case, row = threshold()
            if reason == "rejected":
                row["executed"] = False
            elif reason == "regressed":
                row["feedback"]["regressed"] = [2]
            elif reason == "patch":
                row["patch"] = "0" * 64
            elif reason == "reply":
                row["turn"]["response"] = "{}"
            elif reason == "digest":
                row["candidates"][0]["request"] = "e" * 64
            else:
                case[1].inputs[0][0] = 6
            self.assertEqual(self.run_case(case, [row]), (None, None), reason)
            self.assertFalse(self.programs)

    def test_proven_model_answer_retains_its_origin(self):
        case, prior = conversion()
        row, patch = self.run_case(case, [prior])
        self.assertEqual(row["origin"], "written")
        self.assertIsNone(row["turn"])
        self.assertEqual(row["kind"], "normal_assignment")
        self.assertIn(RIGHT, patch["diff"])
        self.assertFalse(row["feedback"]["failed"])
        self.assertEqual(
            review.render(case[0], case[2]["sites"], row, patch["edits"])[1], patch["modules"]
        )

    def test_no_invention_or_second_execution(self):
        for change in (
            "code",
            "binding",
            "different_error",
            "incomplete",
            "public_pass",
            "regressed",
            "continued",
        ):
            case, row = conversion()
            if change == "code":
                row["turn"]["response"] = "invalid"
            elif change == "binding":
                row["candidates"][0]["request"] = "0" * 64
            elif change == "different_error":
                row["candidates"][0]["error"] = "new_call"
            elif change == "incomplete":
                row["status"] = "inconclusive"
            elif change == "regressed":
                row["turn"]["finish"] = "length"
            elif change == "continued":
                row["continued"] = "digest"
            else:
                row["status"] = "public_pass"
            self.assertEqual(self.run_case(case, [row]), (None, None), change)
            self.assertFalse(self.programs)
        case, row = conversion()
        first, _ = self.run_case(case, [row], case[2]["observations"])
        self.assertEqual(self.run_case(case, [row, first]), (None, None))
        self.assertFalse(self.programs)

    def test_probes_are_never_submissions_and_missing_evidence_blocks(self):
        case = slicing()
        row, _ = self.run_case(case)
        for probe in (
            dict(status="inconclusive"),
            dict(status="measured", syntax=row["syntax"]),
            dict(status="measured", syntax="other", experiment=row["program"]),
        ):
            self.assertEqual(self.run_case(case, probes=[probe]), (None, None))
            self.assertFalse(self.programs)
        failed, result = self.run_case(case, observations=case[2]["observations"])
        self.assertIsNone(result)
        self.assertEqual(failed["status"], "failed")
        partial, result = self.run_case(case, observations=[])
        self.assertIsNone(result)
        self.assertEqual(partial["status"], "inconclusive")
