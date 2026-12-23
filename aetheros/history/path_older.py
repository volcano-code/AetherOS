"""Three independent historical ComfyUI tasks in modules unseen in the original ten.

The runner imports each unmodified module from the checked-out virtual source
path. External numeric dependencies have narrow in-memory substitutes. The
shape task tests the intermediate grid and resampling dimensions, not pixels.
"""
from .holdout_v4 import COMFY
from .repository import Revision
from .ten_support import HistoryCase


_BETA = """
from types import SimpleNamespace
from comfy.samplers import beta_scheduler

def call(x):
    levels, steps, a, b = x
    result = beta_scheduler(SimpleNamespace(sigmas=levels.copy()), steps, a, b)
    return list(result)
"""

# Selected quantiles have exact closed forms: the uniform distribution,
# Beta(2,1), and Beta(1,2). No lookup of answers or precomputed timesteps.
_BETA_STUBS = {
    **{f"src/comfy/{p}.py": b"" for p in (
        "__init__", "sampler_helpers", "model_management", "extra_samplers/__init__",
        "extra_samplers/uni_pc", "k_diffusion/__init__", "k_diffusion/sampling")},
    "src/torch.py": b"""
class FloatTensor(list):
    def __init__(self, data):
        super().__init__(map(float, data))
""",
    "src/numpy.py": b"""
class Vector(list):
    def __rsub__(self, k):
        return Vector(k-v for v in self)
    def __mul__(self, k):
        return Vector(v*k for v in self)
    __rmul__ = __mul__
    def tolist(self):
        return list(self)

def linspace(start, stop, n, endpoint=True):
    denominator = max(1, n-int(endpoint))
    return Vector(start + i*(stop-start)/denominator for i in range(n))

def rint(v):
    return Vector(round(x, 0) for x in v)
""",
    "src/scipy/__init__.py": b"",
    "src/scipy/stats.py": b"""
from math import sqrt
from numpy import Vector

class beta:
    @staticmethod
    def ppf(u, a, b):
        if (a, b) == (1, 1):
            return u
        if (a, b) == (2, 1):
            return Vector(sqrt(p) for p in u)
        if (a, b) == (1, 2):
            return Vector(1-sqrt(1-p) for p in u)
        raise ValueError("unsupported beta parameters")
""",
}

_BETA_CASES = {
    "public": [
        ([[1, 2, 3], 7, 1, 1], [3.0, 2.0, 1.0, 0.0]),
        ([[1, 2, 3, 4, 5], 3, 1, 1], [5.0, 4.0, 2.0, 0.0]),
        ([[10, 20], 4, 2, 1], [20.0, 10.0, 0.0]),
    ],
    "regression": [
        ([[1, 1, 2, 4], 7, 1, 1], [4.0, 2.0, 1.0, 1.0, 0.0]),
        ([[0.25, 0.5, 1.0, 2.0], 2, 1, 1], [2.0, 1.0, 0.0]),
        ([[1, 2, 4, 8, 16], 1, 1, 2], [16.0, 0.0]),
        ([[1, 2, 3], 8, 1, 2], [3.0, 2.0, 1.0, 0.0]),
        ([[0.5, 1.0, 1.5, 2.0, 2.5], 9, 2, 1], [2.5, 2.0, 1.5, 1.0, 0.0]),
    ],
    "independent": [
        ([[1], 4, 1, 1], [1.0, 0.0]),
        ([[3, 5, 7, 9, 11], 7, 1, 1], [11.0, 9.0, 7.0, 5.0, 0.0]),
        ([[3, 5, 7, 9, 11], 4, 1, 1], [11.0, 9.0, 7.0, 5.0, 0.0]),
        ([[2, 3, 7], 6, 1, 2], [7.0, 3.0, 2.0, 0.0]),
        ([[1, 2, 4, 8], 5, 2, 1], [8.0, 4.0, 2.0, 0.0]),
        ([[2, 2, 5, 6, 9], 12, 1, 1], [9.0, 6.0, 5.0, 2.0, 2.0, 0.0]),
        ([[1, 3], 1, 1, 1], [3.0, 0.0]),
    ],
}


