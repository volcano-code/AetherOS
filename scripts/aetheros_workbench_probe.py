#!/usr/bin/env python3
"""Drive the offline task workbench through real Chromium and two host processes.

Only the test browser records consent. The probe never supplies an owner,
worker route, command, review or decision directly to the queue. The local
worker uses pinned Hermes and fixture completions or opt-in local Qwen. No model
credential, production repository or GitHub transport is required.
"""

from __future__ import annotations

import argparse
from contextlib import contextmanager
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

from aetheros.evaluation import TASKS  # noqa: E402
from scripts.aetheros_approval_probe import HTTPPeer  # noqa: E402

APP = ROOT / "scripts/aetheros_workbench.py"


class ProbeFailure(RuntimeError):
    """Only fixed diagnostic codes may be shown in a public report."""


def require(condition, code):
    if not condition:
        raise ProbeFailure(code)


def verify_git(root, job, expected):
    """Read the fixture objects independently of the connector and its receipts."""
    git_dir = root / ("git-" + job["id"]) / "objects.git"
    base, draft = job["base_commit"], job["draft_commit"]

    def git(*args):
        return subprocess.run(
            ["git", "--git-dir", git_dir, *args], cwd=root, capture_output=True,
            stdin=subprocess.DEVNULL, check=True, timeout=15,
            env={"PATH": "/usr/local/bin:/usr/bin:/bin", "GIT_CONFIG_GLOBAL": "/dev/null",
                 "GIT_CONFIG_NOSYSTEM": "1", "GIT_NO_REPLACE_OBJECTS": "1", "GIT_TERMINAL_PROMPT": "0"},
        ).stdout

    require(git("rev-list", "--parents", "-1", draft).split() == [draft.encode(), base.encode()],
            "fixture_parent_mismatch")
    require(git("diff-tree", "--no-commit-id", "--name-only", "-r", base, draft) == b"solution.py\n",
            "fixture_unexpected_files")
    solution = git("cat-file", "-p", draft + ":solution.py")
    require(solution == expected.encode(), "fixture_source_mismatch")
    return hashlib.sha256(solution).hexdigest()


@contextmanager
def running(command, token):
    """Keep diagnostics private, even if the browser or a service fails."""
    with tempfile.TemporaryFile() as log:
        process = subprocess.Popen(
            command, cwd=ROOT, stdin=subprocess.DEVNULL, stdout=log, stderr=log,
            start_new_session=True,
        )
        try:
            yield process
            require(process.poll() is None, "service_stopped_early")
        finally:
            if process.poll() is None:
                process.terminate()
                try:
                    process.wait(timeout=30)
                except subprocess.TimeoutExpired:
                    process.kill()
                    process.wait(timeout=5)
                    raise ProbeFailure("forced_shutdown") from None
            log.seek(0)
            data = log.read(2 * 1024 * 1024 + 1)
            require(len(data) <= 2 * 1024 * 1024, "log_limit")
            require(token.encode() not in data, "credential_logged")
            require(process.returncode in (-15, 0), "service_error")


@contextmanager
def server(peer, root, token, *, project=None):
    args = [sys.executable, str(APP), "serve", "--data-dir", root, "--port", str(peer.port)]
    if project is not None:
        repository, contract = project
        args.extend(["--repository", repository, "--delivery-contract", contract])
    with running(args, token) as process:
        end = time.monotonic() + 20
        while time.monotonic() < end:
            require(process.poll() is None, "http_start_failed")
            try:
                if peer.request("GET", "/")[0] == 200:
                    break
            except (OSError, http.client.HTTPException):
                pass
            time.sleep(0.05)
        else:
            raise ProbeFailure("http_start_timeout")
        yield


