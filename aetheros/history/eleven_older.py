"""Three local ComfyUI regressions from before September 2025.

Each harness imports the complete upstream module. Only unrelated imports and
small data interfaces are substituted. No selected version is installed, no
node is executed and no tensor weights or external services are needed.
"""
from .holdout_v4 import COMFY
from .repository import Revision
from .ten_support import HistoryCase


_MERGE = """
from types import SimpleNamespace
from execution import ExecutionBlocker, merge_result_data

def call(x):
    flags, rows = x
    markers = {}
    def decode(value):
        if isinstance(value, dict) and set(value) == {'blocked'}:
            marker = ExecutionBlocker(value['blocked'])
            markers[marker] = value
            return marker
        return value
    obj = SimpleNamespace() if flags is None else SimpleNamespace(OUTPUT_IS_LIST=tuple(flags))
    results = [tuple(map(decode, row)) for row in rows]
    merged = merge_result_data(results, obj)
    return [[markers[v] if isinstance(v, ExecutionBlocker) else v for v in column]
            for column in merged]
"""

_MERGE_STUBS = {
    **{f"src/{name}.py": b"" for name in (
        "torch", "nodes", "comfy/__init__", "comfy/model_management", "comfy_execution/__init__")},
    "src/comfy/cli_args.py": b"args = None\n",
    "src/comfy_execution/graph_utils.py": b"is_link = GraphBuilder = None\n",
    "src/comfy_execution/caching.py": (
        b"HierarchicalCache = LRUCache = CacheKeySetInputSignature = CacheKeySetID = None\n"),
    "src/comfy_execution/graph.py": b"""
get_input_info = ExecutionList = DynamicPrompt = None
class ExecutionBlocker:
    def __init__(self, message):
        self.message = message
""",
}

_SILENT = {"blocked": None}
_STOP = {"blocked": "skip"}
_MERGE_CASES = {
    "public": [
        ([[True], [[[1, 2]], [_STOP], [[3]]]], [[1, 2, _STOP, 3]]),
        ([[True], [[[]], [[4, 5]]]], [[4, 5]]),
        ([[True, False], [[[7], "A"], [_SILENT, _SILENT]]], [[7, _SILENT], ["A", _SILENT]]),
    ],
    "regression": [
        ([[True], [[_SILENT]]], [[_SILENT]]),
        ([[False], [[_STOP], [[1, 2]], [False]]], [[_STOP, [1, 2], False]]),
        ([[True, True], [[_STOP, _STOP], [[0], ["b", "c"]]]], [[_STOP, 0], [_STOP, "b", "c"]]),
        ([None, [[1, [2]], [3, [4]]]], [[1, 3], [[2], [4]]]),
        ([[True], [[[[1], [2, 3]]], [_STOP], [[]]]], [[[1], [2, 3], _STOP]]),
    ],
    "independent": [
        ([[True], [[_STOP], [_SILENT], [[0, 0]], [_STOP]]], [[_STOP, _SILENT, 0, 0, _STOP]]),
        ([[False, True], [[[1], []], [2, [3]], [_SILENT, _SILENT]]], [[[1], 2, _SILENT], [3, _SILENT]]),
        ([[True, True], [[[], [None]], [["a"], []]]], [["a"], [None]]),
        ([[True], [[[]], [_STOP], [[]]]], [[_STOP]]),
        ([None, [[_SILENT], [None], ["ok"]]], [[_SILENT, None, "ok"]]),
        ([[True], [[["a", "b"]], [{"blocked": "暂停"}], [["c"]]]],
         [["a", "b", {"blocked": "暂停"}, "c"]]),
    ],
}


_VERSION = """
from argparse import ArgumentTypeError
from app.frontend_management import FrontendManager

def call(x):
    try:
        return FrontendManager.parse_version_string(x)
    except ArgumentTypeError:
        return None
"""

_VERSION_STUBS = {
    **{f"src/{name}.py": b"" for name in (
        "requests", "app/__init__", "app/logger", "utils/__init__", "comfy/__init__")},
    "src/typing_extensions.py": b"from typing import NotRequired\n",
    "src/comfy/cli_args.py": b"DEFAULT_VERSION_STRING = ''\n",
    "src/utils/install_util.py": b"get_missing_requirements_message = requirements_path = None\n",
}

_VERSION_CASES = {
    "public": [
        ("org/web@v2.0.1-rc.2", ["org", "web", "v2.0.1-rc.2"]),
        ("team-X/UI@1.0.0", ["team-X", "UI", "1.0.0"]),
        ("a/site@0.4.2beta_3", ["a", "site", "0.4.2beta_3"]),
    ],
    "regression": [
        ("alpha/ui@latest", ["alpha", "ui", "latest"]),
        ("b/c@v1.2.3", ["b", "c", "v1.2.3"]),
        ("team/ui.kit@2.5.10-QA_8", ["team", "ui.kit", "2.5.10-QA_8"]),
        ("a/ui@2.4-rc1", None),
        ("abc-1/d_e@v0.1.9rc", ["abc-1", "d_e", "v0.1.9rc"]),
        ("org/web@v1.3.0+nightly", None),
    ],
    "independent": [
        ("3D/front-end@10.20.30-preview.4_x", ["3D", "front-end", "10.20.30-preview.4_x"]),
        ("d/desk@v4.6.8_dev2", ["d", "desk", "v4.6.8_dev2"]),
        ("test/ui@0.0.0.post1", ["test", "ui", "0.0.0.post1"]),
        ("user/app@1.2.3 hi", None),
        ("org/ui@latest-beta", None),
        ("-abc/site@1.0.0", None),
        ("a/frontend@5.14.22", ["a", "frontend", "5.14.22"]),
        ("lab/desk@1.2.3/rc", None),
    ],
}


