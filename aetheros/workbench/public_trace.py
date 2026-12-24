"""Isolated public probes. Bounded or incompatible functions can fail to yield a trace."""

import json
from pathlib import Path
from tempfile import TemporaryDirectory
from textwrap import indent
from uuid import uuid4
from aetheros.testing.backend import DockerTestBackend
from aetheros.history.fourteen_trace import PREAMBLE, HARNESS, PYTEST_IMAGE


def probe(text, driver, rows):
    setup = PREAMBLE + "\ndef observe(x):\n" + indent(driver, "    ")
    code = f"setup={setup!r}\nsource={text!r}\nrows={rows!r}\n" + HARNESS
    with TemporaryDirectory() as tmp:
        root = Path(tmp) / "input"
        folder = root / "tests"
        folder.mkdir(parents=True)
        for name, content in [("__init__.py", ""), ("test_trace.py", code)]:
            (folder / name).write_text(content)
            (folder / name).chmod(0o444)
        for p in (root, folder):
            p.chmod(0o755)
        result = DockerTestBackend(PYTEST_IMAGE).run(run_id=str(uuid4()), snapshot_root=root)
    if not (result.termination_confirmed and result.cleanup_confirmed):
        raise RuntimeError("unconfirmed isolation cleanup")
    if result.status != "passed":
        return None
    try:
        traces = json.loads(result.stdout)
        if len(traces) == len(rows) and all(0 < len(r["events"]) < 256 for r in traces):
            return traces
    except (ValueError, KeyError, TypeError):
        pass
    return None
