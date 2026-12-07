#!/usr/bin/env python3
"""Real loopback HTTP and Chromium acceptance for the approval console.

Only synthetic workspace reviews are used. The server runs in independent
processes around the production authentication, inbox and decision services.
The fixture rejects every worker invocation, and the probe requires original
files and effect intents to remain unchanged. No provider or model is called.
"""

from __future__ import annotations

import argparse
from datetime import datetime, timezone
import hashlib
import http.client
import json
from pathlib import Path
import socket
import subprocess
import sys
import tempfile
import time
from urllib.parse import urlsplit

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from aetheros.ledger.models import canonical_json  # noqa: E402
from scripts.aetheros_approval_demo import (  # noqa: E402
    ALICE, BEFORE, BOB, XSS_SENTINEL, build_demo_host,
)


def require(condition, code):
    if not condition:
        raise RuntimeError(code)


class HTTPPeer:
    def __init__(self, port):
        self.port = port
        self.origin = f"http://127.0.0.1:{port}"
        self.requests = 0

    def request(self, method, path, *, token=None, payload=None, origin=None):
        headers = {}
        if token is not None:
            headers["Authorization"] = "Bearer " + token
        if payload is not None:
            headers["Content-Type"] = "application/json"
            headers["Origin"] = self.origin if origin is None else origin
        encoded = None if payload is None else json.dumps(payload).encode()
        connection = http.client.HTTPConnection("127.0.0.1", self.port, timeout=5)
        try:
            connection.request(method, path, encoded, headers)
            response = connection.getresponse()
            raw = response.read(1024 * 1024)
            require(not response.read(1), "http_response_exceeded_probe_bound")
            content_type = response.getheader("Content-Type", "")
            body = json.loads(raw) if content_type.startswith("application/json") else raw.decode()
            self.requests += 1
            return response.status, dict(response.getheaders()), body
        finally:
            connection.close()


class ServerProcess:
    def __init__(self, data_dir, port, sensitive_values=()):
        self.data_dir = data_dir
        self.port = port
        self.sensitive_values = tuple(sensitive_values)
        self.process = None
        self.log = None

    def start(self):
        self.log = tempfile.TemporaryFile()
        self.process = subprocess.Popen(
            [sys.executable, str(ROOT / "scripts/aetheros_approval_demo.py"),
             "serve", "--data-dir", str(self.data_dir), "--port", str(self.port)],
            cwd=ROOT, stdin=subprocess.DEVNULL, stdout=self.log, stderr=self.log,
            start_new_session=True,
        )
        peer = HTTPPeer(self.port)
        deadline = time.monotonic() + 20
        while time.monotonic() < deadline:
            require(self.process.poll() is None, "approval_server_exited_during_startup")
            try:
                if peer.request("GET", "/")[0] == 200:
                    return
            except (ConnectionError, OSError, http.client.HTTPException):
                pass
            time.sleep(0.05)
        raise RuntimeError("approval_server_start_timeout")

    def stop(self):
        if self.process is None:
            return
        process = self.process
        self.process = None
        try:
            if process.poll() is None:
                process.terminate()
                try:
                    process.wait(timeout=8)
                except subprocess.TimeoutExpired:
                    process.kill()
                    process.wait(timeout=5)
                    raise RuntimeError("approval_server_required_forced_termination") from None
            require(process.returncode in (0, -15), "approval_server_exit_unconfirmed")
            if self.log is not None:
                self.log.seek(0)
                output = self.log.read(2 * 1024 * 1024 + 1)
                require(len(output) <= 2 * 1024 * 1024, "server_log_exceeded_probe_bound")
                require(all(value.encode() not in output for value in self.sensitive_values),
                        "credential_entered_server_log")
        finally:
            if self.log is not None:
                self.log.close()
                self.log = None


def _decision(view, decision):
    return {key: view[key] for key in ("request_id", "action_digest", "review_digest")} | {
        "decision": decision,
    }


