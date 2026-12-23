"""Fresh historical ComfyUI defects from local Git, with disjoint host-scored observations.

Only the pinned Python modules and input fixtures run inside the isolated image.
The cases cover settings parsing, model folder registration, and schedule splitting.
"""
from .holdout_v4 import COMFY
from .repository import Revision
from .ten_support import HistoryCase

# Redirect file operations to a per-observation virtual settings file. Exercise
# the real json module, including invalid syntax and valid Unicode content.
_SETTINGS = """
import io
import logging
from unittest.mock import patch
from app import app_settings as app

logging.disable(logging.CRITICAL)

class Users:
    def get_request_user_filepath(self, request, filename):
        assert request == 'current' and filename == 'comfy.settings.json'
        return 'settings.json'

def call(x):
    def read(path, mode="r", **kwargs):
        assert path == "settings.json" and x is not None and mode in ("r", "rt")
        return io.StringIO(x)
    with patch.object(app.os.path, "isfile", lambda path: path == 'settings.json' and x is not None), \\
            patch.object(app, "open", read, create=True):
        return app.AppSettings(Users()).get_settings("current")
"""

_SETTINGS_EXAMPLES = {
    "public": [
        ('{"theme":', {}),
        ('{"theme":"light","grid":false}', {"theme": "light", "grid": False}),
        ('', {}),
    ],
    "regression": [
        (None, {}),
        ('{"zoom":1.5,}', {}),
        ('{"session":{"pan":[12,2]}}', {"session": {"pan": [12, 2]}}),
        ('{"mode":false} trailing', {}),
        ('  {"mode":null}  ', {"mode": None}),
    ],
    "independent": [
        ('  \n\t ', {}),
        ('{title:"invalid key"}', {}),
        ('{"locale":"中文","count":0}', {"locale": "中文", "count": 0}),
        ('{"pinned":[true,false,null]}', {"pinned": [True, False, None]}),
        ('{"palette":"unclosed}', {}),
        ('{"items":[1,2]}{"items":[]}', {}),
        ('{ "threshold" : -0.125 }', {"threshold": -0.125}),
    ],
}

# Input is the JSON subset of YAML. Record exactly the calls made to the
# registration boundary, including their order, path strings and default flag.
_PATHS = """
import io
import json
from unittest.mock import patch
from utils import extra_config as config

def call(x):
    path, settings = x
    registrations = []
    def read(name, mode='r', **kwargs):
        assert name == path and mode in ('r', 'rt')
        return io.StringIO(json.dumps(settings))
    def register(kind, value, is_default=False):
        registrations.append([kind, value, is_default])
    with patch.object(config, "open", read, create=True), \\
            patch.object(config.folder_paths, "add_model_folder_path", register, create=True):
        config.load_extra_path_config(path)
    return registrations
"""

_PATH_EXAMPLES = {
    "public": [
        (["/cfg/ui.yml", {"a": {"models": "assets"}}], [["models", "/cfg/assets", False]]),
        (["/cfg/ui.yml", {"b": {"models": "/mnt/m"}}], [["models", "/mnt/m", False]]),
        (["/opt/ui/config.yml", {"a": {"loras": "../packs", "is_default": True}}],
         [["loras", "/opt/packs", True]]),
    ],
    "regression": [
        (["/d/user/extra.yaml", {"a": {"vae": "./files\n\n/data/vae"}}],
         [["vae", "/d/user/files", False], ["vae", "/data/vae", False]]),
        (["/more.yml", {"a": {"base_path": "/shared", "vae": "items"}}],
         [["vae", "/shared/items", False]]),
        (["/x/y/c.yml", {"z": {"checkpoints": "nested/a/../b"}}],
         [["checkpoints", "/x/y/nested/b", False]]),
        (["/c.yml", {"empty": None, "b": {"clips": ""}}], []),
        (["/run/settings.yaml", {"m": {"loras": "/abs/one", "is_default": True}}],
         [["loras", "/abs/one", True]]),
    ],
    "independent": [
        (["/a/b/extra.yml", {"a": {"clips": "a", "base_path": "/var/cache"},
                              "b": {"clips": "b"}}],
         [["clips", "/var/cache/a", False], ["clips", "/a/b/b", False]]),
        (["/custom.yml", {"default": {"adapters": "one\ntwo", "is_default": True}}],
         [["adapters", "/one", True], ["adapters", "/two", True]]),
        (["/net/configs/data.yml", {"repo": {"models": "/srv/prebuilt"}}],
         [["models", "/srv/prebuilt", False]]),
        (["/home/config.yml", {"local": {"vae": "权重/核心 文件"}}],
         [["vae", "/home/权重/核心 文件", False]]),
        (["/runs/app/z.yml", {"batch": {"base_path": "/opt/ml", "is_default": True,
                                      "loras": "a\n/other"}}],
         [["loras", "/opt/ml/a", True], ["loras", "/other", True]]),
        (["/etc/extra/model.yml", {"none": None, "e": {"ids": "..\n.\n"}}],
         [["ids", "/etc", False], ["ids", "/etc/extra", False]]),
    ],
}

