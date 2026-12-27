"""Mounted as tests.test_native, beside the original pinned pytest launcher."""

from hashlib import sha256
import json
from pathlib import Path


class Selected:
    def __init__(self):
        super().__init__()
        self.collection = []
        self.sub = []

    def pytest_collection_finish(self, session):
        # Retain the full order before narrowing execution. An ID refers to one parameter case.
        self.collection = [item.nodeid for item in session.items]
        keep = json.loads(Path("/workspace/selected.json").read_bytes())
        if keep is not None:
            session.items[:] = [session.items[i] for i in keep]
        super().pytest_collection_finish(session)

    def pytest_runtest_logreport(self, report):
        if getattr(report, "wasxfail", None) is not None:
            self.skipped += 1
        if type(report).__name__ == "SubtestReport":
            # Keep a child result separate even if the final parent report passed.
            key = sha256(repr(report.context).encode()).hexdigest()
            self.sub.append([report.nodeid, key, report.outcome])
        else:
            super().pytest_runtest_logreport(report)


if __name__ == "tests.test_native":
    from . import _host

    class Capture(Selected, _host.Capture):
        pass

    _host.Capture = Capture
    Native = _host.Native
