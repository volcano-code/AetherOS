"""R4-07 ComfyUI holdouts. Only the offline test backend imports upstream code.

N1 has two authored behavior suites. N2 runs the complete upstream test module
and a separate typed observation suite. The host never sends expected outputs
to the behavior probes.
"""

import re

from aetheros.testing.backend import DockerTestBackend
from . import admit_runner as runner
from .admit_catalog import PYTEST_IMAGE
from .snapshot import digest

NATIVE_SHA = "37d3382202a2ec6db391d4362907da39258775a1501eae34f2b63eac2a07822b"
NATIVE_PATH = "tests/nodes_number_convert_test.py"
TARGET = {"N1": "src/app/node_replace_manager.py",
          "N2": "src/comfy_extras/nodes_number_convert.py"}
STUBS = {
    "N1": {
        "src/app/__init__.py": b"",
        "src/aiohttp.py": b"web = None\n",
        "src/nodes.py": b"NODE_CLASS_MAPPINGS = {'New': object, 'Consumer': object}\n",
        "src/comfy_execution/__init__.py": b"",
        "src/comfy_execution/graph_utils.py": b"""
def is_link(value):
    return (isinstance(value, list) and len(value) == 2
            and isinstance(value[0], str) and isinstance(value[1], (int, float)))
""",
    },
    "N2": {
        "src/comfy_extras/__init__.py": b"",
        "src/comfy_api/__init__.py": b"",
        "src/comfy_api/latest/__init__.py": b"from . import io\nclass ComfyExtension: pass\n",
        "src/comfy_api/latest/io.py": b"""
class ComfyNode: pass

class NodeOutput(tuple):
    def __new__(cls, *items):
        return super().__new__(cls, items)
""",
        "src/typing_extensions.py": b"def override(method): return method\n",
    },
}

REPLACE = """
from types import SimpleNamespace
from app.node_replace_manager import NodeReplaceManager

observations = []
for prompt in cases:
    manager = NodeReplaceManager()
    manager.register(SimpleNamespace(
        old_node_id="Legacy", new_node_id="New",
        input_mapping=[{"old_id": "a", "new_id": "b"}, {"new_id": "scale", "set_value": 4}],
        output_mapping=[{"old_idx": 2, "new_idx": 1}]))
    manager.register(SimpleNamespace(old_node_id="Missing", new_node_id="Unavailable"))
    try:
        manager.apply_replacements(prompt)
        observations.append(prompt)
    except Exception as exc:
        observations.append(type(exc).__name__)
"""

CONVERT = """
from comfy_extras.nodes_number_convert import NumberConvertNode

observations = []
for value in cases:
    try:
        f, n = NumberConvertNode.execute(value)
        observations.append([f.hex(), n] if type(f) is float and type(n) is int else "wrong types")
    except Exception as exc:
        observations.append(type(exc).__name__)
"""


def _replacement_cases():
    # Build each prompt in the specified insertion order to detect early returns.
    old = dict(class_type="Legacy", inputs={"a": 0}, _meta={"title": "retained"})
    new = dict(class_type="New", inputs={"b": 0, "scale": 4}, _meta={"title": "retained"})
    link = dict(class_type="Consumer", inputs={"value": ["n", 2], "side": ["n", 3]}, _meta={})
    linked = dict(link, inputs={"value": ["n", 1], "side": ["n", 3]})
    bare, incomplete = {"notes": ["x"]}, {"class_type": "Legacy"}
    metadata = {"inputs": {"not_a_link_target": ["n", 2]}}
    missing = dict(class_type="Missing", inputs={}, _meta={})
    regression = [
        ({}, {}),
        ({"m": {}}, {"m": {}}),
        ({"m": {"inputs": {}}}, {"m": {"inputs": {}}}),
        ({"m": {"class_type": "Consumer"}}, {"m": {"class_type": "Consumer"}}),
        ({"n": old}, {"n": new}),
    ]
    independent = [
        ({"m": bare, "n": old}, {"m": bare, "n": new}),
        ({"n": old, "m": incomplete}, {"n": new, "m": incomplete}),
        ({"m": metadata, "n": old, "c": link}, {"m": metadata, "n": new, "c": linked}),
        ({"c": link, "m": incomplete, "n": old}, {"c": linked, "m": incomplete, "n": new}),
        ({"n": old, "m": bare, "other": old}, {"n": new, "m": bare, "other": new}),
        ({"m": incomplete, "k": metadata}, {"m": incomplete, "k": metadata}),
        ({"x": missing, "n": old}, {"x": missing, "n": new}),
        ({"n": old, "c": link, "d": link}, {"n": new, "c": linked, "d": linked}),
    ]
    return regression, independent


def _conversion_cases():
    large = 2**80 + 91
    values = [(large, large), (-large, -large), (str(large), large),
              (f"  -{large}\t", -large), (f"+00{large}", large),
              (2**53 - 1, 2**53 - 1), ("-7.875", -7), ("2.25e3", 2250),
              (-4.125, -4), (False, 0), (True, 1), ("-0.0", 0)]
    return [(v, [float(v).hex(), n]) for v, n in values] + [
        (None, "TypeError"), ("  ", "ValueError"), ("1e999", "ValueError"),
        ("not-a-number", "ValueError"),
    ]


def _observe(key, files, suite, driver, examples):
    inputs, expected = zip(*examples, strict=True)
    # Each prompt gets its own objects, even when fixtures reuse a dictionary.
    code = ("cases = " + repr(inputs) + "\n" + driver).encode()
    batch = {**files, **runner.envelope(()), "independent.py": code}
    data, receipt = runner.execute(PYTEST_IMAGE, batch, TARGET[key])
    return dict(receipt, suite=suite, collection_sha256=runner.fingerprint([digest(code), expected]),
                **runner.grade_independent(data, expected))


def _native(files, native):
    # Run the whole pinned file. Verify the exact method list, not just collection size.
    names = re.findall(rb"^    def (test_\w+)\(", native, re.M)
    selectors = [NATIVE_PATH + "::TestNumberConvertExecute::" + n.decode() for n in names]
    if len(set(selectors)) != 31:
        raise ValueError("changed native test inventory")
    batch = {**files, **runner.envelope([NATIVE_PATH]), "native/" + NATIVE_PATH: native}
    data, receipt = runner.execute(PYTEST_IMAGE, batch, TARGET["N2"])
    result = runner.grade_native(data, selectors)
    if result["collection_sha256"] != runner.fingerprint(sorted(selectors)):
        raise ValueError("changed native test collection")
    return dict(receipt, suite="native", **result)


def assess(key: str, module: bytes, native: bytes | None) -> list[dict]:
    if (key not in TARGET or type(module) is not bytes or not 0 < len(module) <= 512 * 1024
            or (key == "N1" and native is not None)
            or (key == "N2" and (type(native) is not bytes or digest(native) != NATIVE_SHA))):
        raise ValueError("unapproved holdout input")
    files = {TARGET[key]: module, **STUBS[key]}
    if key == "N1":
        regression, independent = _replacement_cases()
        rows = [_observe(key, files, "regression", REPLACE, regression),
                _observe(key, files, "independent", REPLACE, independent)]
    else:
        rows = [_native(files, native),
                _observe(key, files, "independent", CONVERT, _conversion_cases())]
    backend = DockerTestBackend(PYTEST_IMAGE).digest
    return [dict(row, backend_digest=backend) for row in rows]
