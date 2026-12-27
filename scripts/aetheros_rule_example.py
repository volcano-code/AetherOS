#!/usr/bin/env python3
"""Create a new synthetic Git fixture. Never run tests or start a model here."""

import argparse
import os
from pathlib import Path
import subprocess

TESTS = """from stock import add_units


def test_receive():
    assert add_units(3, 2) == 5


def test_deduction():
    assert add_units(4, -2) == 2


def test_no_change():
    assert add_units(5, 0) == 5
"""


def create(path):
    """Keep an uncommitted line as a visible check on the isolated repair."""
    root = path.absolute()
    if "::" in str(root) or "\n" in str(root):
        raise ValueError("ambiguous repository path")
    root.mkdir(mode=0o700)
    (root / "tests").mkdir()
    (root / "tests/test_stock.py").write_text(TESTS, encoding="utf-8")
    module = root / "stock.py"
    body = "def add_units(current, extra):\n    return current - extra\n"
    module.write_text(body, encoding="utf-8")

    def git(*args):
        env = dict(
            PATH=os.environ["PATH"],
            GIT_CONFIG_NOSYSTEM="1",
            GIT_CONFIG_GLOBAL=os.devnull,
            GIT_ALLOW_PROTOCOL="",
            GIT_AUTHOR_DATE="2000-01-01T00:00:00+0000",
            GIT_COMMITTER_DATE="2000-01-01T00:00:00+0000",
        )
        return (
            subprocess.check_output(
                ["git", "-c", "user.name=Fixture", "-c", "user.email=demo@example.invalid", *args],
                cwd=root,
                env=env,
            )
            .decode()
            .strip()
        )

    git("init", "--quiet", "--template=", "--initial-branch=main")
    git("add", "stock.py", "tests/test_stock.py")
    git("commit", "--quiet", "-m", "Synthetic inventory example")
    module.write_text(body + "\n# Uncommitted operator note. Keep this line.\n", encoding="utf-8")
    return str(root) + "::" + git("rev-parse", "HEAD")


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("new_directory", type=Path)
    print(create(cli.parse_args().new_directory))
