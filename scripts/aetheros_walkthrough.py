"""Offline, automated walkthrough only. Never interpret these timings as a user study."""

import argparse
from concurrent.futures import ThreadPoolExecutor
from hashlib import sha256
import json
from pathlib import Path
import socket
import subprocess
import sys
import tempfile
from time import monotonic
from unittest.mock import patch


sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from aetheros.approvals.cli import open_credentials
from aetheros.integrations.hermes.completion import MODEL, Provider
from aetheros.ledger.models import canonical_json
from aetheros.workbench.host import Workbench
from aetheros.workbench.worker import Worker
from scripts.aetheros_verify_patch import restore, verify
from scripts.aetheros_workbench_probe import APP, HTTPPeer, capture, require, running, server, verify_git
from scripts.ci.github_fixture import GitHubFixture

ROOT = Path(__file__).resolve().parents[1]
CASES = ROOT / "evals/review/v1.json"
HUMAN = dict(participants=0, misclicks=None, help_requests=None, wait_ms=None, completion_ms=None)


def elapsed(start):
    return round(1000 * (monotonic() - start))


def digest(text):
    return sha256(text.encode()).hexdigest()


class Walk:
    def __init__(self, page, peer, token, output):
        self.page, self.peer, self.token, self.output = page, peer, token, output
        self.posts = []
        self.errors = []

        def inspect(request):
            if not request.url.startswith(peer.origin + "/") or token in request.url:
                self.errors.append("unexpected_url")
            if request.method == "POST":
                self.posts.append(request.url.rsplit("/", 1)[-1])

        page.on("request", inspect)
        page.on("pageerror", lambda _: self.errors.append("script_error"))
        page.goto(peer.origin)
        page.fill("#token-input", token)
        page.click("#login-button")
        page.locator("#issue").wait_for()

    def post(self, button, path):
        with self.page.expect_response(
            lambda r: r.request.method == "POST" and r.url == self.peer.origin + path
        ) as response:
            self.page.click(button)
        require(response.value.ok, "post_failed")
        return response.value.json()

    def get(self, suffix=""):
        code, _, row = self.peer.request("GET", self.path + suffix, token=self.token)
        require(code == 200, "get_failed")
        return row

    def submit(self, number):
        if not self.page.is_visible("#issue"):
            self.page.click("#new-task")
        self.page.select_option("#issue", str(number))
        self.start = monotonic()
        job = self.post("#submit-task", "/api/workflows")
        self.path = "/api/workflows/" + job["id"]
        self.selector = f'#task-detail[data-workflow-id="{job["id"]}"]'
        require(job["issue_number"] == number, "unexpected_issue")
        self.page.locator(self.selector).wait_for()
        return job["id"]

    def wait(self, status):
        self.page.locator(self.selector + f'[data-status="{status}"]').wait_for(timeout=155000)
        job = self.get()
        require(job["status"] == status, "state_drift")
        return job

    def review(self, stage):
        job = self.wait("awaiting_" + stage)
        self.url = "/api/reviews/" + job["review_id"]
        page = self.page
        toggle = page.get_by_text("完整审批内容与核验摘要", exact=True)
        toggle.click()
        rendered = json.loads(page.locator("#review-detail > details[open] pre").text_content())
        toggle.click()
        code, _, saved = self.peer.request("GET", self.url, token=self.token)
        require(code == 200 and saved == rendered and saved["status"] == "pending", "unbound_review")
        if stage == "edit":
            require(page.locator("#diff").text_content() == saved["details"]["diff"], "wrong_diff")
        return saved

    def decide(self, saved, approve):
        result = self.post("#approve-button" if approve else "#deny-button", self.url + "/decision")
        require(result["status"] == ("approved" if approve else "denied")
                and result["review_digest"] == saved["review_digest"], "wrong_decision")

    def shot(self, name):
        return capture(self.page, self.token, self.output, name)

    def download(self, button, suffix):
        with self.page.expect_download() as pending:
            self.page.click(button)
        item = pending.value
        data = json.loads(item.path().read_bytes())
        item.delete()
        require(data == self.get(suffix), "download_drift")
        return data


