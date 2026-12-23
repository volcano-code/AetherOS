"""Four fresh ComfyUI behavior changes in disjoint modules and commits.

The isolated runner imports a complete historical module for each case. Small
stand-ins supply imports and model tensor metadata and spatially constant
pixels; no model weights, external service or working tree are needed.
"""
from .holdout_v4 import COMFY
from .repository import Revision
from .ten_support import HistoryCase


_CACHE = """
from comfy_execution.caching import to_hashable

def decode(item):
    if isinstance(item, list):
        return [decode(v) for v in item]
    if isinstance(item, dict):
        if item.keys() == {"bytes"}:
            return bytes(item["bytes"])
        return {k: decode(v) for k, v in item.items()}
    return item

def call(pair):
    left, right = [to_hashable(decode(v)) for v in pair]
    hash(left)
    hash(right)
    return left == right
"""

_CACHE_STUBS = {
    "src/comfy_execution/__init__.py": b"",
    "src/comfy_execution/graph.py": b"DynamicPrompt = object\n",
    "src/comfy_execution/graph_utils.py": b"is_link = None\n",
    "src/nodes.py": b"",
    "src/psutil.py": b"",
    "src/torch.py": b"",
}
_CACHE_ROWS = {
    "public": [
        ([{"bytes": [97, 98]}, [97, 98]], False),
        ([{"bytes": [65]}, {"bytes": [65]}], True),
        ([[1, 2], [2, 1]], False),
    ],
    "regression": [
        ([{"bytes": []}, []], False),
        ([{"bytes": [0, 255]}, {"bytes": [255, 0]}], False),
        ([["x", {"bytes": [3]}], ["x", [3]]], False),
        ([{"a": 5, "b": None}, {"b": None, "a": 5}], True),
    ],
    "independent": [
        ([{"rgb": {"bytes": [7, 8, 9]}}, {"rgb": [7, 8, 9]}], False),
        ([[{"bytes": []}], [[]]], False),
        ([[{"bytes": [11]}, 5], [{"bytes": [11]}, 5]], True),
        ([{"bytes": [65]}, "A"], False),
        ([{"x": 2}, {"y": 2}], False),
        ([[1, True, None], [1, True, None]], True),
    ],
}

_ALPHA = """
from node_helpers import image_alpha_fix
from torch import Pixel

def call(pair):
    images = [Pixel(row) for row in pair]
    result = image_alpha_fix(*images)
    return [img.values for img in result]
"""
_ALPHA_STUBS = {
    "src/comfy/__init__.py": b"",
    "src/comfy/cli_args.py": b"args = None\n",
    "src/PIL/__init__.py": b"ImageFile = None\nUnidentifiedImageError = OSError\n",
    "src/torch.py": b"""
from types import SimpleNamespace

class Pixel:
    def __init__(self, values):
        self.values = list(values)
        self.shape = (1, 1, 1, len(values))
    def __getitem__(self, index):
        assert index[0] is Ellipsis
        return Pixel(self.values[index[-1]])
    def __setitem__(self, index, value):
        assert index[0] is Ellipsis and type(index[-1]) is int
        self.values[index[-1]] = float(value)

def pad(pixel, widths, mode="constant", value=0):
    assert mode == "constant" and len(widths) == 2 and min(widths) >= 0
    value = 0.0 if value is None else float(value)
    return Pixel([value] * widths[0] + pixel.values + [value] * widths[1])

nn = SimpleNamespace(functional=SimpleNamespace(pad=pad))
""",
}


def _pixel(destination, source, expected_source):
    return ([destination, source], [destination, expected_source])


