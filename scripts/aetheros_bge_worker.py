"""Isolated BGE-M3 CPU worker. Only a query and ordered untrusted strings enter."""

from hashlib import sha256
import json
import math
import os
from pathlib import Path
import sys
from time import perf_counter_ns

if __name__ == "__main__":
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from scripts.ci import paired_bge as bge  # noqa: E402

SCALE = 1_000_000_000
BATCH = 8
LIMIT = 512
MAX_INPUT = 1024 * 1024


def measure(texts, embed):
    """Keep only fixed-point cosines and one rolling hash of ordered float32 rows."""
    if (type(texts) is not list or not 2 <= len(texts) <= LIMIT + 1
            or any(type(t) is not str or not 1 <= len(t.encode()) <= 2048 for t in texts)):
        raise ValueError("invalid encoder input")
    start = perf_counter_ns()
    vectors = sha256()
    scores = []
    query, = embed(texts[:1])
    vectors.update(bge.FORMAT.pack(*query))
    norm = math.hypot(*query)
    for offset in range(1, len(texts), BATCH):
        items = texts[offset:offset + BATCH]
        for _, vector in zip(items, embed(items), strict=True):
            vectors.update(bge.FORMAT.pack(*vector))
            cosine = math.sumprod(query, vector) / (norm * math.hypot(*vector))
            scores.append(round(cosine * SCALE))
    return dict(cosines=scores, vectors_sha256=vectors.hexdigest(),
                encode_ms=(perf_counter_ns() - start) // 1_000_000)


def main():
    if len(sys.argv) != 1 or os.listdir("/sys/class/net") != ["lo"]:
        raise ValueError("unexpected encoder environment")
    raw = sys.stdin.buffer.read(MAX_INPUT + 1)
    if len(raw) > MAX_INPUT:
        raise ValueError("input too large")
    texts = json.loads(raw)
    with bge.local_encoder() as (embed, model):
        data = measure(texts, embed)
        data.update(version=model["version"], calls=embed.calls - 1, input_sha256=sha256(raw).hexdigest())
    print(json.dumps(data, allow_nan=False))


if __name__ == "__main__":
    main()
