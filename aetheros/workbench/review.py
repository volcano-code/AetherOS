"""Read-only hints derived from the verified review, never from a mutable checkout."""

import ast

from aetheros.evaluation.agent_cases import PUBLIC
from aetheros.workspaces.files import MAX_TEXT_BYTES
from .patch import digest

# The same public baseline can be shared by several policy variants.
_BASES = {(task.path, digest(task.before)): task.before for task in PUBLIC.values()}


def same_structure(before: str, replacement: str) -> bool:
    """Ignore location metadata, comments and formatting. No claim about program equivalence."""
    try:
        if (not before or not replacement or before == replacement
                or max(len(before.encode()), len(replacement.encode())) > MAX_TEXT_BYTES):
            return False
        return ast.dump(ast.parse(before)) == ast.dump(ast.parse(replacement))
    except (ValueError, SyntaxError, RecursionError, OverflowError):
        return False


def review_hint(details):
    """Only compare the exact edit and known parent identified in the approval envelope."""
    before = _BASES.get((details["path"], details["before_digest"]))
    proposed = details["replacement"]
    if (before is not None and details["after_digest"] == digest(proposed)
            and details["action_arguments"]["edit"] == {
                "path": details["path"], "expected_sha256": details["before_digest"],
                "replacement": proposed,
            } and same_structure(before, proposed)):
        return "same_python_ast"
    return None