_ALPHA_ROWS = {
    "public": [
        _pixel([1, 0, 0, 0.3], [0, 1, 0], [0, 1, 0, 1.0]),
        _pixel([1, 0, 0], [0, 0, 1, 0.7], [0, 0, 1]),
        _pixel([0, 0, 0], [1, 1, 1], [1, 1, 1]),
    ],
    "regression": [
        _pixel([0, 0, 1, 0], [1, 1, 1], [1, 1, 1, 1.0]),
        _pixel([0, 1, 1, 1], [1, 0, 1], [1, 0, 1, 1.0]),
        _pixel([1, 0, 1], [0, 1, 1, 0], [0, 1, 1]),
        _pixel([1, 0, 0, 1], [0, 1, 0, 0.2], [0, 1, 0, 0.2]),
    ],
    "independent": [
        _pixel([0.1, 0.9, 1, 0.25], [0.4, 0, 0.6], [0.4, 0, 0.6, 1.0]),
        _pixel([1, 1, 1, 0], [0, 0, 0], [0, 0, 0, 1.0]),
        _pixel([0, 0, 0, 0.75], [0, 0, 0, 0], [0, 0, 0, 0]),
        _pixel([0.5, 0.5, 0.5], [0, 1, 1, 1], [0, 1, 1]),
        _pixel([1, 1, 0], [0, 0, 0.1], [0, 0, 0.1]),
    ],
}

_OUTPUT = """
from comfy_api.latest._io import NodeOutput, ExecutionBlocker

def call(item):
    data = dict(item)
    if "block" in data:
        data["result"] = ExecutionBlocker(data.pop("block"))
    try:
        node = NodeOutput.from_dict(data)
    except TypeError:
        return "TypeError"
    return [node.result, node.ui, node.expand, node.block_execution]
"""
_OUTPUT_STUBS = {
    "src/typing_extensions.py": b"from typing import NotRequired, final\n",
    "src/torch.py": b"Tensor = object\n",
    "src/comfy_api/__init__.py": b"",
    "src/comfy_api/latest/__init__.py": b"",
    "src/comfy_api/latest/_resources.py": b"Resources = ResourcesLocal = object\n",
    "src/comfy_api/latest/_util.py": b"MESH = VOXEL = object\n",
    "src/comfy_api/internal.py": b"""
_ComfyNodeInternal = _NodeOutputInternal = object
first_real_override = is_class = prune_dict = shallow_clone_class = None
classproperty = property
def copy_class(cls):
    return type(cls.__name__, (cls,), {})
""",
    "src/comfy_execution/__init__.py": b"",
    "src/comfy_execution/graph_utils.py": b"""
class ExecutionBlocker:
    def __init__(self, message):
        self.message = message
""",
}
_OUTPUT_ROWS = {
    "public": [
        ({"result": [3, "ok"]}, [[3, "ok"], None, None, None]),
        ({"ui": {"kind": "text"}}, [None, {"kind": "text"}, None, None]),
        ({"block": "later"}, [None, None, None, "later"]),
    ],
    "regression": [
        ({"result": [0]}, [[0], None, None, None]),
        ({"result": []}, [None, None, None, None]),
        ({"result": ["x"], "expand": {"id": 19}}, [["x"], None, {"id": 19}, None]),
        ({"block": "skip", "ui": {"value": "x"}}, [None, None, None, "skip"]),
    ],
    "independent": [
        ({"result": [[1, 2]]}, [[[1, 2]], None, None, None]),
        ({"result": [None, 0, False]}, [[None, 0, False], None, None, None]),
        ({"expand": {}}, [None, None, {}, None]),
        ({"ui": {}, "result": ["y", "x"], "expand": {"k": 9}}, [["y", "x"], {}, {"k": 9}, None]),
        ({"block": "paused", "expand": {}}, [None, None, None, "paused"]),
        ({}, [None, None, None, None]),
    ],
}

