"""Authored regressions for three historical ComfyUI modules.

Import entire modules only in an offline test container. Small stand-ins cover image
slicing, temporal data and 1-D sigma comparisons. No GPU or actual media processing.
Expected observations are computed on the host and excluded from the fixtures.
"""

from aetheros.testing.backend import DockerTestBackend
from . import admit_runner as runner
from .admit_catalog import PYTEST_IMAGE
from .snapshot import digest

TARGET = {"P1": "src/comfy_extras/nodes_images.py",
          "P2": "src/comfy_extras/nodes_lt.py",
          "P3": "src/comfy/context_windows.py"}
COMMON = {"src/comfy/__init__.py": b"", "src/comfy_extras/__init__.py": b"",
          "src/comfy/model_management.py": b"", "src/comfy/utils.py": b"",
          "src/nodes.py": b"MAX_RESOLUTION = 16384\n", "src/numpy.py": b"ndarray = list\n"}

STUBS = {
    "P1": {
        "src/torch.py": b"",
        "src/folder_paths.py": b"",
        "src/server.py": b"PromptServer = None\n",
        "src/typing_extensions.py": b"def override(fn): return fn\n",
        "src/comfy_api/__init__.py": b"",
        "src/comfy_api/latest.py": b"""
class IO:
    class SVG:
        Type = object
    ComfyNode = object
    @staticmethod
    def NodeOutput(*data):
        return data
ComfyExtension = UI = object
""",
    },
    "P2": {
        "src/av.py": b"",
        "src/comfy/model_sampling.py": b"",
        "src/comfy/ldm/__init__.py": b"",
        "src/comfy/ldm/lightricks/__init__.py": b"",
        "src/comfy/ldm/lightricks/symmetric_patchifier.py": b"""
def SymmetricPatchifier(size): return size
latent_to_pixel_coords = None
""",
        "src/node_helpers.py": b"""
def conditioning_set_values(data, extra):
    return [[text, dict(info, **extra)] for text, info in data]
""",
        "src/torch.py": b"""
from types import SimpleNamespace
float32 = float

class Tensor:
    device = 'cpu'
    def __init__(self, frames):
        self.frames = list(frames)
        self.shape = (1, 1, len(self.frames), 1, 1)
    def clone(self):
        return Tensor(self.frames)
    def __getitem__(self, indices):
        if indices[:2] != (slice(None), slice(None)):
            raise IndexError
        return Tensor(self.frames[indices[2]])

def ones(shape, dtype, device):
    return Tensor([1] * shape[2])

def unique(values):
    return SimpleNamespace(shape=(len(set(values)),))
""",
    },
    "P3": {
        "src/comfy/patcher_extension.py": b"",
        "src/torch.py": b"""
class Match(int):
    def item(self):
        return int(self)

def isclose(values, x, rtol):
    return [abs(v - x) <= 1e-8 + rtol * abs(x) for v in values]

def nonzero(mask):
    return [Match(i) for i, flag in enumerate(mask) if flag]

def numel(values):
    return len(values)
""",
    },
}

GRID = """
from comfy_extras.nodes_images import SplitImageToTileList as Split

class Image:
    def __init__(self, w, h):
        self.shape = (1, h, w, 3)
    def __getitem__(self, index):
        batch, y, x, channels = index
        return [x.start, y.start, x.stop, y.stop]

observations = []
for w, h, tw, th, overlap in cases:
    try:
        if independent:
            tiles, = Split.execute(Image(w, h), tw, th, overlap)
        else:
            tiles = Split.get_grid_coords(w, h, tw, th, overlap)
        observations.append(tiles)
    except Exception as exc:
        observations.append(type(exc).__name__)
"""


def _grid(independent):
    # Explicit starts keep the oracle separate from the implementation's stride formula.
    examples = [
        ((128, 96, 64, 64, 0), [0, 64], [0, 32]),
        ((80, 40, 128, 64, 32), [0], [0]),
        ((256, 128, 256, 64, 64), [0], [0, 16, 32, 48, 64]),
        ((128, 256, 64, 256, 256), [0, 16, 32, 48, 64], [0]),
        ((128, 320, 64, 256, 256), [0, 16, 32, 48, 64], [0, 64]),
        ((160, 160, 128, 96, 16), [0, 32], [0, 64]),
    ]
    if independent:
        examples = [
            ((96, 161, 96, 64, 60), [0], [0, 16, 32, 48, 64, 80, 96, 97]),
            ((96, 223, 64, 128, 105), [0, 16, 32], [0, 32, 64, 95]),
            ((93, 181, 80, 70, 80), [0, 13], [0, 18, 36, 54, 72, 90, 108, 111]),
            ((73, 116, 128, 66, 70), [0], [0, 16, 32, 48, 50]),
            ((150, 157, 96, 64, 8), [0, 54], [0, 56, 93]),
            ((90, 122, 80, 80, 80), [0, 10], [0, 20, 40, 42]),
            ((64, 70, 128, 128, 200), [0], [0]),
        ]
    for dims, xs, ys in examples:
        w, h, tw, th, _ = dims
        yield dims, [[x, y, min(w, x+tw), min(h, y+th)] for y in ys for x in xs]


