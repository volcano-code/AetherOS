"""Verify the reviewed Hermes source before importing an optional runtime seam."""

from __future__ import annotations

import os
from pathlib import Path
import subprocess

EXPECTED_HERMES_SHA = "f7e2898aaefc8f967dbf7345e3999a65672fe60e"


class HermesSourceError(RuntimeError):
    """The checkout cannot be admitted as the reviewed Hermes source."""


def verify_hermes_checkout(root: Path) -> str:
    """Require the exact commit and clean tracked/untracked source.

    This verifies trusted-host source provenance, not an OS sandbox or protection
    against another process modifying the checkout concurrently with import.
    """
    root = Path(root).resolve(strict=True)
    if not (root / "tools" / "registry.py").is_file():
        raise HermesSourceError("Hermes registry checkout is missing")
    env = {
        "PATH": os.defpath,
        "LANG": "C.UTF-8",
        "GIT_CONFIG_NOSYSTEM": "1",
        "GIT_CONFIG_GLOBAL": os.devnull,
        "GIT_OPTIONAL_LOCKS": "0",
    }

    def git(*args: str) -> str:
        try:
            result = subprocess.run(
                ["git", "-c", "core.fsmonitor=false", "-C", str(root), *args],
                env=env, capture_output=True, text=True, timeout=10, check=True,
            )
        except (OSError, subprocess.SubprocessError, UnicodeError):
            raise HermesSourceError("Hermes source verification failed") from None
        if len(result.stdout) > 64 * 1024:
            raise HermesSourceError("Hermes source verification exceeded its output limit")
        return result.stdout.strip()

    sha = git("rev-parse", "--verify", "HEAD")
    if sha != EXPECTED_HERMES_SHA:
        raise HermesSourceError("Hermes checkout does not match the reviewed commit")
    if git("status", "--porcelain", "--untracked-files=all"):
        raise HermesSourceError("Hermes checkout must be clean before import")
    return sha
