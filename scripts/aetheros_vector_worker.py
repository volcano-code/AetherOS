"""Encode independent function documents with only the pinned BGE CPU stack mounted."""

from base64 import b64encode
from hashlib import sha256
import json
import os
from pathlib import Path
import sys

if __name__ == "__main__":
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from scripts.ci import paired_bge as bge  # noqa: E402

LIMIT = 256
BATCH = 8
MAX_BYTES = 1024 * 1024


def measure(texts, encode):
    if (
        type(texts) is not list
        or not 1 <= len(texts) <= LIMIT
        or any(type(t) is not str or not t.strip() or len(t.encode()) > 2048 for t in texts)
    ):
        raise ValueError("invalid vector batch")
    rows = []
    for i in range(0, len(texts), BATCH):
        batch = texts[i : i + BATCH]
        for _, row in zip(batch, encode(batch), strict=True):
            rows.append(b64encode(bge.FORMAT.pack(*row)).decode("ascii"))
    return rows


def main():
    if len(sys.argv) != 1 or os.listdir("/sys/class/net") != ["lo"]:
        raise ValueError("unexpected vector environment")
    raw = sys.stdin.buffer.read(MAX_BYTES + 1)
    if len(raw) > MAX_BYTES:
        raise ValueError("oversize batch")
    with bge.local_encoder() as (encode, info):
        rows = measure(json.loads(raw), encode)
    print(json.dumps(dict(input_sha256=sha256(raw).hexdigest(), version=info["version"], rows=rows)))


if __name__ == "__main__":
    main()
