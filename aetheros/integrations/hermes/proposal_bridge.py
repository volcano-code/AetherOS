"""Run inside the networkless model container. No host credentials here.

Hermes uses a loopback Chat Completions endpoint. Instead of tunnelling HTTP
or model-controlled bytes, signal one matching turn to the trusted host. The
host reconstructs the approved request from its own immutable input.
"""

from contextlib import redirect_stdout
import hashlib
from http.server import BaseHTTPRequestHandler, HTTPServer
import json
import os
from pathlib import Path
import sys
import threading

MAX_FRAME = 256 * 1024


def read_frame():
    data = sys.stdin.buffer.readline(MAX_FRAME + 1)
    if not data.endswith(b"\n") or len(data) > MAX_FRAME:
        raise ValueError("bad frame")
    return json.loads(data)


class Peer(BaseHTTPRequestHandler):
    # Single-threaded server. A second attempt (including retries or a warmup)
    # invalidates the turn and cannot reach the host's provider client.
    def log_message(self, *_):
        pass

    def do_GET(self):
        self.server.metadata += 1
        self.send_error(404)

    def do_POST(self):
        if self.path == "/api/show":  # Ollama metadata probe, never forwarded
            self.server.metadata += 1
            self.send_error(404)
            return
        self.server.calls += 1
        try:
            if self.server.calls != 1 or self.path != "/v1/chat/completions":
                raise ValueError
            size = int(self.headers["Content-Length"])
            if not 0 < size <= MAX_FRAME or "Transfer-Encoding" in self.headers:
                raise ValueError
            body = json.loads(self.rfile.read(size))
            request = self.server.request_data
            messages = body["messages"]
            if (
                body.get("tools") or body.get("functions") or body.get("stream")
                or body.get("model") != request["model"]
                or [m["role"] for m in messages] not in (["system", "user"], ["user"])
                or messages[-1]["content"] != request["goal"]
            ):
                raise ValueError
            self.server.emit({
                "type": "completion_request", "model": body["model"],
                "prompt_sha256": hashlib.sha256(request["goal"].encode()).hexdigest(),
            })
            content = json.dumps(read_frame(), ensure_ascii=False).encode()
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(content)))
            self.end_headers()
            self.wfile.write(content)
        except Exception:
            self.send_error(403)


def main():
    os.umask(0o077)
    os.environ.clear()
    os.environ.update(PATH="/opt/python/bin:/usr/bin:/bin", LANG="C.UTF-8",
                      HOME="/tmp/profile", HERMES_HOME="/tmp/profile/hermes")
    Path(os.environ["HERMES_HOME"]).mkdir(parents=True, mode=0o700)
    sys.path[:0] = ["/opt/bridge", "/opt/hermes", "/opt/deps"]
    import worker

    protocol = sys.stdout
    try:
        with redirect_stdout(sys.stderr), HTTPServer(("127.0.0.1", 0), Peer) as server:
            server.calls = server.metadata = 0
            server.emit = lambda event: worker._emit(protocol, event)
            request = read_frame()
            request["base_url"] = f"http://127.0.0.1:{server.server_port}/v1"
            config = {
                "model": {"default": request["model"], "provider": "custom",
                          "base_url": request["base_url"], "context_length": 65536,
                          "streaming": False},
                "agent": {"api_max_retries": 1},
            }
            (Path(os.environ["HERMES_HOME"]) / "config.yaml").write_text(json.dumps(config))
            server.request_data = request
            thread = threading.Thread(target=server.serve_forever, args=(0.05,), daemon=True)
            thread.start()
            try:
                event = worker._run(request, protocol)
            finally:
                server.shutdown()
                thread.join()
            event["requests"] = server.calls
            event["denied_metadata"] = server.metadata
            plugins = sorted(k for k in sys.modules if k.startswith("plugins."))
            event["plugins"] = len(plugins)
            event["plugin_digest"] = hashlib.sha256(json.dumps(plugins).encode()).hexdigest()
            event["python"] = sys.version.split()[0]
        worker._emit(protocol, event)
        return 0
    except Exception:
        worker._emit(protocol, {"type": "error"})
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