_BATCH = """
from torch import Tensor
from nodes import ImageBatch

def call(pair):
    images = [Tensor([n, h, w, len(pixel)], [pixel] * n) for n, h, w, pixel in pair]
    try:
        result, = ImageBatch().batch(*images)
        return [result.shape, result.pixels]
    except ValueError:
        return "shape mismatch"
"""
_BATCH_STUBS = {
    **{f"src/{name}.py": b"" for name in (
        "numpy", "safetensors/__init__", "safetensors/torch", "comfy/__init__",
        "comfy/diffusers_load", "comfy/samplers", "comfy/sample", "comfy/sd",
        "comfy/controlnet", "comfy/clip_vision", "comfy/model_management", "comfy_api/__init__",
        "folder_paths", "latent_preview", "node_helpers",
    )},
    "src/PIL/__init__.py": b"Image = ImageOps = ImageSequence = None\n",
    "src/PIL/PngImagePlugin.py": b"PngInfo = None\n",
    "src/comfy/cli_args.py": b"args = None\n",
    "src/comfy/comfy_types.py": b"""
class IO:
    CONDITIONING = "CONDITIONING"
ComfyNodeABC = InputTypeDict = FileLocator = object
""",
    "src/comfy_api/internal.py": b"register_versions = ComfyAPIWithVersion = None\n",
    "src/comfy_api/version_list.py": b"supported_versions = []\n",
    "src/comfy_api/latest.py": b"io = ComfyExtension = None\n",
    "src/torch.py": b"""
# Each image is constant over both spatial axes. A resize keeps that pixel.
class Tensor:
    def __init__(self, shape, pixels):
        self.shape = list(shape)
        self.pixels = pixels
    def movedim(self, old, new):
        shape = self.shape.copy()
        size = shape.pop(old)
        shape.insert(new % len(self.shape), size)
        return Tensor(shape, self.pixels)
    def __getitem__(self, index):
        assert index[0] is Ellipsis and isinstance(index[1], slice)
        pixels = [p[index[1]] for p in self.pixels]
        return Tensor([*self.shape[:3], len(pixels[0])], pixels)

def cat(images, dim=0):
    left, right = images
    assert dim == 0
    if left.shape[1:] != right.shape[1:]:
        raise ValueError("incompatible sizes")
    return Tensor([left.shape[0] + right.shape[0], *left.shape[1:]], left.pixels + right.pixels)
""",
    "src/comfy/utils.py": b"""
from torch import Tensor
def common_upscale(image, width, height, method, crop):
    assert (method, crop) == ("bilinear", "center")
    batch, channels, _, _ = image.shape
    assert all(len(p) == channels for p in image.pixels)
    return Tensor([batch, channels, height, width], image.pixels)
""",
}

_R, _G, _B = [1, 0, 0], [0, 1, 0], [0, 0, 1]
_RA, _GA, _BA = [*_R, 0.3], [*_G, 0.6], [*_B, 0.1]
_BATCH_ROWS = {
    "public": [
        ([[1, 2, 3, _RA], [1, 2, 3, _G]], [[2, 2, 3, 3], [_R, _G]]),
        ([[1, 4, 2, _B], [1, 4, 2, _GA]], [[2, 4, 2, 3], [_B, _G]]),
        ([[1, 2, 4, _R], [2, 3, 5, _B]], [[3, 2, 4, 3], [_R, _B, _B]]),
    ],
    "regression": [
        ([[2, 7, 5, _GA], [1, 2, 3, _B]], [[3, 7, 5, 3], [_G, _G, _B]]),
        ([[1, 3, 7, _G], [2, 4, 2, _RA]], [[3, 3, 7, 3], [_G, _R, _R]]),
        ([[1, 1, 1, _RA], [1, 1, 1, _BA]], [[2, 1, 1, 4], [_RA, _BA]]),
        ([[1, 4, 8, _B], [1, 4, 8, _R]], [[2, 4, 8, 3], [_B, _R]]),
    ],
    "independent": [
        ([[2, 4, 3, _RA], [2, 1, 1, _B]], [[4, 4, 3, 3], [_R, _R, _B, _B]]),
        ([[1, 5, 7, _G], [1, 7, 5, _BA]], [[2, 5, 7, 3], [_G, _B]]),
        ([[1, 9, 4, _BA], [2, 4, 6, _GA]], [[3, 9, 4, 4], [_BA, _GA, _GA]]),
        ([[1, 3, 2, [0.8]], [1, 3, 2, _R]], [[2, 3, 2, 1], [[0.8], [1]]]),
        ([[1, 4, 4, _B], [1, 4, 4, [0.2]]], [[2, 4, 4, 1], [[0], [0.2]]]),
    ],
}


