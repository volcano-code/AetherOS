"""Disjoint public, regression and independent observations for the sealed reserve.

Only inputs and import substitutes enter the offline container. Expected values
and observed-output comparisons stay with the host.
"""

from textwrap import indent

from aetheros.ledger.models import canonical_json
from aetheros.testing.backend import DockerTestBackend
from . import admit_runner as runner
from .admission import require
from .admit_catalog import PYTEST_IMAGE
from .checks_v4 import DRIVER
from .snapshot import digest

SUITES = ("public", "regression", "independent")
SHAPE_STUBS = {
    "src/comfy_extras/__init__.py": b"",
    "src/comfy_extras/nodes_latent.py": b"reshape_latent_to = None\n",
    "src/comfy/__init__.py": b"",
    "src/comfy/model_management.py": b"",
    "src/torch/nn/__init__.py": b"",
    "src/torch/nn/functional.py": b"",
    "src/PIL/__init__.py": b"Image = None\n",
    "src/numpy.py": b"",
    "src/node_helpers.py": b"",
    "src/nodes.py": b"MAX_RESOLUTION = 16384\n",
    "src/typing_extensions.py": b"def override(fn): return fn\n",
    "src/comfy_api/__init__.py": b"",
    "src/comfy_api/latest.py": b"""
class Field:
    Type = object

class io:
    Image = Mask = Combo = Autogrow = Field
    ComfyNode = Schema = object
    @staticmethod
    def NodeOutput(*args):
        return args
ComfyExtension = object
""",
    "src/torch/__init__.py": b"""
class Tensor:
    def __init__(self, shape):
        self.shape = list(shape)
    def movedim(self, src, dst):
        dims = self.shape.copy()
        value = dims.pop(src)
        dims.insert(dst % len(self.shape), value)
        return Tensor(dims)
    def unsqueeze(self, dim):
        return Tensor(self.shape[:dim] + [1] + self.shape[dim:])
    def squeeze(self, dim):
        assert self.shape[dim] == 1
        return Tensor(self.shape[:dim] + self.shape[dim+1:])
""",
    "src/comfy/utils.py": b"""
from torch import Tensor
calls = []
def common_upscale(image, width, height, method, crop):
    assert type(width) is type(height) is int
    batch, channels, _, _ = image.shape
    calls.append((method, crop))
    return Tensor([batch, channels, height, width])
""",
}

SHAPE_DRIVER = """
from comfy_extras import nodes_post_processing as node
from comfy.utils import calls
from torch import Tensor

def observe(args):
    shape, size, method = args
    calls.clear()
    if independent:
        settings = {"resize_type": node.ResizeType.SCALE_SHORTER_DIMENSION, "shorter_size": size}
        output, = node.ResizeImageMaskNode.execute(Tensor(shape), method, settings)
    else:
        output = node.scale_shorter_dimension(Tensor(shape), size, method)
    assert calls == [(method, "disabled")]
    return output.shape
"""

# Shapes are B,H,W,C for images and B,H,W for masks. The independent split
# enters through the node and includes non-integral aspect ratios and ties.
SHAPES = {
    "public": [
        (([1, 480, 320, 3], 160, "area"), [1, 240, 160, 3]),
        (([1, 300, 100], 200, "bilinear"), [1, 600, 200]),
        (([1, 200, 400, 3], 80, "area"), [1, 80, 160, 3]),
    ],
    "regression": [
        (([1, 768, 512, 3], 256, "area"), [1, 384, 256, 3]),
        (([2, 320, 160, 4], 320, "bilinear"), [2, 640, 320, 4]),
        (([1, 600, 300], 300, "nearest-exact"), [1, 600, 300]),
        (([2, 128, 128, 3], 512, "lanczos"), [2, 512, 512, 3]),
        (([1, 200, 250], 100, "bicubic"), [1, 100, 125]),
    ],
    "independent": [
        (([1, 601, 400, 3], 200, "bicubic"), [1, 300, 200, 3]),
        (([3, 603, 400], 200, "area"), [3, 302, 200]),
        (([2, 720, 500, 4], 128, "bilinear"), [2, 184, 128, 4]),
        (([1, 191, 127], 320, "nearest-exact"), [1, 481, 320]),
        (([1, 512, 768, 3], 320, "lanczos"), [1, 320, 480, 3]),
        (([3, 64, 64], 96, "area"), [3, 96, 96]),
    ],
}

