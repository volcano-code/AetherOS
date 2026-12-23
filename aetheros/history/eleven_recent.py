"""Pinned ComfyUI regressions. Import the full historical module in each isolated suite.

The fixtures record stream operations, encoder constructor arguments and byte sizes
without invoking a GPU or loading weights. Attribute discovery uses real Python classes.
"""
from .holdout_v4 import COMFY
from .repository import Revision
from .ten_support import HistoryCase


_PREFETCH = """
from types import SimpleNamespace
from comfy.model_prefetch import prefetch_queue_pop
from comfy_aimdo.model_vbar import unpinned

def call(x):
    unpinned.clear()
    waited = []
    stream = SimpleNamespace(wait_stream=waited.append) if x["stream"] else None
    modules = [SimpleNamespace(_v=i, _prefetch={"signature": tag})
               for i, tag in enumerate(x["signatures"])]
    consumed = (stream, (object(), modules))
    next_layers = [SimpleNamespace(_v=i) for i in range(x["next"])]
    following = SimpleNamespace(modules=lambda: next_layers) if next_layers else None
    queue = [consumed, following]
    try:
        prefetch_queue_pop(queue, "gpu", consumed[1][0])
    except AttributeError as error:
        return str(error)
    head, = queue
    if head is None:
        ready = []
    else:
        _, (obj, group) = head
        assert obj is following
        ready = [m._v for m in group]
    return dict(waits=waited, unpinned=unpinned, ready=ready,
                pending=[m._v for m in modules if hasattr(m, "_prefetch")])
"""
_PREFETCH_STUBS = {
    "src/comfy_aimdo/__init__.py": b"",
    "src/comfy_aimdo/model_vbar.py": b"unpinned = []\nvbar_unpin = unpinned.append\n",
    "src/comfy/__init__.py": b"",
    "src/comfy/model_management.py": (
        b"def current_stream(device): return device\n"
        b"def sync_stream(device, stream): pass\n"
    ),
    "src/comfy/ops.py": b"def cast_modules_with_vbar(*args): return None\n",
}


def _queue(stream, tags, n, waits, unpinned, ready):
    return (dict(stream=stream, signatures=tags, next=n),
            dict(waits=waits, unpinned=unpinned, ready=ready, pending=[]))


_QUEUE_ROWS = {
    "public": [
        _queue(False, [5], 0, [], [0], []),
        _queue(True, [7], 0, ["gpu"], [0], []),
        _queue(False, [], 1, [], [], [0]),
    ],
    "regression": [
        _queue(True, [], 0, ["gpu"], [], []),
        _queue(False, [None], 0, [], [], []),
        _queue(True, [None, 9], 1, ["gpu"], [1], [0]),
        _queue(False, [1, 2], 2, [], [0, 1], [0, 1]),
    ],
    "independent": [
        _queue(False, [], 0, [], [], []),
        _queue(False, [None, 4, None], 3, [], [1], [0, 1, 2]),
        _queue(True, [None, None], 0, ["gpu"], [], []),
        _queue(True, [8, None, 6], 2, ["gpu"], [0, 2], [0, 1]),
        _queue(False, [3, 9, 1], 1, [], [0, 1, 2], [0]),
    ],
}


_ENCODER = """
from comfy.text_encoders.ernie import te

def call(x):
    factory = te(x["configured"], x["metadata"])
    options = x["options"]
    model = factory(device="cpu", dtype=x["dtype"], model_options=options)
    assert model.device == "cpu" and model.name == "ministral3_3b"
    return [model.dtype, model.options, options]
"""
_ENCODER_STUBS = {
    "src/comfy/__init__.py": b"",
    "src/comfy/text_encoders/__init__.py": b"",
    "src/comfy/text_encoders/llama.py": b"",
    "src/comfy/text_encoders/flux.py": b"Mistral3Tokenizer = object\n",
    "src/comfy/sd1_clip.py": b"""
SD1Tokenizer = SDClipModel = object

class SD1ClipModel:
    def __init__(self, device, dtype, name, clip_model, model_options):
        self.device, self.dtype = device, dtype
        self.name, self.options = name, model_options
""",
}


def _encoder(configured, metadata, dtype, options, expected_dtype, expected_options):
    return (dict(configured=configured, metadata=metadata, dtype=dtype, options=options),
            [expected_dtype, expected_options, options.copy()])