def _assert_decision_message(page, decision):
    label = "批准" if decision == "approved" else "拒绝"
    expected = label + "已记录。本次审批未启动执行，后续执行状态由任务主机确认。"
    require(page.locator("#decision-note").inner_text() == expected,
            "approval_history_claimed_current_execution_state")


def _assert_no_execution(host, tokens):
    records = host.configuration["reviews"]
    events = []
    for item in records:
        require((host.root / "workspace" / item["path"]).read_text() == BEFORE,
                "approval_changed_source_file")
        effect = host.store.verify_stream("effect:" + item["effect_id"])
        require(len(effect) == 1 and effect[0].event_type == "effect.intent_recorded",
                "approval_granted_or_consumed_execution_authority")
        events.extend(effect)
        events.extend(host.store.verify_stream("task:" + item["task_id"]))
    require(not (host.root / "worker-invocation-attempt").exists(), "approval_invoked_worker")
    serialized = "\n".join(canonical_json(event.payload) for event in events)
    require(all(token not in serialized for token in tokens), "credential_entered_source_ledger")
    require("SYNTHETIC_APPROVAL_SOURCE" not in serialized, "source_entered_task_ledger")
    for path in (host.root / "ledger.sqlite", host.root / "ledger.sqlite-wal"):
        if path.exists():
            raw = path.read_bytes()
            require(all(token.encode() not in raw for token in tokens), "credential_entered_ledger_database")


def _browser_accept(peer, tokens, reviews, screenshot, checks, executable=None):
    from playwright.sync_api import sync_playwright

    blocked = []
    page_errors = []
    with sync_playwright() as playwright:
        browser = playwright.chromium.launch(executable_path=executable)
        context = browser.new_context(viewport={"width": 1440, "height": 1050})

        def constrain_request(route):
            value = urlsplit(route.request.url)
            if value.scheme == "http" and value.netloc == f"127.0.0.1:{peer.port}":
                route.continue_()
            else:
                blocked.append(value.scheme + "://" + value.netloc)
                route.abort()

        context.route("**/*", constrain_request)
        page = context.new_page()
        page.on("pageerror", lambda error: page_errors.append(type(error).__name__))
        page.goto(peer.origin)
        page.get_by_test_id("token-input").fill(tokens["alice"])
        page.get_by_test_id("login-button").click()
        page.get_by_test_id("identity").filter(has_text=ALICE).wait_for()
        require(page.get_by_test_id("token-input").input_value() == "", "token_input_not_cleared")
        listing = page.get_by_test_id("review-list")
        require("BOB_PRIVATE_REVIEW_SENTINEL" not in listing.inner_text(), "cross_owner_browser_list")
        page.locator(f'[data-review-id="{reviews["approve"]}"]').click()
        detail = page.get_by_test_id("review-detail")
        primary = page.get_by_test_id("decision-content")
        primary.get_by_text("return a + b", exact=False).first.wait_for()
        rendered = primary.inner_text()
        require(XSS_SENTINEL in rendered and "return a - b" in rendered
                and "return a + b" in rendered, "full_review_diff_not_visible")
        require(detail.locator("img, script, iframe").count() == 0
                and not page.evaluate("Boolean(window.__aetherosXss)"), "review_text_executed_html")
        checks.append("chromium_owner_login_and_full_text_diff")
        checks.append("untrusted_review_markup_remains_text")

        page.get_by_test_id("approve-button").click()
        page.get_by_test_id("status-message").filter(has_text="批准已记录").wait_for()
        require(page.get_by_test_id("approve-button").is_disabled(), "approved_review_still_actionable")
        _assert_decision_message(page, "approved")
        status, _, view = peer.request("GET", "/api/reviews/" + reviews["approve"], token=tokens["alice"])
        require(status == 200 and view["status"] == "approved", "browser_approval_not_durable")
        require(all(value in primary.inner_text() for value in (
            view["details"]["goal"], view["details"]["path"], view["details"]["diff"].rstrip("\n"),
        )), "primary_review_lost_goal_path_or_full_diff")
        checks.append("chromium_approval_records_without_execution")
        screenshot.parent.mkdir(parents=True, exist_ok=True)
        require(all(token not in page.content() for token in tokens.values()), "token_in_browser_markup")
        technical = page.get_by_test_id("technical-details")
        require(technical.get_attribute("open") is None, "technical_review_not_initially_collapsed")
        page.screenshot(path=str(screenshot), full_page=True)
        technical.locator("summary").first.click()
        original = page.get_by_test_id("original-review-content")
        original.wait_for(state="visible")
        original_text = original.inner_text()
        require(all(value in original_text for value in (
            view["details"]["replacement"].rstrip("\n"), view["details"]["scope"]["principal_id"],
            view["details"]["workspace"]["root"], view["details"]["tool"]["name"],
        )), "collapsed_review_lost_original_details")
        require(all(view[field] in technical.inner_text() for field in (
            "request_id", "action_digest", "review_digest",
        )), "collapsed_review_lost_decision_binding")

        page.locator(f'[data-review-id="{reviews["deny"]}"]').click()
        page.get_by_test_id("deny-button").click()
        page.get_by_test_id("status-message").filter(has_text="拒绝已记录").wait_for()
        require(page.get_by_test_id("deny-button").is_disabled(), "denied_review_still_actionable")
        _assert_decision_message(page, "denied")
        checks.append("chromium_denial_records_without_execution")

        page.get_by_test_id("logout-button").click()
        require("return a + b" not in page.content() and ALICE not in page.get_by_test_id("identity").inner_text(),
                "logout_retained_private_review")
        require(page.evaluate("localStorage.length === 0 && sessionStorage.length === 0")
                and not context.cookies(), "credential_persisted_in_browser_storage")
        page.get_by_test_id("token-input").fill(tokens["bob"])
        page.get_by_test_id("login-button").click()
        page.get_by_test_id("identity").filter(has_text=BOB).wait_for()
        page.locator(f'[data-review-id="{reviews["other"]}"]').wait_for()
        require(page.locator(f'[data-review-id="{reviews["approve"]}"]').count() == 0,
                "second_user_observed_first_user_review")
        page.locator(f'[data-review-id="{reviews["other"]}"]').click()
        page.get_by_test_id("review-detail").get_by_text("BOB_PRIVATE_REVIEW_SENTINEL", exact=False).first.wait_for()
        page.get_by_test_id("logout-button").click()
        require("BOB_PRIVATE_REVIEW_SENTINEL" not in page.content(), "logout_retained_second_user_data")
        page.reload()
        page.get_by_test_id("login-button").wait_for()
        require(page.get_by_test_id("token-input").input_value() == "", "reload_restored_token")
        checks.append("chromium_owner_switch_and_logout_clear_private_state")
        require(not blocked and not page_errors, "unexpected_browser_request_or_script_error")
        version = browser.version
        context.close()
        browser.close()
        return version