JSON_DRIVER = """
from researchclaw.agents.base import BaseAgent

def observe(text):
    return BaseAgent._parse_json(text)
"""

JSON_STUBS = {"src/researchclaw/__init__.py": b"", "src/researchclaw/agents/__init__.py": b""}

# Parse rather than search through a successfully decoded non-object. In particular
# a mapping inside a list is not the response object.
RESPONSES = {
    "public": [
        ('[{"score":1}]', None),
        ('42', None),
        ('{"score": 3}', {"score": 3}),
    ],
    "regression": [
        ('[]', None),
        ('[1, 2, 3]', None),
        ('"title"', None),
        ('{}', {}),
        ('{"valid":false, "numbers":[1, 2]}', {"valid": False, "numbers": [1, 2]}),
    ],
    "independent": [
        ('  false\n', None),
        ('```json\n[{"title":"X"}]\n```', None),
        ('Before\n```\ntrue\n```', None),
        ('```json\n{"name":"标题", "data":[{}]}\n```', {"name": "标题", "data": [{}]}),
        ('Response: {"color": "blue"} End.', {"color": "blue"}),
        ('No structured result', None),
    ],
}

TARGET = {"K1": "src/comfy_extras/nodes_post_processing.py",
          "K2": "src/researchclaw/agents/base.py"}
CASES = {"K1": (SHAPE_DRIVER, SHAPE_STUBS, SHAPES), "K2": (JSON_DRIVER, JSON_STUBS, RESPONSES)}


def check_split(key):
    require(key in CASES, "unknown reserve case")
    examples = CASES[key][2]
    require(examples.keys() == set(SUITES), "unexpected suites")
    seen = set()
    for suite in SUITES:
        inputs = [canonical_json(item) for item, _ in examples[suite]]
        require(len(inputs) == len(set(inputs)) >= 2 and seen.isdisjoint(inputs), "overlapping inputs")
        seen.update(inputs)


def build(key, suite):
    require(key in CASES and suite in SUITES, "unknown fixture")
    script, stubs, examples = CASES[key]
    inputs, expected = zip(*examples[suite], strict=True)
    header = f"cases = {inputs!r}\nindependent = {suite == 'independent'}\ntry:\n"
    code = (header + indent(script, "    ") + DRIVER).encode()
    return code, inputs, [canonical_json(item) for item in expected]


def describe(key, item):
    if key == "K1":
        shape, size, method = item
        return f"shape={shape}, shorter side={size}, method={method}"
    return item


def run(key, module, suite):
    require(type(module) is bytes and 0 < len(module) <= 512 * 1024, "invalid reserve module")
    script, inputs, expected = build(key, suite)
    target, stubs = TARGET[key], CASES[key][1]
    files = {**runner.envelope(()), **stubs, target: module, "independent.py": script}
    observed, receipt = runner.execute(PYTEST_IMAGE, files, target)
    require(type(observed) is list and all(type(v) is str and len(v.encode()) <= 1024 for v in observed),
            "invalid reserve response")
    result = dict(receipt, suite=suite, backend_digest=DockerTestBackend(PYTEST_IMAGE).digest,
                  collection_sha256=runner.fingerprint([digest(script), runner.hashes(stubs), expected]),
                  **runner.grade_independent(observed, expected))
    if suite == "public":
        result["examples"] = [dict(input=describe(key, item), expected=wanted, actual=value,
                                   passed=wanted == value)
                              for item, wanted, value in zip(inputs, expected, observed, strict=True)]
    return result
