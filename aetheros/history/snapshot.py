"""One reviewed Git parent. Never execute a checkout hook or read the user's files."""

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
    """Fresh index and sparse working copy. Only the object store is shared, read-only."""
    env = dict(PATH="/usr/bin:/bin", GIT_CONFIG_NOSYSTEM="1", GIT_CONFIG_GLOBAL="/dev/null",
               GIT_TERMINAL_PROMPT="0", GIT_NO_LAZY_FETCH="1", GIT_NO_REPLACE_OBJECTS="1")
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
        if (git("cat-file", "-t", PARENT) != b"commit\n"
                or git("rev-parse", PARENT + "^{tree}").strip() != TREE.encode()
                or git("ls-tree", PARENT, TARGET) != f"100644 blob {BLOB}\t{TARGET}\n".encode()):
            raise ValueError("parent mismatch")
        git("read-tree", PARENT)
        git("checkout-index", "-u", "--", *FILES)
        if any((root / p).is_symlink() for p in FILES) or (
            digest((root / TARGET).read_bytes()) != SOURCE_SHA
            or digest((root / "LICENSE").read_bytes()) != LICENSE_SHA
            or (root / FILES[1]).read_bytes() != b""
        ):
            raise ValueError("checkout mismatch")
        if patch is not None:
            # Called only with a canonical diff reconstructed from the approved expressions.
            git("apply", "--index", "--check", "--whitespace=error", "-", data=patch)
            git("apply", "--index", "--whitespace=error", "-", data=patch)
            if (git("diff-index", "--cached", "--name-only", "-z", PARENT) != TARGET.encode() + b"\0"
                    or git("cat-file", "blob", ":" + TARGET) != (root / TARGET).read_bytes()):
                raise ValueError("unexpected change")
        yield root