def _browser_readback(peer, token, review_id, checks, executable=None):
    from playwright.sync_api import sync_playwright

    with sync_playwright() as playwright:
        browser = playwright.chromium.launch(executable_path=executable)
        page = browser.new_page()
        page.goto(peer.origin)
        page.get_by_test_id("token-input").fill(token)
        page.get_by_test_id("login-button").click()
        page.get_by_test_id("identity").filter(has_text=ALICE).wait_for()
        page.locator(f'[data-review-id="{review_id}"]').click()
        page.get_by_test_id("review-detail").get_by_text("已批准", exact=True).wait_for()
        require(page.get_by_test_id("approve-button").is_disabled(), "restart_reopened_decided_review")
        require("已批准" in page.get_by_test_id("review-detail").inner_text(), "restart_lost_browser_decision")
        _assert_decision_message(page, "approved")
        page.get_by_test_id("logout-button").click()
        browser.close()
    checks.append("chromium_reauth_after_process_restart_reads_same_decision")


def run_probe(*, screenshot: Path, http_only: bool = False, chromium_executable=None):
    checks = []
    browser_version = None
    with tempfile.TemporaryDirectory(prefix="aetheros-approval-probe-") as directory:
        data_dir = Path(directory) / "private-host"
        host = build_demo_host(data_dir, initialize=True)
        reviews = host.reviews
        tokens = {label: (data_dir / (label + ".token")).read_text().strip()
                  for label in ("alice", "bob")}
        credential_ids = dict(host.configuration["credential_ids"])
        _assert_no_execution(host, tokens.values())
        host.close()
        with socket.socket() as endpoint:
            endpoint.bind(("127.0.0.1", 0))
            port = endpoint.getsockname()[1]
        peer = HTTPPeer(port)
        server = ServerProcess(data_dir, port, tokens.values())
        try:
            server.start()
            require(peer.request("GET", "/api/reviews")[0] == 401, "anonymous_review_access")
            require(peer.request("GET", "/api/me", token="invalid")[0] == 401, "invalid_token_accepted")
            checks.append("real_http_requires_valid_bearer")
            status, headers, identity = peer.request("GET", "/api/me", token=tokens["alice"])
            require(status == 200 and identity["owner_id"] == ALICE
                    and identity["credential_id"] == credential_ids["alice"], "authenticated_identity_mismatch")
            require(any(key.lower() == "cache-control" and "no-store" in value
                        for key, value in headers.items()), "private_response_cacheable")
            status, _, listing = peer.request("GET", "/api/reviews", token=tokens["alice"])
            require(status == 200 and {item["review_id"] for item in listing["reviews"]}
                    == {reviews["approve"], reviews["deny"]}, "owner_inbox_filter_failed")
            status, _, other = peer.request("GET", "/api/reviews/" + reviews["other"], token=tokens["bob"])
            require(status == 200 and other["owner_id"] == BOB, "second_owner_review_missing")
            private_path = "/api/reviews/" + reviews["other"]
            require(peer.request("GET", private_path, token=tokens["alice"])[0] == 404,
                    "cross_owner_detail_access")
            require(peer.request("POST", private_path + "/decision", token=tokens["alice"],
                                 payload=_decision(other, "approved"))[0] == 404, "cross_owner_approval")
            checks.append("real_http_owner_isolation_before_private_details")

            own_path = "/api/reviews/" + reviews["approve"]
            status, _, own = peer.request("GET", own_path, token=tokens["alice"])
            require(status == 200 and own["status"] == "pending", "pending_review_missing")
            exact = _decision(own, "approved")
            tampered = {**exact, "action_digest": "sha256:" + "0" * 64}
            require(peer.request("POST", own_path + "/decision", token=tokens["alice"],
                                 payload=tampered)[0] == 409, "changed_action_approved")
            require(peer.request("POST", own_path + "/decision", token=tokens["alice"],
                                 payload={**exact, "owner_id": BOB})[0] == 400, "client_owner_field_accepted")
            require(peer.request("POST", own_path + "/decision", token=tokens["alice"],
                                 payload=exact, origin="https://attacker.invalid")[0] == 403,
                    "cross_origin_decision_accepted")
            checks.append("real_http_rejects_changed_action_owner_field_and_origin")

            if http_only:
                require(peer.request("POST", own_path + "/decision", token=tokens["alice"],
                                     payload=exact)[0] == 200, "http_approval_failed")
                _, _, deny = peer.request("GET", "/api/reviews/" + reviews["deny"], token=tokens["alice"])
                require(peer.request("POST", "/api/reviews/" + reviews["deny"] + "/decision",
                                     token=tokens["alice"], payload=_decision(deny, "denied"))[0] == 200,
                        "http_denial_failed")
                checks.append("http_approve_and_deny_recorded")
            else:
                browser_version = _browser_accept(peer, tokens, reviews, screenshot, checks, chromium_executable)

            require(peer.request("POST", own_path + "/decision", token=tokens["alice"],
                                 payload=exact)[0] == 200, "same_decision_retry_not_idempotent")
            require(peer.request("POST", own_path + "/decision", token=tokens["alice"],
                                 payload={**exact, "decision": "denied"})[0] == 409,
                    "conflicting_decision_replaced_original")
            decisions = {}
            for key, expected in (("approve", "approved"), ("deny", "denied")):
                status, _, view = peer.request("GET", "/api/reviews/" + reviews[key], token=tokens["alice"])
                require(status == 200 and view["status"] == expected, "durable_decision_not_visible")
                decisions[key] = view
            checks.append("same_decision_retry_and_conflicting_decision_boundary")
            server.stop()

            host = build_demo_host(data_dir)
            _assert_no_execution(host, tokens.values())
            for item in host.configuration["reviews"]:
                events = host.store.verify_stream("task:" + item["task_id"])
                expected_count = 0 if item["key"] == "other" else 1
                require(sum(event.event_type == "workspace.approval_decided" for event in events)
                        == expected_count, "source_decision_not_exactly_once")
            host.close()
            checks.append("decisions_leave_original_files_and_unpermitted_effects_unchanged")
            server.start()
            status, _, restored_identity = peer.request("GET", "/api/me", token=tokens["alice"])
            require(status == 200 and restored_identity == identity, "restart_changed_credential_or_expiry")
            for key, original in decisions.items():
                status, _, restored = peer.request("GET", "/api/reviews/" + reviews[key], token=tokens["alice"])
                require(status == 200 and all(restored[field] == original[field] for field in (
                    "review_id", "request_id", "action_digest", "review_digest", "status",
                )), "restart_lost_original_review_identity")
            checks.append("independent_server_process_restart_preserves_identity_and_decisions")
            if not http_only:
                _browser_readback(peer, tokens["alice"], reviews["approve"], checks, chromium_executable)
            host = build_demo_host(data_dir)
            host.credentials.revoke(credential_ids["bob"])
            host.close()
            require(peer.request("GET", "/api/me", token=tokens["bob"])[0] == 401,
                    "server_accepted_revoked_credential")
            checks.append("live_server_observes_host_credential_revocation")
            server.stop()
            host = build_demo_host(data_dir)
            _assert_no_execution(host, tokens.values())
            host.close()
        finally:
            server.stop()
        report = {
            "version": 1, "status": "passed", "checks_passed": len(checks), "checks": checks,
            "scope": "authenticated approval of synthetic workspace proposals",
            "real_http": True, "http_requests": peer.requests,
            "browser_exercised": not http_only, "browser": "Chromium" if not http_only else None,
            "browser_version": browser_version, "server_process_restarts": 1,
            "browser_source": (None if http_only else "explicit-system-executable"
                               if chromium_executable else "playwright-bundled"),
            "server_shutdown_confirmed": True, "source_decisions": 2,
            "worker_invocation_attempts": 0, "docker_invocations": 0, "real_github_writes": 0,
            "live_provider_calls": 0, "model_calls": 0,
            "hermes_worker_exercised": False, "synthetic_workspace": True,
            "credential_values_in_report": False,
            "python_version": sys.version.split()[0],
            "observed_at": datetime.now(timezone.utc).isoformat(),
        }
        if not http_only:
            report["screenshot_sha256"] = hashlib.sha256(screenshot.read_bytes()).hexdigest()
        require(all(token not in json.dumps(report) for token in tokens.values()), "token_in_public_report")
        return report


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, default=Path("artifacts/approval/approval-browser.json"))
    parser.add_argument("--screenshot", type=Path, default=Path("artifacts/approval/approval-console.png"))
    parser.add_argument("--http-only", action="store_true", help="Explicit local HTTP-only smoke; never substitutes for browser CI")
    parser.add_argument("--chromium-executable", help="Explicit existing local browser; CI uses the pinned Playwright browser")
    args = parser.parse_args()
    try:
        report = run_probe(screenshot=args.screenshot, http_only=args.http_only,
                           chromium_executable=args.chromium_executable)
    except Exception as error:
        report = {"version": 1, "status": "failed", "error_type": type(error).__name__,
                  "code": str(error) if type(error) is RuntimeError else "approval_probe_failed",
                  "browser_exercised": False, "requested_http_only": args.http_only}
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(report, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    print("AETHEROS_APPROVAL_PROBE_REPORT=" + json.dumps(report, sort_keys=True))
    return 0 if report["status"] == "passed" else 1


if __name__ == "__main__":
    raise SystemExit(main())