CROP = """
from comfy_extras.nodes_lt import LTXVCropGuides
from torch import Tensor

class Keys(list):
    def __getitem__(self, pair):
        assert pair == (slice(None), 0)
        return list(self)

observations = []
for n, ids, mask in cases:
    try:
        positive = [['p', {'tag': 3}]]
        negative = [['n', {'tag': 4}]]
        if ids is not None:
            for c in (positive, negative):
                c[0][1]['keyframe_idxs'] = Keys(ids)
        latent = {'samples': Tensor(range(n))}
        if mask is not None:
            latent['noise_mask'] = Tensor(mask)
        pos, neg, result = LTXVCropGuides().crop(positive, negative, latent)
        row = [result['samples'].frames, result['noise_mask'].frames]
        if independent:
            row.extend([pos, neg, latent['samples'].frames])
        observations.append(row)
    except Exception as exc:
        observations.append(type(exc).__name__)
"""


def _crop(independent):
    examples = [(4, None, [0, 1, 1, 0], 4), (3, [], None, 3), (4, [5], [0, 0, 1, 1], 3),
                (5, [1, 4], None, 3), (2, [0, 1], None, 0)]
    if independent:
        examples = [(1, None, None, 1), (5, [], [1, 0, 1, 0, 1], 5),
                    (7, None, [1, 2, 3, 4, 5, 6, 7], 7), (3, [1, 1], None, 2),
                    (5, [1, 1, 3], [1, 1, 0, 0, 0], 3), (0, None, [], 0)]
    for n, ids, mask, keep in examples:
        result = [list(range(keep)), ([1]*n if mask is None else mask)[:keep]]
        if independent:
            extra = {} if ids is None else {"keyframe_idxs": None if ids else []}
            result.extend([[["p", dict(tag=3, **extra)]], [["n", dict(tag=4, **extra)]],
                           list(range(n))])
        yield (n, ids, mask), result


STEPS = """
from comfy.context_windows import IndexListContextHandler

observations = []
for sigmas, timesteps in cases:
    try:
        handler = IndexListContextHandler(None, None)
        options = {'transformer_options': {'sample_sigmas': sigmas}}
        states = []
        for t in timesteps:
            result = handler.set_step([t], options)
            states.append([handler._step, result] if independent else handler._step)
        observations.append(states)
    except Exception as exc:
        observations.append(type(exc).__name__)
"""


def _steps(independent):
    examples = [
        ([9, 6, 3], [6, 5, 3], [1, 1, 2]),
        ([9, 6, 3], [9, 3], [0, 2]),
        ([7, 5, 2], [5, 4, 3], [1, 1, 1]),
        ([2, 1], [1, 2], [1, 0]),
        ([3, 2], [2.5], [0]),
    ]
    if independent:
        examples = [
            ([10, 5, 5, 0], [5, 4, 0], [1, 1, 3]),
            ([2, 1], [1.00005, 1.001, 2.001, 2], [1, 1, 1, 0]),
            ([4, 3, 2], [2, 3.01, 3, 4.01, 4], [2, 2, 1, 1, 0]),
            ([5, 0], [1e-9, 1e-6, 5], [1, 1, 0]),
            ([10, 6, 2], [2, 2, 6, 10], [2, 2, 1, 0]),
            ([1], [1, 0.5, 0.25], [0, 0, 0]),
            ([4, 2, 2, 0], [2.0001, 0, 2], [1, 3, 1]),
        ]
    for schedule, times, states in examples:
        yield (schedule, times), [[s, None] for s in states] if independent else states


SUITES = {"P1": (GRID, _grid), "P2": (CROP, _crop), "P3": (STEPS, _steps)}


def _run(key, module, independent):
    driver, examples = SUITES[key]
    inputs, expected = zip(*examples(independent), strict=True)
    code = (f"independent = {independent}\ncases = {inputs!r}\n" + driver).encode()
    files = {**runner.envelope(()), **COMMON, **STUBS[key], TARGET[key]: module, "independent.py": code}
    data, receipt = runner.execute(PYTEST_IMAGE, files, TARGET[key])
    return dict(receipt, suite="independent" if independent else "regression",
                backend_digest=DockerTestBackend(PYTEST_IMAGE).digest,
                collection_sha256=runner.fingerprint([digest(code), expected]),
                **runner.grade_independent(data, expected))


def assess(key, module, native):
    if (key not in TARGET or native is not None or type(module) is not bytes
            or not 0 < len(module) <= 512 * 1024):
        raise ValueError("unapproved numeric holdout input")
    return [_run(key, module, False), _run(key, module, True)]