_ENCODER_ROWS = {
    "public": [
        _encoder("fp16", None, "fp32", {}, "fp16", {}),
        _encoder(None, None, "bf16", {"cache": True}, "bf16", {"cache": True}),
        _encoder(None, {"bits": 8}, "fp32", {}, "fp32", {"quantization_metadata": {"bits": 8}}),
    ],
    "regression": [
        _encoder(None, None, None, {}, None, {}),
        _encoder("bf16", {"bits": 4}, None, {"cache": False}, "bf16",
                 {"cache": False, "quantization_metadata": {"bits": 4}}),
        _encoder(None, {}, "fp16", {}, "fp16", {"quantization_metadata": {}}),
        _encoder("fp16", None, "fp16", {"device": "cpu"}, "fp16", {"device": "cpu"}),
    ],
    "independent": [
        _encoder("fp32", None, None, {"a": 2}, "fp32", {"a": 2}),
        _encoder(None, {"bits": 4}, None, {"quantization_metadata": {"bits": 8}}, None,
                 {"quantization_metadata": {"bits": 4}}),
        _encoder(None, None, "fp32", {"quantization_metadata": {}}, "fp32",
                 {"quantization_metadata": {}}),
        _encoder("bf16", {}, "fp16", {"extra": 7}, "bf16", {"extra": 7, "quantization_metadata": {}}),
        _encoder(None, {"scale": 0.5}, "bf16", {"a": 1}, "bf16",
                 {"a": 1, "quantization_metadata": {"scale": 0.5}}),
    ],
}


_ATTRIBUTES = """
from comfy_api.internal.async_to_sync import AsyncToSyncConverter

types = {t.__name__: t for t in (int, bool, float, str, bytes, dict, tuple, list)}

def call(x):
    base = type("Base", (), {"__annotations__": x.get("base", {}), **dict.fromkeys(x.get("base", {}))})
    annotations = {name: types[cls] for name, cls in x.get("types", {}).items()}
    annotations.update(x.get("strings", {}))
    fields = dict.fromkeys(annotations)
    fields.update({name: types[cls] for name, cls in x.get("classes", {}).items()})
    api = type("Async", (base,), {"__annotations__": annotations, **fields})
    found = AsyncToSyncConverter._get_class_attributes(api)
    return [[name, cls.__name__] for name, cls in found]
"""
_ATTRIBUTE_ROWS = {
    "public": [
        ({"strings": {"count": "int"}}, [["count", "int"]]),
        ({"types": {"label": "str"}}, [["label", "str"]]),
        ({"classes": {"Items": "list"}, "strings": {"status": "bool"}},
         [["Items", "list"], ["status", "bool"]]),
    ],
    "regression": [
        ({"classes": {"_Name": "str", "Model": "dict"}}, [["Model", "dict"]]),
        ({"strings": {"z": "bool", "a": "bytes"}}, [["a", "bytes"], ["z", "bool"]]),
        ({"base": {"size": "int"}, "types": {"user": "str"}}, [["size", "int"], ["user", "str"]]),
        ({"strings": {"data": "tuple"}, "classes": {"data": "bytes"}}, [["data", "bytes"]]),
    ],
    "independent": [
        ({"base": {"score": "float"}}, [["score", "float"]]),
        ({"strings": {"value": "tuple"}, "types": {"extra": "list"}},
         [["extra", "list"], ["value", "tuple"]]),
        ({"strings": {"tags": "list[str]"}}, []),
        ({"base": {"label": "str"}, "strings": {"label": "bytes"}}, [["label", "bytes"]]),
        ({"types": {"active": "bool"}, "classes": {"_hidden": "tuple", "Group": "dict"}},
         [["Group", "dict"], ["active", "bool"]]),
    ],
}


_ESTIMATE = """
from types import SimpleNamespace
from comfy.model_patcher import low_vram_patch_estimate_vram

def call(x):
    weight = None
    if x["elements"] is not None:
        weight = SimpleNamespace(numel=lambda: x["elements"], dtype=SimpleNamespace(itemsize=x["bytes"]))
    model = SimpleNamespace(layer=SimpleNamespace(weight=weight))
    if "cast" in x:
        model.manual_cast_dtype = None if x["cast"] is None else SimpleNamespace(itemsize=x["cast"])
    try:
        return low_vram_patch_estimate_vram(model, "layer.weight")
    except AttributeError as error:
        return str(error)
"""
_ESTIMATE_STUBS = {
    "src/comfy/__init__.py": b"",
    "src/comfy/float.py": b"",
    "src/comfy/hooks.py": b"",
    "src/comfy/lora.py": b"",
    "src/comfy/model_management.py": b"",
    "src/comfy/patcher_extension.py": b"CallbacksMP = PatcherInjection = WrappersMP = object\n",
    "src/comfy/comfy_types.py": b"UnetWrapperFunction = object\n",
    "src/comfy/utils.py": b"get_attr = getattr\n",
    "src/torch.py": b"from types import SimpleNamespace\nfloat32 = SimpleNamespace(itemsize=4)\n",
}
_ESTIMATE_ROWS = {
    "public": [
        ({"elements": 10, "bytes": 2, "cast": None}, 40),
        ({"elements": 10, "bytes": 2, "cast": 4}, 80),
        ({"elements": 3, "bytes": 1}, 24),
    ],
    "regression": [
        ({"elements": 0, "bytes": 4, "cast": None}, 0),
        ({"elements": 8, "bytes": 1, "cast": None}, 16),
        ({"elements": 7, "bytes": 4, "cast": 2}, 28),
        ({"elements": None, "cast": None}, 0),
    ],
    "independent": [
        ({"elements": 17, "bytes": 8, "cast": None}, 272),
        ({"elements": 1, "bytes": 4, "cast": None}, 8),
        ({"elements": 64, "bytes": 8}, 512),
        ({"elements": None, "cast": 2}, 0),
        ({"elements": 32, "bytes": 4, "cast": 1}, 64),
    ],
}


