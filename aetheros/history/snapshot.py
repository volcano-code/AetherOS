"""Pinned Git parents. Never execute a checkout hook or read the user's files."""

from contextlib import contextmanager
from hashlib import sha256
from pathlib import Path
import subprocess
import tempfile

REPOSITORY = "Comfy-Org/ComfyUI"
PARENT = "160b95f75c9cf60b04fbbf4ec0b8f35f474ffb2a"
TREE = "b0ffe46be23c2cb5c048895629455fad19ad8781"
TARGET = "app/user_manager.py"
BLOB = "e18afb71b24c83a7be6245dd87cca081cea8e9b4"
SOURCE_SHA = "65b2fa13c31950f123e514820e2552aa6cfe556ed6b4840c27ce57c2e2603bdc"
LICENSE_SHA = "3972dc9744f6499f0f9b2dbf76696f2ae7ad8af9b23dde66d6af86c9dfb36986"
FILES = (TARGET, "app/__init__.py", "LICENSE")


def digest(data: bytes) -> str:
    return sha256(data).hexdigest()


@contextmanager
def checkout(repo: Path, patch: bytes | None = None):
    with sparse(repo, PARENT, TREE, TARGET, BLOB, FILES, SOURCE_SHA, "LICENSE", LICENSE_SHA,
                patch) as (root, _):
        if (root / FILES[1]).read_bytes() != b"":
            raise ValueError("checkout mismatch")
        yield root


@contextmanager
def sparse(repo, parent, tree, target, blob, paths, source_sha, license_path, license_sha,
           patch=None):
    """Fresh index and sparse working copy. Only the object store is shared, read-only."""
    env = dict(PATH="/usr/bin:/bin", GIT_CONFIG_NOSYSTEM="1", GIT_CONFIG_GLOBAL="/dev/null",
               GIT_TERMINAL_PROMPT="0", GIT_NO_LAZY_FETCH="1", GIT_NO_REPLACE_OBJECTS="1",
               GIT_ALLOW_PROTOCOL="")
    with tempfile.TemporaryDirectory(prefix="history-") as folder:
        root = Path(folder)

        def git(*args, data=None):
            return subprocess.run(
                ["git", *args], cwd=root, env=env, input=data or b"", check=True,
                stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=20,
            ).stdout

        objects = git("-C", str(repo.resolve(strict=True)), "rev-parse",
                      "--path-format=absolute", "--git-path", "objects").decode().rstrip("\n")
        if not Path(objects).is_absolute() or ":" in objects or "\n" in objects:
            raise ValueError("invalid object directory")
        git("init", "-q", "--template=", "--object-format=sha1")
        env["GIT_ALTERNATE_OBJECT_DIRECTORIES"] = objects
        if (git("cat-file", "-t", parent) != b"commit\n"
                or git("rev-parse", parent + "^{tree}").strip() != tree.encode()
                or git("ls-tree", parent, target) != f"100644 blob {blob}\t{target}\n".encode()):
            raise ValueError("parent mismatch")
        git("read-tree", parent)
        git("checkout-index", "-u", "--", *paths)
        if any((root / p).is_symlink() for p in paths) or (
            digest((root / target).read_bytes()) != source_sha
            or digest((root / license_path).read_bytes()) != license_sha
        ):
            raise ValueError("checkout mismatch")
        if patch is not None:
            # Called only with a canonical diff reconstructed from the approved expressions.
            git("apply", "--index", "--check", "--whitespace=error", "-", data=patch)
            git("apply", "--index", "--whitespace=error", "-", data=patch)
            if (git("diff-index", "--cached", "--name-only", "-z", parent) != target.encode() + b"\0"
                    or not git("ls-files", "-s", "--", target).startswith(b"100644 ")
                    or (root / target).is_symlink()
                    or git("cat-file", "blob", ":" + target) != (root / target).read_bytes()):
                raise ValueError("unexpected change")
        yield root, git("write-tree").strip().decode()
