"""Four additional disjoint ComfyUI defects. Import the pinned modules intact.

Stand-ins model device policy, tokenizer rows, platform MIME defaults and shader
preview records. No neural inference, renderer or web server is involved.
"""
from .holdout_v4 import COMFY
from .repository import Revision
from .ten_support import HistoryCase


_ESTIMATE = """
from comfy.text_encoders.ace15 import ACE15TEModel

def call(x):
    encoder = ACE15TEModel.__new__(ACE15TEModel)
    encoder.constant = 0.4375
    try:
        n = encoder.memory_estimation_function(x["tokens"], device=x["device"])
    except KeyError as exc:
        return "missing " + str(exc.args[0])
    assert type(n) in (int, float) and int(n) == n
    return int(n)
"""
_ESTIMATE_STUBS = {
    "src/comfy/__init__.py": b"from . import model_management\n",
    "src/comfy/model_management.py": b"def should_use_bf16(device): return device == 'bf16'\n",
    "src/comfy/text_encoders/__init__.py": b"",
    "src/comfy/text_encoders/anima.py": b"Qwen3Tokenizer = object\n",
    "src/comfy/text_encoders/llama.py": b"",
    "src/comfy/sd1_clip.py": b"SD1Tokenizer = SDClipModel = object\n",
    "src/comfy/utils.py": b"",
    "src/torch.py": b"class nn:\n    Module = object\n",
    "src/yaml.py": b"",
}
_ESTIMATE_ROWS = {
    "public": [
        ({"tokens": {"lm_prompt": [[1, 2]]}, "device": "cpu"}, 917504),
        ({"tokens": {"lm_metadata": {}}, "device": "cpu"}, 0),
        ({"tokens": {"lm_metadata": {"min_tokens": 1}, "lm_prompt": [[2]]}, "device": "bf16"}, 458752),
    ],
    "regression": [
        ({"tokens": {}, "device": "cpu"}, 0),
        ({"tokens": {"lm_prompt": [[8], [], [1, 2]]}, "device": "bf16"}, 688128),
        ({"tokens": {"lm_metadata": {"min_tokens": 2}}, "device": "cpu"}, 917504),
        ({"tokens": {"lm_prompt": [[4, 5]], "lm_metadata": {"min_tokens": 0}}, "device": "cpu"}, 917504),
    ],
    "independent": [
        ({"tokens": {"lm_metadata": {"other": 9}, "lm_prompt": [[3], [7, 8]]}, "device": "cpu"}, 1376256),
        ({"tokens": {"lm_prompt": [[], [8, 4, 2, 5]]}, "device": "bf16"}, 917504),
        ({"tokens": {"lm_metadata": {"min_tokens": 5}}, "device": "bf16"}, 1146880),
        ({"tokens": {"lm_metadata": {"min_tokens": 4}, "lm_prompt": [[1], [4, 9]]}, "device": "cpu"}, 3211264),
        ({"tokens": {"lm_metadata": {}, "lm_prompt": [[2, 3]]}, "device": "bf16"}, 458752),
    ],
}


_TOKENIZE = """
from comfy.text_encoders.anima import AnimaTokenizer

class Encoder:
    def __init__(self, batches):
        self.batches = batches
    def tokenize_with_weights(self, text, return_word_ids=False, **kwargs):
        assert text == "sample" and kwargs == {"mode": "test"}
        n = 3 if return_word_ids else 2
        return [[tuple(row[:n]) for row in batch] for batch in self.batches]

def rows(batches):
    for batch in batches:
        for row in batch:
            assert len(row) in (2, 3) and type(row[1]) in (int, float)
    return [[[row[0], float(row[1]), *row[2:]] for row in batch] for batch in batches]

def call(x):
    tokenizer = AnimaTokenizer.__new__(AnimaTokenizer)
    tokenizer.qwen3_06b = Encoder(x["input"])
    tokenizer.t5xxl = Encoder([[(9, 0.25, 5)]])
    try:
        result = tokenizer.tokenize_with_weights("sample", x["word_ids"], mode="test")
    except ValueError as exc:
        return str(exc)
    assert set(result) == {"qwen3_06b", "t5xxl"}
    return {k: rows(v) for k, v in result.items()}
"""
_TOKENIZE_STUBS = {
    "src/comfy/__init__.py": b"",
    "src/comfy/sd1_clip.py": b"SDTokenizer = SDClipModel = SD1ClipModel = object\n",
    "src/comfy/text_encoders/__init__.py": b"",
    "src/comfy/text_encoders/llama.py": b"",
    "src/transformers.py": b"Qwen2Tokenizer = T5TokenizerFast = object\n",
    "src/torch.py": b"",
}


