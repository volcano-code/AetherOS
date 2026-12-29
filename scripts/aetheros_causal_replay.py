#!/usr/bin/env python3
"""Read-only panel C replay with the AST representation used at registration.

Only for the isolated, single-command verifier. Neither the frozen policy
and transcript nor the Python ast module may be rewritten for portability.
"""

import ast
from contextlib import contextmanager
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from aetheros.workbench import causal_investigate, reliable_agent  # noqa: E402
from scripts import aetheros_causal_transfer as transfer_cli  # noqa: E402


class _RecordedAST:
    # This module uses dump only for the operand's diagnostic receipt.
    # Use the same stable serialization as the existing patch deduplicator.
    dump = staticmethod(reliable_agent._dump)

    def __getattr__(self, key):
        return getattr(ast, key)


@contextmanager
def operand_format():
    """Scope the 3.12 dump convention to this CLI's operand diagnostics."""
    original = causal_investigate.ast
    try:
        if sys.version_info >= (3, 13):
            causal_investigate.ast = _RecordedAST()
        yield
    finally:
        causal_investigate.ast = original


def main():
    if sys.argv[1:2] != ["replay"]:
        raise SystemExit("Use replay --help for the read-only panel C verifier.")
    with operand_format():
        transfer_cli.main()


if __name__ == "__main__":
    main()