_MODEL = """
from comfy.supported_models_base import BASE
from comfy.latent_formats import LatentFormat

def call(x):
    class Model(BASE):
        sampling_settings = x.get('defaults', {}).copy()
        unet_extra_config = x.get('extra', {}).copy()

    supplied = x.get('config', {}).copy()
    first = Model(supplied)
    assert isinstance(first.latent_format, LatentFormat)
    first.sampling_settings.update(x.get('change', {}))
    first.unet_config.update(x.get('override', {}))
    second = Model(supplied)
    assert isinstance(second.latent_format, LatentFormat)
    return [supplied, Model.sampling_settings,
            first.unet_config, first.sampling_settings,
            second.unet_config, second.sampling_settings]
"""
_MODEL_STUBS = {
    "src/comfy/__init__.py": b"",
    "src/comfy/model_base.py": b"",
    "src/comfy/utils.py": b"",
    "src/comfy/latent_formats.py": b"class LatentFormat: pass\n",
    "src/torch.py": b"float16 = bfloat16 = float32 = None\n",
}


def _model_case(**data):
    config, defaults = data.get("config", {}), data.get("defaults", {})
    merged = {**config, **data.get("extra", {})}
    return data, [config, defaults, {**merged, **data.get("override", {})},
                  {**defaults, **data.get("change", {})}, merged, defaults]


_MODEL_CASES = {
    "public": [
        _model_case(config={"width": 64}, extra={"heads": 4}),
        _model_case(defaults={"scale": 1}, change={"scale": 3}),
        _model_case(config={"layers": 8}),
    ],
    "regression": [
        _model_case(),
        _model_case(defaults={"strength": 0}, change={"eta": 4}, extra={"width": 32}),
        _model_case(config={"heads": 2}, extra={"heads": 8}),
        _model_case(config={"type": "fast"}, override={"type": "slow"}),
        _model_case(config={"layout": "wide"}, defaults={"bias": None}),
    ],
    "independent": [
        _model_case(config={"size": 0}, extra={"channels": 6}, override={"size": 8},
                    defaults={"scale": 0.3}, change={"scale": 0.9, "bias": True}),
        _model_case(config={"layers": 12}, override={"heads": 4}),
        _model_case(defaults={"channels": 8}, change={"channels": 0}),
        _model_case(config={"mode": "text"}, defaults={"mode": "image"}, extra={"mode": "video"}),
        _model_case(config={"layers": 4}, defaults={"schedule": "linear"}),
        _model_case(extra={"key": 1}, override={"key": 2}, change={"factor": 1}),
        _model_case(config={"kind": "A"}, defaults={"flag": False, "steps": 0}),
    ],
}

# The real map constructor computes a per-image attention grid. Use
# metadata-only tensors through the reshape and observe the 2D grid handed
# to interpolation. Isolate the subsequent Gaussian filter from this check.
_GRID = """
from unittest.mock import patch
from comfy_extras import nodes_sag
from torch.nn import functional as F

class Latent(float):
    def __new__(cls, count, height, width):
        self = float.__new__(cls, 1.0)
        self.shape = count, 4, height, width
        return self

class Attention:
    dtype = 'float32'
    def __init__(self, count, area):
        self.shape = count * 2, area, area
        self.count = count
        self.area = area
    def reshape(self, *shape):
        if len(shape) == 4:
            assert shape[0] == self.count and shape[-2:] == (self.area, self.area)
            return self
        b, h, w = shape
        if b != self.count or h*w != self.area:
            raise ValueError("invalid attention reshape")
        self.shape = shape
        return self
    def mean(self, dim, keepdim=False):
        assert dim == 1 and not keepdim
        return self
    def sum(self, dim, keepdim=False):
        assert dim == 1 and not keepdim
        return self
    def __gt__(self, value):
        return self
    def unsqueeze(self, dim):
        assert dim == 1
        b, h, w = self.shape
        self.shape = b, 1, h, w
        return self
    def type(self, value):
        return self

def call(x):
    count, height, width, area = x
    grids = []
    def interpolate(mask, size):
        assert tuple(size) == (height, width) and mask.shape[:2] == (count, 1)
        grids.append(mask.shape[-2:])
        return 1.0
    with patch.object(F, "interpolate", interpolate, create=True), \\
            patch.object(nodes_sag, "gaussian_blur_2d", return_value=3.0) as blur:
        out = nodes_sag.create_blur_map(Latent(count, height, width), Attention(count, area))
    assert out == 3.0 and blur.call_count == len(grids) == 1
    return grids[0]
"""

