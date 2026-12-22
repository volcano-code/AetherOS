"""Public, pinned ComfyUI history with separate localization and grading views."""
from dataclasses import dataclass
from functools import partial
from pathlib import Path

from . import holdout_checks as checks, snapshot
from .admission import require
from .admit_runner import hashes
from .pair_agent import View
from .pair_judge import _apply
from .repository import GitSource, Revision
from .snapshot import digest

COMMON = ("app/user_manager.py", "comfy_execution/jobs.py", "comfy_execution/graph_utils.py",
          "folder_paths.py")


@dataclass(frozen=True)
class Case:
    key: str
    pr: int
    parent: Revision
    fixed: Revision
    issue: str
    target: str
    others: tuple
    native: str | None

    # ComfyUI's Git paths live at the root. "src/" is a virtual prefix for retrieval.
    prefix = "src/"
    license_path = "LICENSE"
    license_sha256 = snapshot.LICENSE_SHA

    @property
    def path(self):
        return self.target.removeprefix("src/")

    def inputs(self, repo):
        tree = GitSource(Path(repo), self.parent, self)
        files = tree.read([self.path, *self.others])
        require(all(v.endswith(b"\n") and b"\r" not in v for v in files.values()), "unsupported bytes")
        return View({"src/" + k: v for k, v in sorted(files.items())}, self.parent.commit,
                    self.issue, self.target)

    def judge_files(self, repo):
        fixed = GitSource(Path(repo), self.fixed, self)
        require(fixed.parents == (self.parent.commit,), "wrong fix parent")
        files = fixed.read([self.path] + ([self.native] if self.native else []))
        return files[self.path], files.get(self.native)

    def spec(self, repo):
        task = self.inputs(repo)
        fixed, native = self.judge_files(repo)
        require(task.files[self.target] != fixed, "unchanged target")
        return dict(key=self.key, pr=self.pr, parent=vars(self.parent), fixed=vars(self.fixed),
                    issue=self.issue, writable=self.target, readable=hashes(task.files),
                    fixed_sha256=digest(fixed), native_sha256=digest(native) if native else None,
                    license_sha256=self.license_sha256)

    def assess(self, module, native):
        if self.key == "N3":
            from . import blind_checks
            return blind_checks.assess(self.key, module, native)
        return checks.assess(self.key, module, native)

    def admit(self, repo):
        source = self.inputs(repo).files[self.target]
        fixed, native = self.judge_files(repo)
        parent_runs = self.assess(source, native)
        fixed_runs = self.assess(fixed, native)
        for p, f in zip(parent_runs, fixed_runs, strict=True):
            require(p["collection_sha256"] == f["collection_sha256"]
                    and p["matched"] < p["total"] == f["total"] == f["matched"], "failed admission")
        return dict(parent=parent_runs, fixed=fixed_runs)

    def apply(self, repo, patch, expected):
        """Map the host's virtual src/ prefix to original Git paths only at the diff header."""
        parent = GitSource(Path(repo), self.parent, self)
        source = parent.read([self.path])[self.path]
        checkout = partial(snapshot.sparse, Path(repo), self.parent.commit, self.parent.tree,
                           self.path, parent.blobs[self.path][0], (self.path, self.license_path),
                           digest(source), self.license_path, self.license_sha256)
        header = f"--- a/{self.target}\n+++ b/{self.target}\n".encode()
        require(patch.startswith(header), "wrong patch path")
        patch = f"--- a/{self.path}\n+++ b/{self.path}\n".encode() + patch[len(header):]
        return _apply(checkout, self.parent, self.path, source, patch, expected)


CORE = (
    Case("N1", 12595,
         Revision("b874bd2b8c324d58cfc37bff0754dd16815a8f3c", "7b8179ffb38c06974fcd9f5c127b3e943893c6f5"),
         Revision("33f83d53ae3897962b8248c12276759192fde0c0", "cb1451c349bfcf47225a9b26bd841b674cacd6bb"),
         "Applying node replacements crashes when a prompt contains metadata entries missing "
         "class_type or inputs. Ignore incomplete entries and continue processing valid nodes "
         "and their connections without changing metadata.",
         checks.TARGET["N1"], COMMON, None),
    Case("N2", 13147,
         Revision("3b15651bc6f94911de3a6ef18b1b3d05210a5d02", "bec161958252a3dc9d496362b83274f76aeaa71c"),
         Revision("6580a6bc012ac43bba8d0ba9377a8d33184433ac", "8022a9f1561470ce9bb3a032d1b80a93a94d1b43"),
         "Number conversion loses precision for integers larger than 2**53. The integer output "
         "must preserve exact positive and negative integers supplied as numbers or strings. "
         "Keep the float output, booleans, decimal truncation, scientific notation and error behavior.",
         checks.TARGET["N2"], COMMON, "tests-unit/comfy_extras_test/nodes_number_convert_test.py"),
)


def cohort():
    from . import blind_checks as b
    return (*CORE, Case("N3", b.PR, Revision(b.PARENT, b.TREE), Revision(b.FIXED, b.FIXED_TREE),
                        b.ISSUE, b.TARGET, tuple(b.READABLE), b.NATIVE))