def _tokens(with_ids, batches, expected):
    return ({"word_ids": with_ids, "input": batches},
            {"qwen3_06b": expected, "t5xxl": [[[9, 0.25, 5] if with_ids else [9, 0.25]]]})


_TOKEN_ROWS = {
    "public": [
        _tokens(False, [[[12, 0.5]]], [[[12, 1.0]]]),
        _tokens(True, [[[17, 0.4, 8]]], [[[17, 1.0, 8]]]),
        _tokens(False, [[[1, 0.7], [2, 1.5]]], [[[1, 1.0], [2, 1.0]]]),
    ],
    "regression": [
        _tokens(False, [[], [[5, 2.0]]], [[], [[5, 1.0]]]),
        _tokens(False, [[[3, 0.0]], [[6, 0.3]]], [[[3, 1.0]], [[6, 1.0]]]),
        _tokens(True, [[[7, 0.7, 3], [1, 1.4, 4]]], [[[7, 1.0, 3], [1, 1.0, 4]]]),
        _tokens(False, [[]], [[]]),
    ],
    "independent": [
        _tokens(False, [[[0, -0.1], [0, 0.5]], []], [[[0, 1.0], [0, 1.0]], []]),
        _tokens(True, [[], [[4, 0.0, 0]]], [[], [[4, 1.0, 0]]]),
        _tokens(True, [[[3, 4.2, 1]], [[9, -1.0, 2]]], [[[3, 1.0, 1]], [[9, 1.0, 2]]]),
        _tokens(False, [[[521, 0.1]]], [[[521, 1.0]]]),
        _tokens(False, [], []),
    ],
}


_MIME = """
from utils import mime_types

class Database:
    def __init__(self, initial):
        self.types_map = dict(initial)
        self.starts = 0
    def init(self):
        self.starts += 1
    def add_type(self, type, ext, strict=True):
        assert strict
        self.types_map[ext] = type

def call(x):
    db = Database(x["defaults"])
    mime_types.mimetypes = db
    mime_types._initialized = False
    for _ in range(x["calls"]):
        mime_types.init_mime_types()
    suffix = "." + x["filename"].rsplit(".", 1)[1].lower()
    return [db.types_map.get(suffix), db.starts]
"""


def _mime(name, expected, defaults=None, calls=1):
    return ({"filename": name, "defaults": defaults or {}, "calls": calls}, [expected, 1])


_MIME_ROWS = {
    "public": [
        _mime("drawing.svg", "image/svg+xml"),
        _mime("thumbnail.webp", "image/webp"),
        _mime("index.js", "application/javascript; charset=utf-8", calls=2),
    ],
    "regression": [
        _mime("a.SVG", "image/svg+xml", {".svg": "text/plain"}),
        _mime("a.b.svg", "image/svg+xml", calls=3),
        _mime("params.yml", "application/yaml"),
        _mime("metadata.unknown", None),
    ],
    "independent": [
        _mime("vector.SvG", "image/svg+xml", {".svg": "application/xml"}, 2),
        _mime("out/设计.svg", "image/svg+xml", {".png": "image/png"}),
        _mime("weights.safetensors", "application/safetensors", calls=2),
        _mime("model.gguf", "application/gguf"),
        _mime("keep.custom", "image/custom", {".custom": "image/custom"}, 3),
        _mime("diagram.svgx", None),
    ],
}


