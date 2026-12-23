"""Offline container entry point. One model load, independent stateless JSON calls."""
from http.client import HTTPConnection
import json
import os
from pathlib import Path
import subprocess
import sys
from time import monotonic, perf_counter_ns, sleep


def serve(q):
    if os.listdir("/sys/class/net") != ["lo"]:
        raise ValueError("unexpected interface")
    q.files(Path("/models"))
    env = {"HOME": "/tmp", "PATH": "/opt/bin:/usr/bin:/bin", "OLLAMA_MODELS": "/models",
           "OLLAMA_HOST": "127.0.0.1:11434", "OLLAMA_NO_CLOUD": "1", "OLLAMA_NUM_PARALLEL": "1"}
    with subprocess.Popen(["/opt/bin/ollama", "serve"], env=env, stdin=subprocess.DEVNULL,
                          stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL) as proc:
        try:
            deadline = monotonic() + 12
            while True:
                try:
                    version = q.rpc("/api/version")["version"]
                    break
                except ConnectionRefusedError:
                    if monotonic() >= deadline or proc.poll() is not None:
                        raise TimeoutError from None
                    sleep(.05)
            entry, = q.rpc("/api/tags")["models"]
            if entry["digest"] != q.PIN or entry["name"] != q.MODEL:
                raise ValueError("unexpected model")
            print(json.dumps(dict(version=version, manifest=q.PIN)), flush=True)
            for _ in range(64):
                raw = sys.stdin.buffer.readline(65537)
                if not raw:
                    return
                if len(raw) > 65536 or not raw.endswith(b"\n"):
                    raise ValueError("input limit")
                data = json.loads(raw, object_pairs_hook=q.unique)
                if data["model"] != q.MODEL or "tools" in data or data["stream"] is not False:
                    raise ValueError("unexpected request")
                http = HTTPConnection("127.0.0.1", 11434, timeout=280)
                try:
                    start = perf_counter_ns()
                    http.request("POST", "/api/chat", raw, {"Content-Type": "application/json"})
                    reply = http.getresponse()
                    body = reply.read(131073)
                    if len(body) > 131072 or reply.status != 200:
                        raise ValueError("inference failed")
                    result = json.loads(body, object_pairs_hook=q.unique)
                    print(json.dumps(dict(response=result, elapsed_ns=perf_counter_ns()-start,
                                          version=version, manifest=q.PIN), ensure_ascii=False), flush=True)
                finally:
                    http.close()
        finally:
            proc.terminate()
            try:
                proc.wait(timeout=5)
            except subprocess.TimeoutExpired:
                proc.kill()
                proc.wait()


if __name__ == "__main__":
    sys.path.insert(0, "/opt")
    import pinned_qwen
    serve(pinned_qwen)
