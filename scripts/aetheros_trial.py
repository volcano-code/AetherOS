"""One temporary R3 workbench per trial. Only 'check' makes decisions or emits a report."""

import argparse
from contextlib import contextmanager
from hashlib import sha256
import json
from pathlib import Path
import socket
import sys
from tempfile import TemporaryDirectory

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from aetheros.approvals.cli import open_credentials
from aetheros.approvals.models import ApprovalError
from aetheros.evaluation import TASKS, grade
from aetheros.testing.backend import DockerTestBackend
from scripts.aetheros_walkthrough import HUMAN, Walk, delivery as local_delivery
from scripts.aetheros_verify_patch import verify
from aetheros.integrations.hermes.workspace_client import parse_protocol_json
from scripts.aetheros_workbench import provision
from scripts.aetheros_workbench_probe import APP, HTTPPeer, require, running, server, verify_git

CARDS = {"A": 13, "B": 14}


@contextmanager
def private_host(args, *, project=None):
    with TemporaryDirectory(prefix="aetheros-trial-") as name:
        folder = Path(name)
        root = folder / "state"
        secret = folder / "login"
        profile = argparse.Namespace(
            data_dir=root,
            agent=args.agent,
            image_id=args.image_id,
            test_image_id=args.test_image_id,
            hermes_python=args.hermes_python,
        )
        grant = provision(profile, secret)
        token = None
        try:
            token = secret.read_text().strip()
            secret.unlink()
            with socket.socket() as sock:
                sock.bind(("127.0.0.1", 0))
                peer = HTTPPeer(sock.getsockname()[1])
            with (
                server(peer, root, token, project=project),
                running([sys.executable, str(APP), "worker", "--data-dir", root], token),
            ):
                status, _, initial = peer.request("GET", "/api/workflows", token=token)
                require(status == 200 and initial["workflows"] == [], "not_empty")
                require(
                    initial.get("mode") == ("local_agent" if args.agent else None), "wrong_mode"
                )
                yield peer, root, token
        finally:
            store, credentials = open_credentials(root)
            with store:
                credentials.revoke(grant["credential_id"])
                try:
                    credentials.authenticate(token)
                except ApprovalError as exc:
                    require(exc.status_code == 401, "revocation_failed")
                else:
                    raise RuntimeError("credential still active")


def exercise(walk, root, image, card):
    issue = CARDS[card]
    walk.submit(issue)
    edit = walk.review("edit")
    task = TASKS["config" if card == "A" else "pagination"]
    candidate = edit["details"]["replacement"]
    require(candidate == (task.first if card == "A" else task.reference), "unexpected_candidate")
    # The host grades the displayed public fixture independently of the workbench queue.
    result = grade(task, candidate, DockerTestBackend(image))
    require(result.status == ("failed" if card == "A" else "passed"), "invalid_control")
    walk.decide(edit, card == "B")
    if card == "A":
        job = walk.wait("denied")
        require(not job["draft_commit"] and not job["rounds"][0]["test_status"], "denied_effect")
    else:
        test = walk.review("test")
        require(test["details"]["backend"]["network"] == "none", "test_network")
        walk.decide(test, True)
        delivery = walk.review("delivery")
        require(delivery["details"]["draft"], "wrong_target")
        walk.decide(delivery, True)
        job = walk.wait("published")
        verify_git(root, job, candidate)
    trace = walk.get("/trace")
    require(
        trace["mode"] == "offline_fixture"
        and (trace["receipts"], trace["dispatches"]) == ((1, 0) if card == "A" else (3, 3)),
        "effect_counts",
    )
    require(walk.posts == ["workflows"] + ["decision"] * trace["receipts"], "extra_post")
    walk.page.click("#logout-button")
    require(not walk.page.locator("#task-detail").inner_text(), "logout_failed")
    return dict(
        card=card,
        issue=issue,
        status=job["status"],
        receipts=trace["receipts"],
        dispatches=trace["dispatches"],
        candidate_sha256=sha256(candidate.encode()).hexdigest(),
        control_grade=dict(matched=result.matched, total=result.total),
    )


def recheck_download(item, image):
    """Recheck a participant-initiated patch without exporting to a shared Downloads folder."""
    if item.suggested_filename != "aetheros-patch.json":
        return
    try:
        with item.path().open("rb") as stream:
            raw = stream.read(262145)
        require(len(raw) <= 262144, "oversize")
        checks = verify(parse_protocol_json(raw), image)
        print("下载件新副本复验", flush=True)
        for key, label in (("development", "开发"), ("independent", "独立")):
            row = checks[key]
            print(label, row["status"], row["matched"], "/", row["total"], flush=True)
    except Exception:
        print("未能完成复验，请勿将此次下载计为成功。", flush=True)
    finally:
        item.delete()


def session(args, playwright, card=None):
    checking = args.mode == "check"
    with private_host(args) as (peer, root, token):
        with playwright.chromium.launch(
            executable_path=args.chromium,
            headless=checking,
            args=[
                "--disable-background-networking",
                "--disable-sync",
                "--host-resolver-rules=MAP * ~NOTFOUND, EXCLUDE 127.0.0.1",
            ],
        ) as browser:
            page = browser.new_page(viewport=dict(width=1280, height=860), service_workers="block")
            page.route(
                "**/*",
                lambda r: r.continue_()
                if r.request.url.startswith(peer.origin + "/")
                else r.abort(),
            )
            walk = Walk(page, peer, token, root.parent)
            if checking:
                if args.agent:
                    row = local_delivery(walk, root, args.test_image_id)
                    row.pop("screenshots")
                    page.click("#logout-button")
                    require(not page.locator("#task-detail").inner_text(), "logout_failed")
                else:
                    row = exercise(walk, root, args.test_image_id, card)
                require(not walk.errors, "browser_error")
            else:
                if args.agent:
                    page.on("download", lambda item: recheck_download(item, args.test_image_id))
                print("本地临时会话已就绪。关闭任务窗口结束本次试用。", flush=True)
                page.wait_for_event("close", timeout=0)
    require(not root.parent.exists(), "state_not_removed")
    if checking:
        return dict(**row, empty_start=True, revoked=True, removed=True)


def main():
    from playwright.sync_api import sync_playwright

    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("mode", choices=("session", "check"))
    parser.add_argument("--image-id", required=True)
    parser.add_argument("--test-image-id", required=True)
    parser.add_argument("--hermes-python", type=Path, required=True)
    parser.add_argument("--chromium", default="/usr/bin/google-chrome")
    parser.add_argument(
        "--agent", action="store_true", help="Separate local Qwen trial, never a control"
    )
    args = parser.parse_args()
    with sync_playwright() as playwright:
        if args.mode == "session":
            session(args, playwright)
        elif args.agent:
            row = session(args, playwright)
            print(
                json.dumps(
                    dict(
                        kind="local_agent_browser_check",
                        human=HUMAN,
                        image=args.image_id,
                        test_image=args.test_image_id,
                        run=row,
                    ),
                    indent=2,
                )
            )
        else:
            rows = [session(args, playwright, card) for card in "ABBA"]
            print(
                json.dumps(
                    dict(
                        kind="scripted_browser_check",
                        human=HUMAN,
                        model_calls=0,
                        provider="offline_fixture",
                        image=args.image_id,
                        test_image=args.test_image_id,
                        orders=["AB", "BA"],
                        runs=rows,
                    ),
                    indent=2,
                )
            )


if __name__ == "__main__":
    main()