def capture(page, token, folder, name):
    state = page.evaluate("""() => [
        location.href, document.body.innerText,
        [...document.querySelectorAll('input,textarea')].map(e => e.value),
        JSON.stringify(localStorage), JSON.stringify(sessionStorage)
    ]""")
    require(token not in page.content() and token not in json.dumps(state),
            "credential_exposed_in_browser")
    require(not page.context.cookies(), "unexpected_browser_cookie")
    require(page.evaluate("document.documentElement.scrollWidth <= innerWidth + 1"),
            "workbench_viewport_overflow")
    folder.mkdir(parents=True, exist_ok=True)
    image = page.screenshot(full_page=True, animations="disabled")
    with (folder / (name + ".png")).open("xb") as target:
        target.write(image)
    return hashlib.sha256(image).hexdigest()


def exercise(args, root, token, peer, browser, report):
    context = browser.new_context(viewport={"width": 1440, "height": 1000}, service_workers="block")
    checks, screenshots = report["checks"], report["screenshots"]
    violations = []
    writes = []

    def restrict(route):
        request = route.request
        address = urlsplit(request.url)
        if (address.scheme != "http" or address.netloc != f"127.0.0.1:{peer.port}"
                or token in request.url or token in (request.post_data or "")):
            violations.append("forbidden_request")
            route.abort()
            return
        if request.method == "POST":
            writes.append(address.path)
        route.continue_()

    def no_sockets(ws):
        violations.append("websocket")
        ws.close()

    context.route("**/*", restrict)
    context.route_web_socket("**/*", no_sockets)
    page = context.new_page()
    page.on("pageerror", lambda _: violations.append("script_error"))
    page.on("console", lambda msg: violations.append("credential_logged") if token in msg.text else None)
    page.set_default_timeout(15_000)
    worker = [sys.executable, str(APP), "worker", "--data-dir", root]

    def get(path):
        status, headers, value = peer.request("GET", path, token=token)
        require(status == 200 and "no-store" in headers.get("cache-control", ""),
                "private_http_read_failed")
        return value

    def export_trace(path, job, count, dispatched):
        trace = get(path + "/trace")
        raw = json.dumps(trace)
        require(trace["mode"] == ("local_agent" if args.agent else "local_qwen" if args.local_qwen else "offline_fixture") and trace["status"] == job["status"]
                and (trace["receipts"], trace["dispatches"]) == (count, dispatched)
                and all(r["proposal"]["model_session"] for r in trace["rounds"])
                and all(v not in raw for v in (job["id"], token, "solution.py",
                        *[e["receipt_id"] for e in job["events"] if "receipt_id" in e])),
                "incorrect_trace")
        require(page.locator("#trace-toggle").count() == 1, "missing_trace_button")
        page.locator("#trace-toggle").click()
        page.locator("#download-trace").wait_for()
        require(page.locator(".trace-action").count() == count, "incorrect_trace_rows")
        with page.expect_download() as pending:
            page.locator("#download-trace").click()
        download = pending.value
        require(download.suggested_filename == "aetheros-trace.json"
                and json.loads(download.path().read_text(encoding="utf-8")) == trace,
                "trace_download_mismatch")
        download.delete()
        screenshots["trace-" + job["status"]] = capture(
            page, token, args.screenshots, "trace-" + job["status"],
        )
        report.setdefault("offline_traces", {})[job["status"]] = trace

    def login():
        field = page.locator("#token-input")
        field.wait_for()
        require(field.input_value() == "", "credential_survived_reload")
        field.fill(token)
        page.locator("#login-button").click()
        page.locator("#logout-button").wait_for()
        page.locator('#issue option[value="15"]').wait_for(state="attached")
        require(not field.count() or field.input_value() == "", "credential_input_not_cleared")

    def post(selector, path):
        with page.expect_response(
            lambda r: r.request.method == "POST" and r.url == peer.origin + path,
        ) as pending:
            page.locator(selector).click()
        require(pending.value.ok, "browser_post_failed")
        return pending.value.json()

    def create(number):
        if not page.locator("#issue").is_visible():
            page.locator("#new-task").click()
        page.select_option("#issue", str(number))
        created = post("#submit-task", "/api/workflows")
        require(created["issue_number"] == number, "wrong_issue_submitted")
        path = "/api/workflows/" + created["id"]
        page.locator(f'#task-detail[data-workflow-id="{created["id"]}"]').wait_for()
        return path

    def status(path, expected, number=None):
        report["stage"] = expected + (f"_{number}" if number else "")
        selector = f'#task-detail[data-workflow-id="{path.split("/")[-1]}"][data-status="{expected}"]'
        if number is not None:
            selector += f'[data-round="{number}"]'
        if args.agent:
            terminal = ",".join(f'#task-detail[data-workflow-id="{path.split("/")[-1]}"][data-status="{state}"]'
                                for state in ("blocked", "unknown", "failed", "exhausted"))
            page.locator(selector + "," + terminal).first.wait_for(timeout=330_000)
            if not page.locator(selector).count():
                row = get(path)
                report["unexpected"] = {k: row[k] for k in ("status", "reason", "rounds", "agent_rounds")}
                raise ProbeFailure("unexpected_terminal_state")
        else:
            page.locator(selector).wait_for(timeout=150_000)
        job = get(path)
        require(job["status"] == expected and (number is None or job["round"] == number),
                "ui_http_state_mismatch")
        return job

    decisions, snapshots = [], {}

    def review(path, expected, number, *, deny=False):
        job = status(path, "awaiting_" + expected, number)
        url = "/api/reviews/" + job["review_id"]
        view = get(url)
        require(view["status"] == "pending" and view["kind"] == {
            "edit": "workspace", "test": "test", "delivery": "github",
        }[expected], "unexpected_pending_review")
        if expected == "edit":
            diff = page.locator("#diff")
            diff.wait_for()
            rendered = diff.text_content()
            require(rendered and rendered == view["details"]["diff"], "review_diff_incomplete")
            if args.agent and job["issue_number"] in (23, 24):
                path_label = page.locator(".citation").inner_text()
                row = job["agent_rounds"][-1]
                require("src/refunds.py" in path_label and "L1–4" in path_label
                        and [s["action"] for s in row["steps"]] == ["search", "read", "propose"]
                        and row["citations"][0]["revision"] == row["revision"]
                        and row["citations"][0]["text"] == page.locator(".source").inner_text(),
                        "unconfirmed_citation")
                report.setdefault("agent_reviews", []).append(row)
            if deny or job["issue_number"] == 13 or args.agent:
                name = "mobile-review" if deny else f"round-{number}-review"
                screenshots[name] = capture(page, token, args.screenshots, name)
        elif expected == "test":
            snapshots[path, number] = view["details"]["snapshot_digest"]
        receipt = post("#deny-button" if deny else "#approve-button", url + "/decision")
        require(receipt["status"] == ("denied" if deny else "approved")
                and receipt["receipt"]["action_digest"] == view["action_digest"]
                and receipt["receipt"]["review_digest"] == view["review_digest"],
                "decision_not_bound_to_review")
        decisions.append(view["action_digest"])
        return view["details"]

    def finish(path, case, expected, *, solution=None):
        count = len(expected)
        delivery = review(path, "delivery", count) if solution else None
        done = status(path, "published" if delivery else "exhausted", count)
        rows = done["rounds"]
        require(done["case_id"] == case and done["provider_attempts"] == count <= 2
                and done["total_tokens"] is None and done["estimated_micro_usd"] is None
                and not done["review_id"], "incorrect_attempt_budget")
        require([(r["test_status"], r["outcome"], r["feedback_codes"]) for r in rows] == expected
                and all(r["snapshot_digest"] == snapshots[path, r["round"]] for r in rows)
                and len({r["evidence_digest"] for r in rows if r["evidence_digest"]}) == count,
                "repair_history_mismatch")
        events = get(path + "/events")["events"]
        require(events == done["events"] and events[-1]["status"] == done["status"]
                and all(e["round"] <= count for e in events)
                and [e["round"] for e in events if e["status"] == "proposing"] == list(range(1, count + 1))
                and [e["round"] for e in events if e["status"] == "testing"] == list(range(1, count + 1)),
                "activity_mismatch")
        summary = {key: done[key] for key in ("issue_number", "status", "provider_attempts",
                                              "base_commit", "draft_commit")}
        summary["rounds"] = [
            {key: row[key] for key in ("round", "test_status", "outcome", "feedback_codes",
                                       "snapshot_digest", "evidence_digest")} for row in rows
        ]
        if delivery:
            require(delivery["draft"] and done["base_commit"] == delivery["plan"]["base"]["commit_sha"]
                    and done["draft_commit"] == delivery["commit_sha"]
                    and delivery["source"]["test_evidence_digest"] == rows[-1]["evidence_digest"]
                    and done["draft_commit"] in page.locator("#task-detail").inner_text()
                    and done["base_commit"] != done["draft_commit"], "incorrect_publication_evidence")
            summary["solution_sha256"] = verify_git(root, done, solution)
        else:
            require(not done["draft_commit"] and not page.locator("#approve-button, #deny-button").count()
                    and not any(e["status"] in {"preparing_delivery", "awaiting_delivery", "delivering"}
                                for e in events), "exhausted_task_reached_delivery")
        report.setdefault("cases", {})[case] = summary
        return done

    report["stage"] = "queued"
    with server(peer, root, token):
        require(peer.request("GET", "/api/workflows")[0] == 401, "anonymous_queue_access")
        page.goto(peer.origin)
        login()
        if args.local_qwen or args.agent:
            from scripts.aetheros_verify_patch import restore, verify
            require(page.locator(".mode").inner_text() == ("本地 Agent" if args.agent else "本地 Qwen3"), "wrong_provider")
            with running(worker, token):
                if args.agent_path == "direct":
                    direct = create(13)
                    row = status(direct, "awaiting_edit", 1)["agent_rounds"][0]
                    report["direct"] = row
                    require([s["action"] for s in row["steps"]] == ["propose"], "not_direct")
                    review(direct, "edit", 1, deny=True)
                    denied = status(direct, "denied")
                    require(not denied["draft_commit"] and not violations and len(writes) == 2
                            and len(decisions) == 1, "browser_boundary_violation")
                    checks.append("direct_proposal")
                    report.update(browser_version=browser.version, confirmed_decisions=1,
                                  browser_posts=len(writes))
                    context.close()
                    return
                delivery_path = args.agent_path != "controls"
                controls = args.agent_path != "delivery"
                if delivery_path:
                    main = create(23 if args.agent else 13)
                    edit = review(main, "edit", 1)
                    review(main, "test", 1)
                    number = 1
                    if args.agent:
                        report["diffs"] = [edit["diff"]]
                        page.wait_for_function("""() => ["awaiting_delivery","awaiting_edit","blocked",
                            "unknown","failed","exhausted"].includes(document.querySelector(
                            '#task-detail')?.dataset.status)""", timeout=330_000)
                        progress = get(main)
                        report["development"] = progress["rounds"]
                        require(progress["status"].startswith("awaiting_"), "no_review_after_development")
                        if progress["status"] == "awaiting_edit":
                            number = 2
                            require(progress["rounds"][0]["outcome"] == "repairable", "invalid_repair")
                            edit = review(main, "edit", number)
                            report["diffs"].append(edit["diff"])
                            review(main, "test", number)
                    delivery = review(main, "delivery", number)
                    job = status(main, "published", number)
                    if args.agent:
                        report["development"] = job["rounds"]
                    require(job["provider_attempts"] == (3 * number if args.agent else 1) and job["total_tokens"] > 0
                            and job["estimated_micro_usd"] is None, "incorrect_usage")
                    require(delivery["commit_sha"] == job["draft_commit"]
                            and delivery["source"]["test_evidence_digest"] == job["rounds"][-1]["evidence_digest"],
                            "delivery_mismatch")
                    with page.expect_download() as pending:
                        page.locator("#download-patch").click()
                    download = pending.value
                    artifact = json.loads(download.path().read_bytes())
                    require(download.suggested_filename == "aetheros-patch.json"
                            and artifact == get(main + "/patch"), "invalid_patch_download")
                    report["artifact"] = artifact
                    require(artifact["draft_commit"] == job["draft_commit"]
                            and artifact["generation"]["usage"]["total_tokens"] == (
                                sum(s["usage"]["total_tokens"] for s in job["agent_rounds"][-1]["steps"])
                                if args.agent else job["total_tokens"])
                            and artifact["snapshot_digest"] == snapshots[main, number], "artifact_mismatch")
                    task, replacement = restore(artifact)
                    require(task.slug == ("refund_east" if args.agent else "config") and edit["diff"] and verify_git(
                        root, job, replacement) == artifact["source_sha256"], "clean_index_mismatch")
                    report["stage"] = "clean_index_dev_recheck"
                    from aetheros.evaluation import grade
                    from aetheros.testing.backend import DockerTestBackend
                    observed = grade(task, replacement, DockerTestBackend(args.test_image_id),
                                     suite="development")
                    require(observed.status == "passed", "clean_development_failed")
                    page.select_option("#acceptance-reason", "accepted")
                    verdict = post("#save-acceptance", main + "/feedback")
                    require(verdict["feedback"]["reason"] == "accepted"
                            and get(main)["feedback"] == verdict["feedback"], "missing_feedback")
                    page.locator(".acceptance p", has_text="接受补丁").wait_for()
                    report["acceptance"] = "accepted_by_browser_fixture"
                    screenshots["published"] = capture(page, token, args.screenshots, "published")
                    export_trace(main, job, 2 * number + 1, 2 * number + 1)
                    checks.append("model_edit_test_delivery_verified")
                if controls:
                    page.set_viewport_size({"width": 390, "height": 844})
                    reject = create(24 if args.agent else 14)
                    review(reject, "edit", 1, deny=True)
                    denied = status(reject, "denied")
                    require(not denied["draft_commit"] and not denied["rounds"][0]["test_status"]
                            and peer.request("GET", reject + "/patch", token=token)[0] == 409,
                            "delivery_after_denial")
                    export_trace(reject, denied, 1, 0)
                    checks.append("denied_no_effects")
                    if args.agent:
                        if delivery_path:
                            east, west = report["agent_reviews"][-2:]
                            require(east["revision"] != west["revision"], "revision_not_changed")
                        missing = create(25)
                        stopped = status(missing, "blocked")
                        row = stopped["agent_rounds"][0]
                        require(stopped["reason"] == "missing_evidence" and not stopped["review_id"]
                                and [s["action"] for s in row["steps"]] == ["search", "stop"]
                                and row["steps"][0]["count"] == 0, "missing_policy_not_stopped")
                        report["missing_policy"] = row
                        screenshots["missing"] = capture(page, token, args.screenshots, "missing")
                        page.set_viewport_size({"width": 1440, "height": 1000})
                        direct = create(13)
                        ready = status(direct, "awaiting_edit", 1)
                        row = ready["agent_rounds"][0]
                        report["direct"] = row
                        require([s["action"] for s in row["steps"]] == ["propose"], "not_direct")
                        post("#deny-button", "/api/reviews/" + ready["review_id"] + "/decision")
                        status(direct, "denied")
                        checks.extend(["policy_denial", "zero_hits_model_stop", "direct_proposal"])
                expected = 2 * number + 1 if delivery_path else 0
                expected += int(controls)
                submissions = int(delivery_path) + (3 if args.agent else 1) * int(controls)
                extra = int(args.agent and controls)
                require(len(writes) == expected + extra + submissions + int(delivery_path)
                        and writes.count("/api/workflows") == submissions, "unexpected_browser_write")
                require(not violations and len(set(decisions)) == expected, "browser_boundary_violation")
                report.update(browser_version=browser.version, confirmed_decisions=expected + extra,
                              browser_posts=len(writes), stage="independent_recheck")
            if delivery_path:
                report["recheck"] = verify(artifact, args.test_image_id)
                require(all(report["recheck"][s]["status"] == "passed"
                            for s in ("development", "independent")), "recheck_failed")
                checks.append("clean_git_index_and_two_offline_grades")
            context.close()
            return
        issues = get("/api/workflows")["issues"]
        options = page.locator("#issue option").evaluate_all(
            "items => items.map(item => [item.value, item.textContent.replace(/ +/g, ' ')])"
        )
        require(len(issues) == 10 and {item["case_id"] for item in issues} == set(TASKS)
                and [item["issue_number"] for item in issues] == list(range(13, 23))
                and options == [[str(item["issue_number"]), f'#{item["issue_number"]} {item["title"]}']
                                for item in issues], "public_development_catalog_mismatch")
        checks.append("browser_lists_only_ten_public_development_tasks")
        cancelled = create(15)
        post("#cancel-task", cancelled + "/cancel")
        require(get(cancelled)["cancel_requested"], "lost_cancellation")
        main = create(13)
        require(status(main, "queued")["round"] == 0, "submission_ran_without_worker")
        checks.append("browser_submission_and_cancel_intent_without_worker")
    with server(peer, root, token):
        page.reload()
        login()
        status(main, "queued")
        checks.append("http_restart_and_reload_require_reauthentication_and_restore_selection")
        with running(worker, token):
            status(main, "awaiting_edit", 1)
        # Confirm the browser decision is durable while there is no executor.
        review(main, "edit", 1)
        require(get(main)["status"] == "awaiting_edit", "approval_dispatched_without_worker")
        checks.append("first_edit_approval_only_records_decision")
        with running(worker, token):
            review(main, "test", 1)
            review(main, "edit", 2)
            review(main, "test", 2)
            done = finish(main, "config", [
                ("failed", "repairable", ["config_preserve_zero"]), ("passed", "passed", []),
            ], solution=TASKS["config"].equivalent)
            require(len(set(decisions)) == 5, "reused_approval")
            screenshots["published"] = capture(page, token, args.screenshots, "published")
            checks.append("worker_restart_five_distinct_decisions_two_tests_and_one_fixture_draft")
            export_trace(main, done, 5, 5)
            checks.append("terminal_trace_download_matches_ledger_after_restart")
            archive = page.locator(".attempt details:has(.receipts)").first
            archive.locator("summary").click()
            archive.locator(".receipts .diff").wait_for()
            require(archive.locator(".receipts strong").count() == 2
                    and archive.locator("button").count() == 0
                    and archive.locator(".diff").text_content() == get(
                        "/api/reviews/" + next(e["receipt_id"] for e in done["events"]
                                               if e["status"] == "editing")
                    )["details"]["diff"], "archived_review_mismatch")
            checks.append("read_only_receipts_and_original_diff_after_delivery")
            stopped = get(cancelled)
            require(stopped["status"] == "cancelled" and not stopped["provider_attempts"]
                    and not stopped["rounds"], "cancelled_task_executed")
            checks.append("queued_cancellation_never_dispatched")
            page.set_viewport_size({"width": 390, "height": 844})
            denied = create(14)
            review(denied, "edit", 1, deny=True)
            rejected = status(denied, "denied")
            require(not rejected["draft_commit"] and not any(
                row["test_status"] for row in rejected["rounds"]
            ), "denied_edit_started_tests_or_delivery")
            checks.append("mobile_denial_without_followup_test_or_delivery")
            export_trace(denied, rejected, 1, 0)
            checks.append("mobile_denial_trace_has_one_receipt_and_no_dispatch")
            page.set_viewport_size({"width": 1440, "height": 1000})
            pagination = create(14)
            review(pagination, "edit", 1)
            review(pagination, "test", 1)
            first = finish(pagination, "pagination", [("passed", "passed", [])],
                           solution=TASKS["pagination"].reference)
            checks.append("pagination_first_round_passed_and_fixture_draft")
            checks.append("both_git_drafts_match_parent_single_file_and_expected_source")
            timezone = create(15)
            for number in (1, 2):
                review(timezone, "edit", number)
                review(timezone, "test", number)
            exhausted = finish(timezone, "timezone", [
                ("failed", "repairable", ["timezone_instant_order"]),
                ("failed", "exhausted", ["timezone_instant_order"]),
            ])
            screenshots["exhausted"] = capture(page, token, args.screenshots, "exhausted")
            require(get(timezone) == exhausted, "exhausted_task_resumed")
            checks.append("timezone_two_failed_rounds_no_third_attempt_or_delivery")
            require(len(decisions) == len(set(decisions)) == 13, "reused_approval")
            require(len(writes) == len(set(writes)) + 4 == 19
                    and writes.count("/api/workflows") == 5, "unexpected_mutation_count")
            require(not violations, "browser_boundary_violation")
            report.update(
                browser_version=browser.version, confirmed_decisions=len(decisions),
                browser_posts=len(writes), server_restarts=1, worker_restarts=1,
                outcomes=[job["status"] for job in (done, rejected, stopped, first, exhausted)],
                config_provider_attempts=done["provider_attempts"],
            )
            checks.append("browser_loopback_only_no_credential_storage_or_script_errors")
        context.close()