def delivery(walk, root, image):
    """Browser independently approves each step and records acceptance only after verification."""
    walk.submit(13)
    edit = walk.review("edit")
    first_ms = elapsed(walk.start)
    shots = {"edit": walk.shot("edit")}
    walk.decide(edit, True)
    test = walk.review("test")
    require(test["details"]["backend"]["network"] == "none", "network_enabled")
    walk.decide(test, True)
    review = walk.review("delivery")
    require(review["details"]["draft"], "not_local_draft")
    walk.decide(review, True)
    job = walk.wait("published")
    artifact = walk.download("#download-patch", "/patch")
    to_download_ms = elapsed(walk.start)
    _, replacement = restore(artifact)
    require(artifact["source_sha256"] == verify_git(root, job, replacement)
            and artifact["snapshot_digest"] == test["details"]["snapshot_digest"]
            and artifact["draft_commit"] == job["draft_commit"] == review["details"]["commit_sha"]
            and artifact["test_evidence_digest"] == job["rounds"][-1]["evidence_digest"],
            "wrong_artifact")
    begin = monotonic()
    checks = verify(artifact, image)
    verify_ms = elapsed(begin)
    require(all(checks[name]["status"] == "passed" for name in ("development", "independent")),
            "clean_check_failed")
    walk.page.select_option("#acceptance-reason", "accepted")
    verdict = walk.post("#save-acceptance", walk.path + "/feedback")
    walk.page.locator(".acceptance p", has_text="接受补丁").wait_for()
    require(verdict["feedback"]["reason"] == "accepted" and walk.get()["feedback"] == verdict["feedback"],
            "feedback_lost")
    walk.page.click("#trace-toggle")
    trace = walk.download("#download-trace", "/trace")
    require(trace["receipts"] == trace["dispatches"] == 3 and trace["mode"] == "local_agent"
            and walk.posts == ["workflows", "decision", "decision", "decision", "feedback"],
            "unexpected_dispatch")
    total = elapsed(walk.start)
    shots["accepted"] = walk.shot("accepted")
    return dict(issue=13, state="published", delivery="local_git_fixture", verdict="scripted_accept",
                script_ms=dict(to_review=first_ms, to_download=to_download_ms, verify=verify_ms,
                               to_feedback_and_trace=total),
                ledger=trace["totals"], receipts=trace["receipts"], dispatches=trace["dispatches"],
                checks=checks, patch_sha256=artifact["patch_sha256"], screenshots=shots)


def fixture(candidate):
    """Replace only the completion in the separate, offline control worker."""
    async def respond(body):
        prompt = json.loads(json.loads(body)["messages"][-1]["content"])
        answer = dict(prompt["reply"], replacement=candidate, explanation="Scripted review control.")
        return canonical_json({"model": MODEL, "choices": [{
            "finish_reason": "stop", "message": {"role": "assistant", "content": canonical_json(answer)},
        }]}).encode()
    return Provider(respond)


