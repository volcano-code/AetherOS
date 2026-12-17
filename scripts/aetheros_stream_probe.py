"""Local browser probe. Interrupt only SSE, then restart the waiting worker."""

import argparse
from contextlib import contextmanager
import json
from pathlib import Path
import socket
import subprocess
import sys
import tempfile

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from scripts.aetheros_workbench_probe import APP, HTTPPeer, capture, require, running, server


@contextmanager
def recording(page, output):
    # Start after login. Sample the actual viewport, omitting long idle intervals.
    with subprocess.Popen(
        ["ffmpeg", "-loglevel", "error", "-f", "image2pipe", "-framerate", "3", "-i", "-",
         "-c:v", "libx264", "-preset", "veryfast", "-threads", "2", "-pix_fmt", "yuv420p",
         "-movflags", "+faststart", str(output / "browser.mp4")], stdin=subprocess.PIPE,
    ) as process:
        def hold(seconds=1):
            for _ in range(3 * seconds):
                process.stdin.write(page.screenshot())
                page.wait_for_timeout(220)
        try:
            yield hold
        finally:
            process.stdin.close()
            require(process.wait(timeout=15) == 0, "recording_failed")


def exercise(page, peer, token, root, output):
    cursors, writes, errors = [], [], []

    def inspect(request):
        if not request.url.startswith(peer.origin + "/") or token in request.url:
            errors.append("unexpected_url")
        if request.method == "POST":
            writes.append(request.url.rsplit("/", 1)[-1])
        if request.url.endswith("/events"):
            headers = request.all_headers()
            if (headers.get("authorization") != "Bearer " + token
                    or headers.get("accept") != "text/event-stream"):
                errors.append("unauthorized_stream")
            cursors.append(int(headers["last-event-id"]))

    page.on("request", inspect)
    page.on("pageerror", lambda _: errors.append("script_error"))
    # A browser transport fault, not a synthetic server response. Keep JSON reachable.
    page.add_init_script("""(() => {
      const real = window.fetch;
      window.fetch = (url, opts) => {
        if (!String(url).endsWith('/events')) return real(url, opts);
        const cut = new AbortController();
        window.cutStream = () => cut.abort();
        return real(url, {...opts, signal:AbortSignal.any([opts.signal, cut.signal])});
      };
    })()""")
    page.goto(peer.origin)
    page.fill("#token-input", token)
    page.click("#login-button")
    page.select_option("#issue", "23")
    worker = [sys.executable, str(APP), "worker", "--data-dir", root]
    stream = "#stream-state[data-mode="
    with recording(page, output) as hold:
        hold()
        with page.expect_response(lambda r: r.request.method == "POST") as created:
            page.click("#submit-task")
        path = "/api/workflows/" + created.value.json()["id"]

        def detail():
            status, _, row = peer.request("GET", path, token=token)
            require(status == 200, "detail_unavailable")
            return row

        page.locator(stream + "live]").wait_for()
        hold()
        with running(worker, token):
            page.locator('#task-detail[data-status="proposing"]').wait_for()
            hold()
            page.evaluate("window.cutStream()")
            page.locator(stream + "fallback]").wait_for()
            capture(page, token, output, "fallback")
            hold()
            page.locator(stream + "live]").wait_for()
            hold()
            print("resumed", cursors, flush=True)
            for label in ("检索完成", "已读取匹配内容"):
                page.locator(".timeline").get_by_text(label).first.wait_for(timeout=140000)
                hold()
                print(label, flush=True)
            page.locator('#deny-button, #stream-state[data-mode="done"]').first.wait_for(timeout=140000)
            require(page.locator("#deny-button").count(), "review_not_reached")
            first = detail()
            capture(page, token, output, "review")
            hold(2)
        with running(worker, token):
            hold(2)
            require(first == detail(), "pending_review_changed")
            page.click("#deny-button")
            page.locator('#task-detail[data-status="denied"]').wait_for()
            page.click("#trace-toggle")
            page.locator("#download-trace").wait_for()
            last = detail()
            trace = peer.request("GET", path + "/trace", token=token)[2]
            statuses = [e["status"] for e in last["events"]]
            require(page.locator(".timeline li").count() == len(statuses), "timeline_count")
            capture(page, token, output, "denied")
            hold(2)
            page.set_viewport_size({"width": 390, "height": 844})
            capture(page, token, output, "mobile")
            require(not errors and writes == ["workflows", "decision"], "unexpected_browser_activity")
            require(cursors[:2] == [1, 2] and cursors == sorted(cursors), "cursor_drift")
            require(statuses == ["queued", "proposing", "search", "read", "awaiting_edit",
                                 "editing", "denied"], "event_order")
            require(trace["dispatches"] == 0 and trace["receipts"] == 1
                    and first["provider_attempts"] == last["provider_attempts"] == 3, "duplicate_work")
            return dict(cursors=cursors, posts=writes, events=statuses, review_stable=True,
                        model_calls=last["provider_attempts"], tokens=last["total_tokens"],
                        dispatches=trace["dispatches"], decisions=trace["receipts"],
                        fault="abort_browser_sse_fetch", mode="local_agent", status="passed")


def main():
    from playwright.sync_api import sync_playwright
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", required=True, type=Path)
    parser.add_argument("--hermes-python", required=True, type=Path)
    parser.add_argument("--image-id", required=True)
    parser.add_argument("--test-image-id", required=True)
    parser.add_argument("--chromium", default="/usr/bin/google-chrome")
    args = parser.parse_args()
    args.output.mkdir(mode=0o700)
    with tempfile.TemporaryDirectory() as temp:
        root = Path(temp) / "state"
        secret = Path(temp) / "token"
        subprocess.run([sys.executable, str(APP), "init", "--data-dir", root, "--agent",
                        "--token-file", secret, "--image-id", args.image_id,
                        "--test-image-id", args.test_image_id, "--hermes-python", args.hermes_python],
                       check=True, stdout=subprocess.DEVNULL)
        token = secret.read_text().strip()
        with socket.socket() as sock:
            sock.bind(("127.0.0.1", 0))
            peer = HTTPPeer(sock.getsockname()[1])
        with sync_playwright() as playwright, server(peer, root, token):
            with playwright.chromium.launch(executable_path=args.chromium, args=[
                "--disable-background-networking", "--disable-sync",
                "--host-resolver-rules=MAP * ~NOTFOUND, EXCLUDE 127.0.0.1",
            ]) as browser:
                page = browser.new_page(viewport={"width": 1440, "height": 960}, service_workers="block")
                report = exercise(page, peer, token, root, args.output)
        (args.output / "browser.json").write_text(json.dumps(report, indent=2) + "\n")


if __name__ == "__main__":
    main()