_SPLIT = """
from comfy_extras.nodes_custom_sampler import SplitSigmas

def call(x):
    levels, step = x
    before = levels.copy()
    left, right = SplitSigmas().get_sigmas(levels, step)
    assert levels == before
    return left, right
"""

_SPLIT_EXAMPLES = {
    "public": [
        ([[9, 5, 2, 0], 1], [[9, 5], [5, 2, 0]]),
        ([[7, 1, 0], 0], [[7], [7, 1, 0]]),
        ([[8, 0], 3], [[8, 0], []]),
    ],
    "regression": [
        ([[20, 16, 9, 2, 0], 3], [[20, 16, 9, 2], [2, 0]]),
        ([[4, 3, 0], 2], [[4, 3, 0], [0]]),
        ([[0], 1], [[0], []]),
        ([[0.75, 0.33, 0], 1], [[0.75, 0.33], [0.33, 0]]),
        ([[1, 0], 0], [[1], [1, 0]]),
    ],
    "independent": [
        ([[11, 7, 7, 4, 0], 2], [[11, 7, 7], [7, 4, 0]]),
        ([[3, 2, 1, 0], 4], [[3, 2, 1, 0], []]),
        ([[0], 0], [[0], [0]]),
        ([[2.5, 1.5, 1.25, 0.5, 0], 2], [[2.5, 1.5, 1.25], [1.25, 0.5, 0]]),
        ([[99, 0], 1], [[99, 0], [0]]),
        ([[5, 3, 2, 0], 10000], [[5, 3, 2, 0], []]),
        ([[12, 6, 3, 2, 1, 0], 0], [[12], [12, 6, 3, 2, 1, 0]]),
    ],
}


def cohort():
    return (
        HistoryCase(
            "T05", 6383,
            Revision("4209edf48dcb72ff73580b7fb19b72b9b8ebba01",
                     "c53f6cddce6789e410deee1ac8cf9c082773675e"),
            Revision("c515bdf3710e77233e5b4baa24e038de8e86f56e",
                     "fc9380a94124be857118dcdb053016040881b274"),
            "Reading user settings crashes when the settings file contains broken or empty JSON. "
            "In that case return the same empty mapping as for a missing file. "
            "Preserve valid settings, including nested values, without modifying the file.",
            "src/app/app_settings.py",
            ("app/custom_node_manager.py", "app/user_manager.py", "app/logger.py", "app/model_manager.py"),
            None, COMFY, "AppSettings.get_settings", _SETTINGS,
            {"src/app/__init__.py": b"", "src/aiohttp.py": b"web = None\n"}, _SETTINGS_EXAMPLES,
        ),
        HistoryCase(
            "T06", 5847,
            Revision("8d4e06324fb6c477c1f7f409c857c33d0b3b0ce2",
                     "b531337ef4a5bf3cc53bea7da3fed79d50c7874e"),
            Revision("cdc3b97dd5b8f3f7d4915ef9884e0432057cb1a0",
                     "61e247b26a8a39d8a840aac91e1abc0910b511eb"),
            "Loading extra model folders from a YAML configuration depends on the working directory. "
            "When no base directory is specified, register each relative search path as an absolute path "
            "relative to the configuration file's directory. Preserve absolute entries, explicit bases, "
            "line order and default flags.",
            "src/utils/extra_config.py",
            ("folder_paths.py", "comfy/cli_args.py", "app/user_manager.py", "app/frontend_management.py"),
            None, COMFY, "load_extra_path_config", _PATHS,
            {"src/utils/__init__.py": b"", "src/yaml.py": b"from json import load as safe_load\n",
             "src/folder_paths.py": b""}, _PATH_EXAMPLES,
        ),
        HistoryCase(
            "T07", None,
            Revision("71713888c4d2af38c2f25f39226933081f5f70d7",
                     "de400fefe60b0af1c8de194e56c289239ba185b4"),
            Revision("26b73728053a786c429356fc02a7c98868d2ba02",
                     "aa3e5ab1f131dd3e8a29ad800f8c3856637382db"),
            "Splitting a sampler's sigma schedule drops the transition between stages. "
            "For an in-range step, the two sequences must share the boundary value. "
            "Keep all values in order, including repeated levels and the terminal zero. "
            "A step beyond the schedule should keep the full first sequence and an empty second one.",
            "src/comfy_extras/nodes_custom_sampler.py",
            ("comfy/sample.py", "comfy_extras/nodes_latent.py",
             "comfy_extras/nodes_model_merging.py", "comfy/clip_vision.py"),
            None, COMFY, "SplitSigmas.get_sigmas", _SPLIT,
            {f"src/{p}.py": b"" for p in (
                "comfy_extras/__init__", "comfy/__init__", "comfy/samplers", "comfy/sample",
                "comfy/k_diffusion/__init__", "comfy/k_diffusion/sampling", "latent_preview", "torch")},
            _SPLIT_EXAMPLES,
        ),
    )
