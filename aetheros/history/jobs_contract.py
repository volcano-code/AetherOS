"""ComfyUI #12166. Run the full jobs module in isolation, grade counts and previews on host."""

from aetheros.integrations.hermes.workspace_client import parse_protocol_json
from aetheros.ledger.models import canonical_json
from .contract import run_module
from .snapshot import digest

PARENT = "b0d9708974f50fce7d2448ac84e9260c87f7ade3"
TREE = "d45aa53a1ae1a288a50f8e323cf6696dd21046e1"
BLOB = "97fd803b8d0cc3107973b833dc480900a0e00ccf"
TARGET = "comfy_execution/jobs.py"
SOURCE_SHA = "a314af10f2158e5477f5744fffaab8bd5528f96c8cdf3fae9b2b50963f3c5872"
FIX = "3aace5c8dc81d7bf1c3020edcbc4e6d37caa0a29"
TEST_IMAGE = "sha256:f9a4322dd6fe1ce103f1043a5b9bb208663e2d3f12ec76f98563ec04263889c1"

# Input, parent count, correct count, expected preview (unchanged across versions).
CASES = {
    "development": (
        ({"1": {"text": ["plain text", ""]}}, 0, 2, None),
        ({"2": {"images": [None, {"filename": "sample.png"}]}}, 1, 2,
         {"filename": "sample.png", "nodeId": "2", "mediaType": "images"}),
        ({"3": {"animated": [True], "notes": "not a list", "text": [{}]}}, 1, 1, None),
        ({}, 0, 0, None),
    ),
    "independent": (
        ({"x": {"custom": [0, False, None, ["a", "b"], 1.25]}}, 0, 5, None),
        ({"x": False, "y": {"images": {}, "animated": [{"type": "output"}],
                             "other": "hidden", "audio": []}}, 0, 0, None),
        ({"7": {"text": ["α", {"type": "output"}, 3], "custom": [False]},
          "8": {"text": ["β", None]}}, 1, 6, None),
        ({"z": {"images": [{"filename": "first.png"}, 0]},
          "a": {"video": [None, {"filename": "later.mp4"}]}}, 2, 4,
         {"filename": "first.png", "nodeId": "z", "mediaType": "images"}),
        ({"a": {"images": [{"type": "temp"}]},
          "b": {"audio": ["meta", {"type": "output", "filename": "voice.wav"}]},
          "c": {"images": [{"type": "output"}]}}, 3, 4,
         {"filename": "voice.wav", "type": "output", "nodeId": "b", "mediaType": "audio"}),
        ({"n": {"mesh": [None, {"filename": "Chair.GLB", "type": "output"}]}}, 1, 2,
         {"filename": "Chair.GLB", "type": "output", "nodeId": "n", "mediaType": "mesh"}),
        ({"4": {"custom": [{"format": "video/mp4", "nodeId": "old", "mediaType": "old"}]}},
         1, 1, {"format": "video/mp4", "nodeId": "4", "mediaType": "custom"}),
    ),
}

DRIVER = '''import json
import sys
import unittest
from types import ModuleType

# get_outputs_summary does not call the API's dictionary pruning helper.
sys.modules["comfy_api.internal"] = api = ModuleType("comfy_api.internal")
api.prune_dict = None
from comfy_execution.jobs import get_outputs_summary


class Contract(unittest.TestCase):
    def test_observations(self):
        rows = [get_outputs_summary(outputs) for outputs in INPUTS]
        print(json.dumps(rows, ensure_ascii=False, sort_keys=True, separators=(",", ":")))
'''


def driver(suite):
    # Preserve insertion order. Sorting the input keys would change preview priority.
    inputs = [row[0] for row in CASES[suite]]
    return f"INPUTS = {inputs!r}\n" + DRIVER


def expected(suite, original):
    return [[old if original else count, preview] for _, old, count, preview in CASES[suite]]


def contract() -> dict[str, str]:
    return {
        key: digest(canonical_json([driver(key), expected(key, True), expected(key, False)]).encode())
        for key in CASES
    }


def assess(stdout, suite, original):
    rows = parse_protocol_json(stdout.encode())
    wanted = expected(suite, False)
    if (type(rows) is not list or len(rows) != len(wanted)
            or canonical_json(rows) + "\n" != stdout):
        raise ValueError("invalid job observations")
    if original and canonical_json(rows) != canonical_json(expected(suite, True)):
        raise ValueError("unexpected job baseline")
    matched = sum(canonical_json(actual) == canonical_json(answer)
                  for actual, answer in zip(rows, wanted, strict=True))
    return dict(matched=matched, total=len(wanted), observed_sha256=digest(stdout.encode()))


def run_suite(module: bytes, suite: str, *, original=False) -> dict:
    if original and digest(module) != SOURCE_SHA:
        raise ValueError("unexpected job module")
    stdout, meta = run_module(module, TARGET, driver(suite), TEST_IMAGE)
    return dict(assess(stdout, suite, original), suite=suite, **meta)
