"""Standalone, offline arithmetic replay for the public R3.0.0 release."""

from collections import Counter
from hashlib import sha256
import json
from pathlib import Path

VERSION = "R3.0.0"
SOURCE = "6f506a75785e986740b7932d586428fc8c363d8f"
REPORT = "64812ce5b4210c63c93dea13580e770284011bf2b6831fc1419c75c209dd18b0"
PAIRS = "0383f22f1a4ad765223c77b724ba77fcaf654465421ecceca793c81052034390"
TASKS = (
    "announcer",
    "probe_degrees",
    "beacon_lit",
    "vent_open",
    "frame_offset",
    "ink_mask",
    "tile_face",
    "staffed_minutes",
)
ASSETS = (
    "application.pdf",
    "agent.pdf",
    "application.mp4",
    "agent.mp4",
    "index.html",
    "README.md",
    "LICENSE",
    "replay.py",
    "pairs.json",
)
EXPECTED = {
    "pairs": 8,
    "A": 0,
    "B": 5,
    "both": 0,
    "only_A": 0,
    "only_B": 5,
    "neither": 3,
    "delta_pp": 62.5,
    "tokens_A": 1632,
    "tokens_B": 4748,
}


def summarize(rows):
    if type(rows) is not list or len(rows) != len(TASKS) * 2:
        raise ValueError("incomplete grid")
    counts = Counter()
    for i, task in enumerate(TASKS):
        pair = rows[2 * i : 2 * i + 2]
        wins = []
        for row, arm in zip(pair, "AB"):
            if (
                not isinstance(row, dict)
                or set(row) != {"task", "arm", "matched", "total", "tokens"}
                or (row["task"], row["arm"]) != (task, arm)
                or any(type(row[k]) is not int for k in ("matched", "total", "tokens"))
                or not 0 <= row["matched"] <= row["total"]
                or min(row["total"], row["tokens"]) < 1
            ):
                raise ValueError("invalid slot")
            if row["matched"] == row["total"]:
                wins.append(arm)
                counts[arm] += 1
            counts["tokens_" + arm] += row["tokens"]
        if pair[0]["total"] != pair[1]["total"]:
            raise ValueError("inconsistent denominators")
        counts[{"AB": "both", "A": "only_A", "B": "only_B", "": "neither"}["".join(wins)]] += 1
    counts["pairs"] = len(TASKS)
    counts["delta_pp"] = (counts["B"] - counts["A"]) * 100 / len(TASKS)
    return {k: counts[k] for k in EXPECTED}


def verify(root):
    manifest = json.loads((root / "manifest.json").read_bytes())
    if (
        not isinstance(manifest, dict)
        or manifest.get("release") != VERSION
        or manifest.get("source") != SOURCE
        or manifest.get("report_sha256") != REPORT
        or not isinstance(manifest.get("files"), dict)
        or set(manifest["files"]) != set(ASSETS)
    ):
        raise ValueError("wrong release")
    for name in ASSETS:
        path = root / name
        if path.is_symlink() or sha256(path.read_bytes()).hexdigest() != manifest["files"][name]:
            raise ValueError("file mismatch: " + name)
    raw = (root / "pairs.json").read_bytes()
    if sha256(raw).hexdigest() != PAIRS:
        raise ValueError("wrong frozen counts")
    result = summarize(json.loads(raw))
    if result != EXPECTED:
        raise ValueError("unexpected result")
    return result


if __name__ == "__main__":
    try:
        print(json.dumps(verify(Path(__file__).resolve().parent), sort_keys=True))
    except (ValueError, OSError) as exc:
        raise SystemExit(f"Replay failed: {exc}") from None
