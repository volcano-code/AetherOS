"""Check the synthetic browser workflow from sealed local receipts. No model required."""
import argparse
import json
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from aetheros.history.admission import require
from aetheros.history.snapshot import digest
from aetheros.workbench import local_execution as engine
from aetheros.workbench.local_repository import Repository, functions

ROOT = Path(__file__).resolve().parents[1]
PIN = "eee6ae9ea393d0c8903e7e477cd23a73932aa86c6eed576b7a62af568b3182ac"


def verify(execute=False):
    raw = (ROOT/"docs/evidence/r4-12/session.json").read_bytes()
    require(digest(raw) == PIN, "changed trial")
    data = json.loads(raw)
    files = {k: v.encode() for k, v in data["files"].items()}
    path = "inventory.py"
    repo = Repository(data["name"], data["revision"], files,
                      list(functions(path, files[path], data["revision"])), ["tests/test_inventory.py"])
    summary = {}
    seen = set()
    for job in data["sample"]:
        arm = job["model"]
        require(job["status"] == "passed" and job["round"] == 1 and job["repo"] == repo.key
                and job["citation"] == repo.search(job["issue"])[0] and arm not in summary, "wrong job")
        turn, = job["attempts"]
        cite = job["citation"]
        text = repo.excerpt(cite)
        proof, = turn["proofs"]
        ref = dict(cite, part=0, function_digest=cite["sha256"])
        engine.evidence_read.verify(ref, text, proof, seen)
        prompt = engine.request(job["issue"], text, None)
        answer, error = engine.eleven_model.verify(prompt, turn["turn"], arm)
        require(not error and answer["edits"] == turn["edits"] and turn["calls"] == len(proof)
                and turn["tokens"] == turn["turn"]["usage"]["total_tokens"]
                and turn["elapsed_ms"] == turn["turn"]["elapsed_ms"], "wrong model reply")
        module, patch = engine.render(repo, cite, answer["edits"])
        require(patch == turn["diff"] and job["binding"] == engine.binding(repo, job, module, patch),
                "changed patch")
        for name, content, failures in (("before", files[path], 1), ("after", module, 0)):
            old = turn[name]
            require(old["run"] not in seen and old["total"] == 2 and old["failed"] == failures
                    and old["module"] == digest(content) and old["suite"] == turn["before"]["suite"]
                    and old["image"] == engine.PYTEST_IMAGE, "invalid result")
            seen.add(old["run"])
            if execute:
                current = engine.run_tests(repo, path, content)
                require(current["run"] not in seen and all(current[k] == old[k] for k in (
                    "suite", "total", "failed", "skipped", "exit", "backend", "module", "image")),
                    "test drift")
                seen.add(current["run"])
        summary[arm] = dict(tokens=turn["tokens"], mcp_calls=len(proof), before="1/2", after="2/2")
    require(set(summary) == {"q8", "r32"}, "missing arm")
    return dict(synthetic=summary, reexecuted=execute, paid_calls=0,
                humanize_recorded_only=data["humanize"]["status"])


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--execute", action="store_true", help="re-run four isolated tests with the pinned image")
    print(json.dumps(verify(parser.parse_args().execute), indent=2))
