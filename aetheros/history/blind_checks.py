"""Third ComfyUI holdout. Two authored suites exercise the original, dependency-free module.

The upstream JSON utility tests exercise a different API. No test is attributed to upstream.
Inputs are copied into a sealed snapshot. Expected values stay in the host grader.
"""

from aetheros.testing.backend import DockerTestBackend
from . import admit_runner as runner
from .admit_catalog import PYTEST_IMAGE
from .snapshot import digest

PR = 10362
PARENT = "6b035bfce25b5336ed2a39c72972a8a36a80f9bd"
TREE = "537608e6639263aa74e7ce57cb77e3cc79267796"
FIXED = "493b81e48f4067da95e4cee36d42a3516338da79"
FIXED_TREE = "09e6d8f8788c49a92b3c680e5a0661b8a1725a9e"
TARGET = "src/comfy/patcher_extension.py"
READABLE = ("comfy/diffusers_convert.py", "comfy/sampler_helpers.py",
            "comfy/clip_vision.py", "comfy/sample.py")
NATIVE = None
ISSUE = (
    "When two sets of model options are combined, nested settings can keep the old "
    "value while callback lists run in the wrong order. At any depth the second set "
    "should win on scalar conflicts and its list items should come after existing ones. "
    "Retain unrelated keys and the existing copy and in-place behavior."
)

# Each example specifies the two input mappings, copy flag and expected result.
REGRESSION = (
    ({}, {}, True, {}),
    ({"a": 1}, {"a": 2}, True, {"a": 2}),
    ({"v": [2]}, {"v": [3]}, True, {"v": [2, 3]}),
    ({"a": {"x": 1}}, {"a": {"x": 3}}, True, {"a": {"x": 3}}),
    ({"a": {"x": [1]}}, {"a": {"x": [2]}}, True, {"a": {"x": [1, 2]}}),
    ({"k": {"b": 0}}, {"k": {"z": 4}}, True, {"k": {"b": 0, "z": 4}}),
)

INDEPENDENT = (
    ({"p": {"v": True}}, {"p": {"v": False}}, False, {"p": {"v": False}}),
    ({"x": {"y": {"z": {"n": 7}}}}, {"x": {"y": {"z": {"n": 0}}}},
     True, {"x": {"y": {"z": {"n": 0}}}}),
    ({"x": {"y": {"z": {"n": [2, 2]}}}}, {"x": {"y": {"z": {"n": [0, 2]}}}},
     False, {"x": {"y": {"z": {"n": [2, 2, 0, 2]}}}}),
    ({"a": {"b": [1], "n": 8}, "c": [6]}, {"a": {"b": [3], "n": None}, "c": [2]},
     True, {"a": {"b": [1, 3], "n": None}, "c": [6, 2]}),
    ({"v": {"k": ["first"]}}, {"v": {"k": ["second", "third"]}},
     False, {"v": {"k": ["first", "second", "third"]}}),
    ({"q": {"a": 9, "b": 2}}, {"q": {"a": "", "c": 3}},
     True, {"q": {"a": "", "b": 2, "c": 3}}),
    ({"a": {"b": {"c": 1}}}, {"a": {"b": {"c": 2}}}, True, {"a": {"b": {"c": 2}}}),
    ({"k": []}, {"k": [], "a": {"new": [0]}}, False, {"k": [], "a": {"new": [0]}}),
    ({"k": {"old": [0]}}, {"k": {}}, True, {"k": {"old": [0]}}),
)

DRIVER = """
from comfy.patcher_extension import merge_nested_dicts

observations = []
for left, right, copy in cases:
    try:
        result = merge_nested_dicts(left, right, copy)
        observations.append([result, result is left, left, right])
    except Exception as exc:
        observations.append(type(exc).__name__)
"""


def _suite(module, name, examples):
    inputs = [(a, b, copy) for a, b, copy, _ in examples]
    expected = [[result, not copy, a if copy else result, b] for a, b, copy, result in examples]
    code = ("cases = " + repr(inputs) + "\n" + DRIVER).encode()
    files = {**runner.envelope(()), TARGET: module, "src/comfy/__init__.py": b"",
             "independent.py": code}
    data, receipt = runner.execute(PYTEST_IMAGE, files, TARGET)
    return dict(receipt, suite=name, backend_digest=DockerTestBackend(PYTEST_IMAGE).digest,
                collection_sha256=runner.fingerprint([digest(code), expected]),
                **runner.grade_independent(data, expected))


def assess(key: str, module: bytes, native: bytes | None) -> list[dict]:
    if key != "N3" or type(module) is not bytes or not 0 < len(module) <= 512 * 1024 or native is not None:
        raise ValueError("unapproved blind holdout input")
    return [_suite(module, "regression", REGRESSION),
            _suite(module, "independent", INDEPENDENT)]