def cohort():
    return (
        HistoryCase(
            "T01", 10567,
            Revision("6d6a18b0b730351416556eeb0990ab219ffec189", "af1ffb4753abad5fca8c69b19654fb2108aa8c4b"),
            Revision("88df172790b8ed7b2e6ea7c0f0bd63ca3553921b", "b627f588592d1b42dc3aad5641bcf86518a21e5d"),
            "The execution cache collides on binary inputs and lists of the same integer byte values. "
            "Byte strings must remain distinct from lists even inside collections. Keep existing "
            "mapping and sequence cache key behavior. Observations compare two cache keys for equality.",
            "src/comfy_execution/caching.py",
            ("comfy_execution/graph_utils.py", "comfy_execution/validation.py",
             "comfy_execution/graph.py", "comfy_execution/progress.py"),
            None, COMFY, "to_hashable", _CACHE, _CACHE_STUBS, _CACHE_ROWS,
        ),
        HistoryCase(
            "T02", 13615,
            Revision("f6d5068ac0163e7f626c9cec2e7c663cf6fa64a8", "a66c344456f51d46404190aad12e07970e00e3fd"),
            Revision("b5bb83c964519b7574ce9229b2314e04c17592c0", "77ef75d5995b495daa36eda760bb186b8868b338"),
            "Alpha channel alignment before image blending corrupts RGBA destinations paired with RGB "
            "sources. Keep the destination intact. The aligned source should have opaque alpha when "
            "missing and drop extra alpha for an RGB destination. Preserve matching channels.",
            "src/node_helpers.py",
            ("comfy_extras/nodes_morphology.py", "comfy_extras/nodes_image_compare.py",
             "comfy_extras/nodes_canny.py", "comfy_extras/nodes_images.py"),
            None, COMFY, "image_alpha_fix", _ALPHA, _ALPHA_STUBS, _ALPHA_ROWS,
        ),
        HistoryCase(
            "T03", 11237,
            Revision("f668c2e3c99df40561b416cf62b0fd9eec96007a", "ac8c250478d23225f2381ee848f383d64d7fe37b"),
            Revision("36357bbcc3c515e37a742457a2b2ab4b7ccc17a8", "8ab3e6e1f48130807c8a9cfce3037842c4d13d1e"),
            "Converting legacy dictionary results to node outputs raises TypeError for ordinary values. "
            "Preserve each result in order and keep the UI and expansion metadata. "
            "Missing or empty results should yield no values. Preserve execution blockers.",
            "src/comfy_api/latest/_io.py",
            ("comfy_api/latest/_resources.py", "comfy_execution/validation.py",
             "comfy_execution/graph_utils.py", "comfy_execution/graph.py"),
            None, COMFY, "NodeOutput.from_dict", _OUTPUT, _OUTPUT_STUBS, _OUTPUT_ROWS,
        ),
        HistoryCase(
            "T04", 10815,
            Revision("87b0359392219841c2214e1eb06678840cae470e", "b6112bdedd8ac143992d4e90ff603f0c74d4a1be"),
            Revision("f5e66d5e47271253edad5c4eddd817b0d6a23340", "4f1e79cd22653b661dbe6fb449f17bfc31e6aa63"),
            "Combining two sets of images fails if channel counts differ. Keep only the leading "
            "channels common to both sets, in the original order. Preserve all channels when "
            "both counts match and continue resizing the second set to the first image size.",
            "src/nodes.py",
            ("comfy_extras/nodes_morphology.py", "comfy_extras/nodes_images.py",
             "comfy_extras/nodes_canny.py", "comfy_extras/nodes_latent.py"),
            None, COMFY, "ImageBatch.batch", _BATCH, _BATCH_STUBS, _BATCH_ROWS,
        ),
    )