_PREVIEW = """
from comfy_extras.nodes_glsl import GLSLShader
from torch import Tensor

def call(x):
    tensors = [Tensor([[i, w, h, c]] * count) for i, (count, w, h, c) in enumerate(x)]
    output = Tensor([[9, 3, 2, 4]])
    try:
        result = GLSLShader._build_ui_output(tensors, output)
    except RuntimeError as exc:
        return str(exc)
    return result
"""

_PREVIEW_STUBS = {
    "src/glfw.py": b"",
    "src/OpenGL/__init__.py": b"",
    "src/nodes.py": b"",
    "src/numpy.py": b"ndarray = object\n",
    "src/utils/__init__.py": b"",
    "src/utils/install_util.py": b"get_missing_requirements_message = None\n",
    "src/typing_extensions.py": b"from typing import override\n",
    "src/comfy_extras/__init__.py": b"",
    "src/comfy_api/__init__.py": b"",
    "src/torch.py": b"""
class Tensor:
    def __init__(self, frames):
        self.frames = frames
        _, w, h, c = frames[0]
        self.shape = (len(frames), h, w, c)

def cat(tensors, dim=0):
    assert dim == 0
    if any(t.shape[1:] != tensors[0].shape[1:] for t in tensors):
        raise RuntimeError("Sizes of tensors must match except in dimension 0")
    return Tensor([frame for t in tensors for frame in t.frames])
""",
    "src/comfy_api/latest.py": b"""
ComfyExtension = object

class io:
    ComfyNode = Schema = NodeOutput = object
    class Autogrow:
        Type = dict
    class FolderType:
        temp = "temp"

class ui:
    class ImageSaveHelper:
        @staticmethod
        def save_images(images, filename_prefix, folder_type, cls, compress_level):
            assert folder_type == "temp" and cls is None and compress_level == 1
            assert filename_prefix == ("GLSLShader_output" if images.frames[0][0] == 9 else "GLSLShader_input")
            return images.frames.copy()
""",
}


def _preview(inputs, expected):
    return (inputs, {"input_images": expected, "images": [[9, 3, 2, 4]]})


_PREVIEW_ROWS = {
    "public": [
        _preview([[1, 8, 4, 3], [1, 4, 8, 3]], [[0, 8, 4, 3], [1, 4, 8, 3]]),
        _preview([[1, 6, 6, 3]], [[0, 6, 6, 3]]),
        _preview([[1, 4, 4, 3], [1, 4, 4, 4]], [[0, 4, 4, 3], [1, 4, 4, 4]]),
    ],
    "regression": [
        _preview([[1, 7, 1, 3], [1, 7, 2, 3]], [[0, 7, 1, 3], [1, 7, 2, 3]]),
        _preview([[2, 2, 3, 4]], [[0, 2, 3, 4], [0, 2, 3, 4]]),
        _preview([[2, 4, 2, 3], [1, 4, 2, 3]], [[0, 4, 2, 3], [0, 4, 2, 3], [1, 4, 2, 3]]),
        _preview([[1, 1, 1, 3], [2, 3, 1, 3]], [[0, 1, 1, 3], [1, 3, 1, 3], [1, 3, 1, 3]]),
    ],
    "independent": [
        _preview([[2, 1, 1, 4], [2, 1, 1, 3]], [[0, 1, 1, 4], [0, 1, 1, 4], [1, 1, 1, 3], [1, 1, 1, 3]]),
        _preview([[1, 6, 2, 3], [1, 6, 2, 3]], [[0, 6, 2, 3], [1, 6, 2, 3]]),
        _preview([[1, 5, 8, 3], [1, 5, 1, 4], [1, 5, 8, 3]], [[0, 5, 8, 3], [1, 5, 1, 4], [2, 5, 8, 3]]),
        _preview([[1, 3, 9, 4]], [[0, 3, 9, 4]]),
        _preview([[1, 96, 2, 3], [1, 32, 2, 3]], [[0, 96, 2, 3], [1, 32, 2, 3]]),
    ],
}


