"""Only declared package files may satisfy runtime imports in this test.

With --installed PATH, also check an actual wheel installed in that fresh directory.
"""

from pathlib import Path
import shutil
import subprocess
import sys
from tempfile import TemporaryDirectory
import tomllib
import unittest

ROOT = Path(__file__).resolve().parents[1]
CHECK = """
from pathlib import Path
import sys
sys.path.insert(0,str(Path.cwd()))
from aetheros.workbench import causal_jobs, causal_agent, causal_retry, vector_index
from aetheros.approvals import web
from aetheros.workbench import causal_refine, causal_investigate, causal_local_view, causal_inspector, causal_search
from scripts.ci import paired_container as images
assert causal_agent.VERSION==causal_jobs.descriptor()["version"]=="R5-03.1"
assert causal_retry.VERSION==causal_jobs.retry_descriptor()["version"]=="R5-03.2"
assert causal_search.VERSION=="R5-03.4"
assert causal_investigate.VERSION=="R5-03.5.2"
assert causal_refine.VERSION=="R5-03.6"
assert callable(causal_local_view.build)
assert causal_inspector.changes({"A":"a"},{"A":"b"})==[["A:1"],["A:1"]]
assert len(vector_index.profile()["workers"])==64
assert len(images.worker_digest(images.ABLATION))==64
for name in ("causal.js","causal.css","projects.js","workbench.js"):
    assert web._WORKBENCH_ASSETS["/"+name][0]==name
    assert (Path("aetheros/approvals/static")/name).stat().st_size>100
"""


def verify(folder):
    p = subprocess.run(
        [sys.executable, "-ISB", "-c", CHECK],
        cwd=folder,
        capture_output=True,
        text=True,
        timeout=35,
    )
    if p.returncode:
        raise AssertionError(p.stderr[-1800:])


class Installed(unittest.TestCase):
    def test_agent_imports_without_the_source_checkout(self):
        settings = tomllib.loads((ROOT / "pyproject.toml").read_text())["tool"]["setuptools"]
        with TemporaryDirectory() as tmp:
            target = Path(tmp)
            files = list((ROOT / "aetheros").rglob("*.py"))
            for name in settings.get("py-modules", []):
                files.append(ROOT / (name.replace(".", "/") + ".py"))
            for package, patterns in settings["package-data"].items():
                for pattern in patterns:
                    files.extend((ROOT / package.replace(".", "/")).glob(pattern))
            for source in files:
                dest = target / source.relative_to(ROOT)
                dest.parent.mkdir(parents=True, exist_ok=True)
                shutil.copyfile(source, dest)
            verify(target)


if __name__ == "__main__":
    if sys.argv[1:2] == ["--installed"]:
        verify(Path(sys.argv[2]).resolve(strict=True))
        print("Agent wheel imports, worker manifests and review assets verified")
    else:
        unittest.main()
