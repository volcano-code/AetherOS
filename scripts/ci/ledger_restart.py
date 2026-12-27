"""Subprocess fixture for test_25_restart. Never points at a real study."""

import os
import sys
from pathlib import Path

if __name__ == "__main__":
    sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from aetheros.history.study_ledger import Ledger

PLAN = dict(
    tasks=[f"S{i:02d}" for i in range(1, 25)],
    arms=["fixture"],
    models=["fixture"],
    shard_size=12,
    requests=4,
)


def restart(path, crash=None):
    ledger = Ledger(path, PLAN)
    completed = []
    for key in ledger.status()["waiting"]:
        if key == "S13" and crash == "boundary":
            os._exit(75)
        slot = ledger.claim(key)
        receipts = []
        for i in range(PLAN["requests"]):
            slot.start("fixture", [key, i])
            if key == "S13" and crash == "inflight":
                os._exit(75)
            receipts.append({"task": key, "index": i})
            slot.received(receipts[-1])
        slot.seal(dict(key=key), receipts)
        completed.append(key)
    return completed


if __name__ == "__main__":
    restart(*sys.argv[1:])
