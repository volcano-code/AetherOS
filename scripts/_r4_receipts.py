"""Compatibility for single-process CLI replays of the R4-22/25 Python 3.12 archives."""

import ast
from contextlib import contextmanager
from functools import partial
from pathlib import Path
import sys
from types import SimpleNamespace

from aetheros.workbench import repair_feedback


@contextmanager
def archived_format():
    """Keep every receipt check, including the hash of Python's original AST rendering.

    The study pins the source of repair_feedback. Only its local AST renderer needs
    the pre-3.13 convention for empty fields. Never patch the standard library or
    install this adapter in the server or the generation entry point.
    """
    if sys.version_info < (3, 13):
        yield
        return
    original = repair_feedback.ast
    try:
        repair_feedback.ast = SimpleNamespace(
            parse=ast.parse, dump=partial(ast.dump, show_empty=True)
        )
        yield
    finally:
        repair_feedback.ast = original


def replay_options(parser):
    parser.add_argument("--execute", action="store_true", help="repeat public probes during replay")
    parser.add_argument(
        "--cache", type=Path, help="verify BGE-M3 scores with this local vector cache"
    )
    args = parser.parse_args()
    if (args.execute or args.cache is not None) and args.command != "replay":
        parser.error("--execute and --cache are only available for replay")
    return args