def cohort():
    return (
        HistoryCase(
            "U01", 12686,
            Revision("80d49441e5e255f8d91d2f335f930e74ba85cbe8", "95c6891395e39558075ede3e5f17b6eab54e308b"),
            Revision("95e1059661f7a1584b5f84a6ece72ed8d8992b73", "68c0f177bcc249265c3ddd34d52a0451eb801cb0"),
            "Exporting ACE 1.5 checkpoints fails during token memory estimation when language model "
            "metadata or its minimum token count is absent. These inputs have no extra token cost. "
            "Keep prompt lengths, configured minimums and the existing precision adjustment.",
            "src/comfy/text_encoders/ace15.py",
            ("comfy/text_encoders/flux.py", "comfy/text_encoders/pixart_t5.py",
             "comfy/text_encoders/ovis.py", "comfy/text_encoders/lt.py"),
            None, COMFY, "ACE15TEModel.memory_estimation_function", _ESTIMATE, _ESTIMATE_STUBS, _ESTIMATE_ROWS,
        ),
        HistoryCase(
            "U02", 12338,
            Revision("a831c19b703693f561e32780248514eeaa9e832e", "4adcaf3ee6d669dafd2b66c404cb0bbcccbc948b"),
            Revision("204e65b8dcb2db2014f40e1b4c8def3a00150cde", "e03647463f93e7c12a662921b4f1db2b70a01194"),
            "Anima tokenization fails without word IDs. The Qwen tokenizer returns pairs by default "
            "and triples with word IDs requested. Keep each token and any requested ID while forcing "
            "Qwen weights to one. Preserve batch boundaries and the T5 branch unchanged.",
            "src/comfy/text_encoders/anima.py",
            ("comfy/text_encoders/qwen_image.py", "comfy/text_encoders/hunyuan_image.py",
             "comfy/text_encoders/pixart_t5.py", "comfy/text_encoders/flux.py"),
            None, COMFY, "AnimaTokenizer.tokenize_with_weights", _TOKENIZE, _TOKENIZE_STUBS, _TOKEN_ROWS,
        ),
        HistoryCase(
            "U03", 13186,
            Revision("b1fdbeb9a71ca3b51e594ba457c1d5f001359c92", "1b73a9f31c3abce912584f1579978649dddb36d7"),
            Revision("225c52f6a4fb4e4591ee1fa648bbb8d4266b324a", "84f274d10aa662247c265ed2d3a273a3e924a8b5"),
            "SVG files have a missing or inconsistent MIME type across platforms. The startup "
            "MIME database must report image/svg+xml for .svg even when the system has a different "
            "default. Preserve other registrations and one-time initialization.",
            "src/utils/mime_types.py",
            ("utils/install_util.py", "app/frontend_management.py",
             "comfy_execution/validation.py", "comfy_execution/graph_utils.py"),
            None, COMFY, "init_mime_types", _MIME, {"src/utils/__init__.py": b""}, _MIME_ROWS,
        ),
        HistoryCase(
            "U04", 12673,
            Revision("35e9fce7756604050f07a05d090e697b81322c44", "087e00b184f885d0a1f0e7e0939de803747e2a58"),
            Revision("0a7f8e11b6f280b1b574f5dd642e0b46b8f0e045", "7d980657e59c98e6f5b6a514720937887ee03284"),
            "Client-side GLSL shader UI previews fail with inputs that differ in size or channel count. "
            "Keep every input frame at its original dimensions and in order, including batched inputs. "
            "Preserve the separate output preview and current temporary save options.",
            "src/comfy_extras/nodes_glsl.py",
            ("comfy_extras/nodes_canny.py", "comfy_extras/nodes_latent.py",
             "comfy_extras/nodes_morphology.py", "comfy_extras/nodes_image_compare.py"),
            None, COMFY, "GLSLShader._build_ui_output", _PREVIEW, _PREVIEW_STUBS, _PREVIEW_ROWS,
        ),
    )