def run(args, report):
    from playwright.sync_api import sync_playwright

    with tempfile.TemporaryDirectory(prefix="aetheros-ui-") as tmp:
        root, secret = Path(tmp) / "state", Path(tmp) / "credential"
        init = subprocess.run(
            [sys.executable, str(APP), "init", "--data-dir", root, "--token-file", secret,
             "--image-id", args.image_id, "--test-image-id", args.test_image_id,
             "--hermes-python", args.hermes_python.absolute(),
             *(["--agent"] if args.agent else ["--local-qwen"] if args.local_qwen else [])],
            cwd=ROOT, stdin=subprocess.DEVNULL, capture_output=True, timeout=60,
        )
        require(init.returncode == 0, "initialization_failed")
        token = secret.read_text(encoding="ascii").strip()
        require(token and token.encode() not in init.stdout + init.stderr, "unsafe_credential")
        with socket.socket() as listener:
            listener.bind(("127.0.0.1", 0))
            peer = HTTPPeer(listener.getsockname()[1])
        with sync_playwright() as playwright:
            browser = playwright.chromium.launch(
                executable_path=args.chromium_executable,
                args=["--disable-background-networking", "--disable-sync",
                      "--host-resolver-rules=MAP * ~NOTFOUND, EXCLUDE 127.0.0.1"],
            )
            try:
                exercise(args, root, token, peer, browser, report)
            finally:
                browser.close()
        require(token not in json.dumps(report), "credential_in_report")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--agent-path", choices=("all", "delivery", "controls", "direct"), default="all")
    parser.add_argument("--agent", action="store_true")
    parser.add_argument("--local-qwen", action="store_true")
    parser.add_argument("--image-id", required=True)
    parser.add_argument("--test-image-id", required=True)
    parser.add_argument("--hermes-python", type=Path, default=Path(sys.executable))
    parser.add_argument("--chromium-executable")
    parser.add_argument("--screenshots", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    if args.agent_path != "all" and not args.agent:
        parser.error("--agent-path requires --agent")
    report = {
        "version": 1, "status": "failed", "stage": "init", "checks": [], "screenshots": {},
        "mode": "offline", "provider": "local_agent" if args.agent else "local_qwen" if args.local_qwen else "simulated", "github": "local_git_fixture",
        "approval": "browser_fixture", "live_gate": "not_run",
        "commit": subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=ROOT, text=True).strip(),
        "dirty": bool(subprocess.check_output(
            ["git", "status", "--porcelain", "--", ".", ":(exclude)artifacts"], cwd=ROOT,
        )),
    }
    if args.agent:
        report["agent_path"] = args.agent_path
    try:
        run(args, report)
    except Exception as exc:
        report["error"] = str(exc) if type(exc) is ProbeFailure else type(exc).__name__
    else:
        report.update(status="passed", stage="complete")
    args.output.parent.mkdir(parents=True, exist_ok=True)
    with args.output.open("x", encoding="utf-8") as target:
        json.dump(report, target, indent=2)
        target.write("\n")
    print(report["status"], report["stage"], report.get("error", ""))
    return 0 if report["status"] == "passed" else 1


if __name__ == "__main__":
    raise SystemExit(main())