_GRID_STUBS = {
    **{f"src/{name}.py": b"" for name in (
        "comfy_extras/__init__", "comfy/__init__", "comfy/samplers",
        "comfy/ldm/__init__", "comfy/ldm/modules/__init__",
        "torch/nn/__init__", "torch/nn/functional")},
    "src/torch/__init__.py": b"einsum = None\n",
    "src/einops.py": b"rearrange = repeat = None\n",
    "src/comfy/ldm/modules/attention.py": b"optimized_attention = _ATTN_PRECISION = None\n",
}
_GRID_CASES = {
    "public": [
        ([1, 18, 30, 12], [3, 4]),
        ([2, 16, 24, 24], [4, 6]),
        ([1, 5, 10, 6], [2, 3]),
    ],
    "regression": [
        ([1, 33, 43, 9], [3, 3]),
        ([3, 22, 33, 15], [3, 5]),
        ([1, 24, 32, 12], [3, 4]),
        ([2, 16, 16, 64], [8, 8]),
        ([1, 5, 25, 14], [2, 7]),
    ],
    "independent": [
        ([2, 36, 9, 10], [5, 2]),
        ([3, 44, 26, 24], [6, 4]),
        ([2, 25, 34, 6], [2, 3]),
        ([1, 48, 16, 3], [3, 1]),
        ([1, 6, 9, 54], [6, 9]),
        ([4, 8, 8, 1], [1, 1]),
        ([1, 13, 5, 8], [4, 2]),
    ],
}


def cohort():
    return (
        HistoryCase(
            "U05", None,
            Revision("0075c6d0968fd0a8ee8426f6cadbd40d287f15a0",
                     "3fe937d1ea40ed204802c49c34cf5ecdebc29d4b"),
            Revision("f82314fcfcc4d83b307f30f06e77db44e95686cf",
                     "70a486b90a21722206b87855915ff871c93954d0"),
            "The beta noise scheduler repeats sigmas when neighboring quantiles round to the "
            "same timestep. Emit each such timestep once in order. Preserve separate timesteps "
            "even if their sigma values coincide. Keep the final zero and the float output.",
            "src/comfy/samplers.py",
            ("comfy/sample.py", "comfy/clip_vision.py", "comfy_extras/nodes_latent.py",
             "comfy_extras/nodes_advanced_samplers.py"),
            None, COMFY, "beta_scheduler", _BETA, _BETA_STUBS, _BETA_CASES,
        ),
        HistoryCase(
            "U06", None,
            Revision("4201181b35402e0a992b861f8d2f0e0b267f52fa",
                     "cea58f26472a966bb47679c321bc33e34ab6b950"),
            Revision("831511a1eecbe271e302f2f2053f285f00614180",
                     "e0a41ed43696e3616a60f61ce69227b98f13b724"),
            "Initializing a base model leaks sampling settings to later models and mutates "
            "the caller's UNet configuration. Each model needs independent top-level settings "
            "and configuration, preserving class defaults, extra overrides and latent format. "
            "Observations show caller, defaults, then each model's config and sampling settings.",
            "src/comfy/supported_models_base.py",
            ("comfy/sample.py", "comfy/latent_formats.py", "comfy_extras/nodes_model_downscale.py",
             "comfy_extras/nodes_model_merging.py"),
            None, COMFY, "BASE.__init__", _MODEL, _MODEL_STUBS, _MODEL_CASES,
        ),
        HistoryCase(
            "U07", None,
            Revision("6a7bc35db845179a26e62534f3d4b789151e52fe",
                     "03b9df93e12b1204cec7ef716ac9b6d4fa0630e3"),
            Revision("2c80d9acb9a542fef843954370390369093b6ac4",
                     "5d9a023b54c2a37328c9dad5bb00a2d2c04c8d53"),
            "Self-attention guidance fails to reshape its blur mask for some latent resolutions. "
            "Downsampling uses powers of two. Recover the attention grid by rounding the "
            "estimated scale upward to a power of two before rounding spatial sizes up. "
            "Inputs give batch, height, width and attention area. Return the grid dimensions "
            "to the resampler and keep the full-size blurred output.",
            "src/comfy_extras/nodes_sag.py",
            ("comfy_extras/nodes_freelunch.py", "comfy_extras/nodes_hypertile.py",
             "comfy_extras/nodes_model_downscale.py", "comfy_extras/nodes_clip_sdxl.py"),
            None, COMFY, "create_blur_map", _GRID, _GRID_STUBS, _GRID_CASES,
        ),
    )