_OBJECT = """
from types import SimpleNamespace
from operator import attrgetter
from comfy.model_patcher import ModelPatcher

def call(x):
    key = x['name']
    model = SimpleNamespace(state_dict=lambda: {})
    obj = model
    *chain, leaf = key.split('.')
    for part in chain:
        child = SimpleNamespace()
        setattr(obj, part, child)
        obj = child
    setattr(obj, leaf, x['original'])
    reader = ModelPatcher(model, None, None)
    sibling = reader.clone()
    if 'override' in x:
        reader.add_object_patch(key, x['override'])
    if 'sibling' in x:
        sibling.add_object_patch(key, x['sibling'])
    sibling.patch_model(patch_weights=False)
    return [reader.get_model_object(key), sibling.get_model_object(key), attrgetter(key)(model)]
"""

_OBJECT_STUBS = {
    "src/torch.py": b"",
    "src/comfy/__init__.py": b"",
    "src/comfy/model_management.py": b"def module_size(model): return 1\n",
    "src/comfy/utils.py": b"""
from operator import attrgetter

def get_attr(obj, name):
    return attrgetter(name)(obj)

def set_attr(obj, name, value):
    path, _, key = name.rpartition('.')
    owner = get_attr(obj, path) if path else obj
    previous = getattr(owner, key)
    setattr(owner, key, value)
    return previous
""",
}

_OBJECT_CASES = {
    "public": [
        (dict(name="scale", original=4, sibling=9), [4, 9, 9]),
        (dict(name="codec.type", original="a", sibling="b", override="c"), ["c", "b", "b"]),
        (dict(name="enabled", original=False, sibling=True), [False, True, True]),
    ],
    "regression": [
        (dict(name="layer.bias", original=0, sibling=7), [0, 7, 7]),
        (dict(name="mode", original="normal"), ["normal", "normal", "normal"]),
        (dict(name="width", original=32, override=0, sibling=16), [0, 16, 16]),
        (dict(name="block.attn.mask", original=None, sibling=[1, 1]), [None, [1, 1], [1, 1]]),
        (dict(name="axes", original=[1, 2], override=[]), [[], [1, 2], [1, 2]]),
    ],
    "independent": [
        (dict(name="feature", original={"a": 1}, sibling={}), [{"a": 1}, {}, {}]),
        (dict(name="layer.sigma", original=0.75, sibling=0.0, override=None), [None, 0.0, 0.0]),
        (dict(name="encoder.output.norm", original="A", sibling=None), ["A", None, None]),
        (dict(name="prompt", original="", sibling="B"), ["", "B", "B"]),
        (dict(name="size", original=8, override=12), [12, 8, 8]),
        (dict(name="encoder.config", original={"n": 2}), [{"n": 2}, {"n": 2}, {"n": 2}]),
        (dict(name="params", original=[], sibling=[1]), [[], [1], [1]]),
    ],
}


def cohort():
    return (
        HistoryCase(
            "V05", 4836,
            Revision("32a60a7bacc9f623099ef41dcc1b4a7a2d22f23d", "bd80d2cabdd2f3148ac3fa6fab374d7c91acb0ef"),
            Revision("a5da4d0b3e72bb3b6ceafd54c0684fbf95a9d81f", "1136583a8db36bf3cb7de72ff8bf7a131ed0e6c4"),
            "Merging node results fails when one invocation is blocked and an output is declared as a list. "
            "A blocked result counts as one item in the output, retaining the original blocker object. "
            "Flatten ordinary list outputs one level in invocation order. Scalar outputs stay grouped, "
            "including when no output flags were provided.",
            "src/execution.py",
            ("comfy_execution/graph.py", "comfy_execution/graph_utils.py", "comfy_execution/caching.py",
             "node_helpers.py"),
            None, COMFY, "merge_result_data", _MERGE, _MERGE_STUBS, _MERGE_CASES,
        ),
        HistoryCase(
            "V06", 8498,
            Revision("365f9ed15720b24f5a14be5320e7cd7325124c1c", "0c921957b31d9648f9bd2615696f261b8c482127"),
            Revision("ecb8d15e7a778ed28e03fc131a8621b2f2945fe8", "88844a37c3d2fab5a0196278ba3c413f9576c4e0"),
            "The frontend version selector rejects release tags with suffixes. After the optional v "
            "and three dotted numeric components, allow ASCII letters, digits, hyphens, underscores "
            "and dots. Preserve the owner, repository and full tag verbatim. Keep the bare latest "
            "alias and existing validation of malformed selectors.",
            "src/app/frontend_management.py",
            ("utils/install_util.py", "app/logger.py", "app/custom_node_manager.py", "comfy/cli_args.py"),
            None, COMFY, "FrontendManager.parse_version_string", _VERSION, _VERSION_STUBS, _VERSION_CASES,
        ),
        HistoryCase(
            "V07", None,
            Revision("1a0486bb96fb1ff10f4ea3c0d62eb815e9630585", "41ea4cbd42175da49b894acb631093040f186563"),
            Revision("1f4fc9ea0ccceba2e86668a22d86e63b3d262b83", "a8f4a657ad9423df067d4bdc83d533c15dd66106"),
            "Reading an object through one model patcher sometimes returns another clone's replacement. "
            "An override on the reader takes priority. Otherwise a sibling's edit must leave the original "
            "value visible to the reader, including nested attributes and falsey values. Keep the "
            "sibling's own view and the live model unchanged.",
            "src/comfy/model_patcher.py",
            ("comfy/model_base.py", "comfy/model_sampling.py", "comfy/clip_vision.py", "comfy/model_detection.py"),
            None, COMFY, "ModelPatcher.get_model_object", _OBJECT, _OBJECT_STUBS, _OBJECT_CASES,
        ),
    )