def cohort():
    return (
        HistoryCase(
            "V01", 13703,
            Revision("c33d26c283ea53b8ba3e42ef3dca1f03ddf4d7b1", "ea8c15bc0b5e4f7e42a4dc2f57de2c41c35ab061"),
            Revision("c47633f3befbc32bf5aeece6a899c20d55a9feb1", "fb345e6ee4839a4597def0f0b996dd8b60edcb89"),
            "Consuming a model prefetch queue entry crashes when no offload stream was allocated. "
            "In this case no stream wait is needed. Preserve waiting when a stream exists, clean "
            "up consumed modules and prepare the next queued layer in either case.",
            "src/comfy/model_prefetch.py",
            ("comfy/memory_management.py", "comfy/pinned_memory.py", "comfy/sampler_helpers.py",
             "comfy/sample.py"),
            None, COMFY, "prefetch_queue_pop", _PREFETCH, _PREFETCH_STUBS, _QUEUE_ROWS,
        ),
        HistoryCase(
            "V02", 13431,
            Revision("e9a2d1e4cc34ade8a655b386a3919a6d05aa290a", "bda119be1e8c9ab0ce3561c87095068c75cdde67"),
            Revision("b41ab53b6f289b4d7688ab96e0a06248ec1fd86b", "0bb75f4233d2db136af3d4fa0d5babe50afe86b4"),
            "The Ernie encoder factory ignores llama dtype and quantization metadata. "
            "Each non-None factory option should override its corresponding constructor value. "
            "Keep all other options and leave the caller's dictionary unchanged.",
            "src/comfy/text_encoders/ernie.py",
            ("comfy/text_encoders/cosmos.py", "comfy/text_encoders/genmo.py", "comfy/text_encoders/sa_t5.py",
             "comfy/text_encoders/sd2_clip.py"),
            None, COMFY, "te", _ENCODER, _ENCODER_STUBS, _ENCODER_ROWS,
        ),
        HistoryCase(
            "V03", 10857,
            Revision("cbd68e3d587a1b345bdc6ebcd8a8c6ba1a9d3af3", "90b26062edd4234fa6a74fadf57652300af4db94"),
            Revision("f66183a54142be693ab858e9f1f06ed62439a92e", "fbfef13b7f236a768abe81f089bb37c9b9c32961"),
            "Sync API class discovery drops members when annotations are strings. Resolve inherited "
            "and local type hints on existing members, honoring overrides and collecting only classes. "
            "Keep public class-valued attributes ahead of their annotations and preserve sorted order.",
            "src/comfy_api/internal/async_to_sync.py",
            ("comfy_api/internal/api_registry.py", "comfy_api/internal/singleton.py",
             "comfy_api/latest/_resources.py", "comfy_execution/validation.py"),
            None, COMFY, "AsyncToSyncConverter._get_class_attributes", _ATTRIBUTES,
            {"src/comfy_api/__init__.py": b"", "src/comfy_api/internal/__init__.py": b""}, _ATTRIBUTE_ROWS,
        ),
        HistoryCase(
            "V04", 11194,
            Revision("935493f6c186de8808508713a465d6bda75e5ce4", "815dc6acf4de0803899aea09d7cb66ab350c59d2"),
            Revision("3b0368aa34182fc7c97de92d59b609c77138def2", "08ac42bf51ca90637621fff73e52b33bb214cee3"),
            "Low VRAM patch memory estimation crashes when the model's manual cast dtype is None. "
            "The estimate should then use the weight's own element size. Keep explicit cast sizes, "
            "the float32 default for a missing cast attribute, the existing math factor and zero for absent weights.",
            "src/comfy/model_patcher.py",
            ("comfy/rmsnorm.py", "comfy/conds.py", "comfy/nested_tensor.py", "comfy/sampler_helpers.py"),
            None, COMFY, "low_vram_patch_estimate_vram", _ESTIMATE, _ESTIMATE_STUBS, _ESTIMATE_ROWS,
        ),
    )