def controls(walk, root):
    rows = []
    shots = {}
    store, credentials = open_credentials(root)
    with store, ThreadPoolExecutor(max_workers=1) as pool:
        worker = Worker(Workbench(root, credentials), GitHubFixture)
        require(not worker.host.local_model, "fixture_only")

        def advance(identifier):
            # The Playwright event loop and synchronous worker run on different threads.
            for _ in range(2):
                require(pool.submit(worker.step, identifier).result(timeout=90), "worker_stopped")

        for i, case in enumerate(json.loads(CASES.read_bytes())):
            width = 390 if i % 4 in (1, 2) else 1440
            walk.page.set_viewport_size(dict(width=width, height=844 if width == 390 else 960))
            identifier = walk.submit(case["issue"])
            with patch("aetheros.workbench.worker._provider", return_value=fixture(case["candidate"])):
                advance(identifier)
            review = walk.review("edit")
            details = review["details"]
            require(details["replacement"] == case["candidate"]
                    and details["after_digest"] == digest(case["candidate"])
                    and details["before_digest"] != details["after_digest"], "control_mismatch")
            banner = walk.page.locator("#review-detail .unchanged-warning")
            shown = banner.is_visible()
            if shown:
                require("语法树" in banner.inner_text()
                        and banner.bounding_box()["y"] < walk.page.locator("#deny-button").bounding_box()["y"],
                        "hint_not_before_decision")
            require(walk.page.locator("#approve-button").is_enabled()
                    and walk.page.locator("#deny-button").is_enabled(), "decision_changed")
            review_ms = elapsed(walk.start)
            if i < 3:
                shots[case["id"]] = walk.shot(case["id"])
            walk.decide(review, False)
            advance(identifier)
            job = walk.wait("denied")
            trace = walk.get("/trace")
            require(not job["draft_commit"] and not job["rounds"][0]["test_status"]
                    and (trace["receipts"], trace["dispatches"]) == (1, 0)
                    and walk.peer.request("GET", walk.path + "/patch", token=walk.token)[0] == 409,
                    "effect_after_denial")
            rows.append(dict(id=case["id"], issue=case["issue"], width=width,
                             before=details["before_digest"], after=details["after_digest"],
                             diff_sha256=digest(details["diff"]), warning=shown, status=job["status"],
                             to_review_ms=review_ms, elapsed_ms=elapsed(walk.start),
                             proposal_ms=trace["rounds"][0]["proposal"]["elapsed_ms"],
                             decision_wait_ms=trace["rounds"][0]["actions"][0]["review_ms"],
                             receipts=trace["receipts"], dispatches=trace["dispatches"]))
            if i == 0:
                shots["denied"] = walk.shot("denied")
            print(case["id"], "warning" if shown else "no_warning", job["status"], flush=True)
        require(walk.posts == ["workflows", "decision"] * len(rows), "unexpected_post")
    return dict(cases_sha256=sha256(CASES.read_bytes()).hexdigest(), rows=rows, screenshots=shots,
                provider="scripted_fixture", model_calls=0)


def main():
    from playwright.sync_api import sync_playwright
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("mode", choices=("delivery", "controls"))
    parser.add_argument("--output", required=True, type=Path)
    parser.add_argument("--hermes-python", required=True, type=Path)
    parser.add_argument("--image-id", required=True)
    parser.add_argument("--test-image-id", required=True)
    parser.add_argument("--chromium", default="/usr/bin/google-chrome")
    args = parser.parse_args()
    args.output.mkdir(mode=0o700)
    report = dict(mode=args.mode, kind="browser_self_check", human=HUMAN,
                  commit=subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=ROOT, text=True).strip())
    with tempfile.TemporaryDirectory() as folder:
        root, secret = Path(folder) / "state", Path(folder) / "token"
        subprocess.run([sys.executable, str(APP), "init", "--data-dir", root, "--token-file", secret,
                        "--image-id", args.image_id, "--test-image-id", args.test_image_id,
                        "--hermes-python", args.hermes_python, *(["--agent"] if args.mode == "delivery" else [])],
                       stdout=subprocess.DEVNULL, check=True)
        token = secret.read_text().strip()
        with socket.socket() as sock:
            sock.bind(("127.0.0.1", 0))
            peer = HTTPPeer(sock.getsockname()[1])
        with sync_playwright() as p, server(peer, root, token):
            with p.chromium.launch(executable_path=args.chromium, args=[
                "--disable-background-networking", "--disable-sync",
                "--host-resolver-rules=MAP * ~NOTFOUND, EXCLUDE 127.0.0.1",
            ]) as browser:
                page = browser.new_page(viewport=dict(width=1440, height=960), service_workers="block")
                walk = Walk(page, peer, token, args.output)
                if args.mode == "delivery":
                    with running([sys.executable, str(APP), "worker", "--data-dir", root], token):
                        report.update(delivery(walk, root, args.test_image_id))
                else:
                    report.update(controls(walk, root))
                require(not walk.errors and token not in json.dumps(report), "browser_error")
                report["browser"] = browser.version
                page.click("#logout-button")
                require(not page.locator("#task-detail").inner_text(), "logout_failed")
        (args.output / "result.json").write_text(json.dumps(report, indent=2) + "\n")


if __name__ == "__main__":
    main()
