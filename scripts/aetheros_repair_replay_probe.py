"""Exercise the repair UI in an offline browser against in-memory ASGI requests.

Defaults to synthetic records and a simulated live job. With --bundled, use
the pinned public replay and issue only GETs. Both modes use a test identity,
Playwright and an installed Chromium, with no server, model or network.
"""

import argparse
import asyncio
from copy import deepcopy
from hashlib import sha256
import json
from pathlib import Path
import sys
from types import SimpleNamespace
from unittest.mock import Mock, patch
from urllib.parse import urlsplit

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT), str(ROOT / "tests")]

from aetheros.approvals import ApprovalError  # noqa: E402
from aetheros.approvals.web import ApprovalWebApp  # noqa: E402
from aetheros.workbench import repair_runs  # noqa: E402
from test_approval_web import Inbox, ORIGIN, OWNER_TOKEN, exchange  # noqa: E402
from test_repair_runs_web import sample  # noqa: E402


def fixture():
    data = sample()
    for i in range(2, 5):
        case = deepcopy(data["cases"][0])
        case.update(key=f"Q{i}", repo=f"example/fixture-{i}", title=f"边界样例 {i}")
        first, final = case["runs"]
        first["selected"] = "x" * 155
        first["steps"][0]["text"] = '<img src="wrong"><script>window.test=true</script>'
        final["steps"][1]["code"] = "+" + "a" * 200
        if i == 3:
            final.update(status="invalid", after=[], clean=[], tokens=None)
            final["steps"].append(dict(label="本次编辑结论", text="编辑行号无效。"))
        data["cases"].append(case)
    data["review"] = {
        case["key"]: [
            dict(label="开发验证", text="仅供复验 " + case["key"]),
            dict(label="隔离测试", text="通过", code="+return a+b"),
        ]
        for case in data["cases"]
    }
    data["synthetic"] = [
        dict(label="公开样例", text="失败"),
        dict(label="替代方案", text="重新执行", code="<script>text</script>"),
    ]
    return json.dumps(data).encode()


async def compare(page, expected):
    totals = expected["totals"]
    assert await page.locator(".repair-totals strong").all_text_contents() == [
        f"{totals[arm]['passed']} / {totals[arm]['total']}" for arm in "AB"
    ]
    cases = page.locator(".repair-case")
    assert await cases.count() == len(expected["cases"])
    synthetic = expected.get("synthetic", [])
    assert await page.locator(".repair-synthetic").count() == int(bool(synthetic))
    assert await page.locator(".repair-synthetic summary").all_text_contents() == [
        step["label"] for step in synthetic
    ]
    if synthetic:
        assert "不计入" in await page.locator(".repair-synthetic > p").inner_text()
        await page.locator(".repair-synthetic summary").last.click()
    for index, case in enumerate(expected["cases"]):
        await cases.nth(index).click()
        review = expected.get("review", {}).get(case["key"], [])
        assert await page.locator(".repair-review").count() == int(bool(review))
        if review:
            assert case["key"] in await page.locator(".repair-review h2").inner_text()
            assert "不计入" in await page.locator(".repair-review > p").inner_text()
            assert await page.locator(".repair-review summary").all_text_contents() == [
                step["label"] for step in review
            ]
            await page.locator(".repair-review summary").last.click()
        for i, run in enumerate(case["runs"]):
            stage = page.locator(".repair-stage").nth(i)
            assert await stage.locator("summary").all_text_contents() == [
                step["label"] for step in run["steps"]
            ]
            if run["status"] == "invalid":
                assert "结构检查未通过，未执行判题" in await stage.inner_text()
        assert await page.locator("#repair-runs img, #repair-runs script").count() == 0
        assert await page.evaluate("document.documentElement.scrollWidth <= innerWidth")
    await cases.first.click()


async def exercise(browser, *, bundled=False):
    inbox = Inbox()
    inbox.credentials.guard = Mock()
    flows = SimpleNamespace(credentials=inbox.credentials, list_workflows=lambda _: {
        "mode": "local_agent", "workflows": [], "issues": [
            dict(issue_number=13, title="字段", description="工单", repository="example/mapping"),
        ],
    })
    app = ApprovalWebApp(inbox, origin=ORIGIN, workflows=flows)
    failures, posts = [], []

    async def dispatch(route):
        req = route.request
        path = urlsplit(req.url).path
        if not req.url.startswith(ORIGIN + "/") or req.method not in {"GET", "POST"}:
            failures.append("unexpected request")
            return await route.abort()
        if req.method == "POST":
            posts.append((path, req.post_data))
        auth = req.headers.get("authorization")
        if auth and auth != "Bearer " + OWNER_TOKEN:
            failures.append("unexpected credentials")
            return await route.abort()
        status, headers, body, _ = await exchange(
            app, path=path, method=req.method, token=OWNER_TOKEN if auth else None,
            body=req.post_data_buffer or b"",
        )
        await route.fulfill(
            status=status, headers={k.decode(): v.decode() for k, v in headers.items()}, body=body,
        )

    context = await browser.new_context(offline=True, service_workers="block", locale="zh-CN")
    await context.route("**/*", dispatch)
    page = await context.new_page()
    page.on("pageerror", lambda exc: failures.append(str(exc)))
    page.set_default_timeout(5000)

    async def login(suffix=""):
        await page.goto(ORIGIN + "/" + suffix)
        await page.fill("#token-input", OWNER_TOKEN)
        await page.click("#login-button")

    await login()
    await page.wait_for_selector("#intake")
    async with page.expect_response(ORIGIN + "/api/repair-live"):
        await page.click("#show-repair-runs")
    await page.wait_for_selector(".repair-case")
    assert await page.locator(".repair-live").is_hidden()
    assert await page.locator(".repair-stage").count() == 2
    await page.click("#recount-repair-runs")
    await page.wait_for_selector("#recount-note:has-text('核算一致')")
    expected = repair_runs.replay()
    for width in (1400, 320):
        await page.set_viewport_size({"width": width, "height": 850})
        await compare(page, expected)
    if bundled:
        await page.click("#logout-button")
        assert not await page.locator("#repair-runs").inner_text()
        assert not failures and not posts, (failures, posts)
        await context.close()
        return
    await page.click(".repair-issue button")
    assert await page.locator(".repair-stage .diff .add").inner_text() == "+return a+b"
    for width in (1400, 390, 320, 745, 821, 1000, 1040, 1140):
        await page.set_viewport_size({"width": width, "height": 850})
        assert await page.evaluate("document.documentElement.scrollWidth <= innerWidth"), width
        await page.locator(".repair-case").nth(1).click()
        await page.click(".repair-issue button")
        assert await page.locator("#repair-runs img, #repair-runs script").count() == 0
        assert await page.evaluate("document.documentElement.scrollWidth <= innerWidth"), width
        await page.locator(".repair-case").first.click()
        await page.click(".repair-issue button")
    await page.click("#refresh-button")
    await page.wait_for_selector(".repair-case")
    await page.click("#new-task")
    await page.wait_for_selector("#intake")
    assert await page.locator(".mode").inner_text() == "本地 Agent"
    assert not await page.locator("#repair-runs").inner_text()
    await page.click("#logout-button")

    # The opt-in double records only a case identifier. Exercise cancellation,
    # confirmation, the manual refresh and the distinction from the frozen score.
    live = app.repair_live = Mock()
    idle = dict(enabled=True, state="idle", case="", status="", steps=[], tokens=None, elapsed_ms=0)
    live.snapshot.return_value = idle
    live.submit.return_value = {**idle, "case": "Q2", "state": "running"}
    await login("#repair-runs")
    await page.set_viewport_size({"width": 320, "height": 860})
    await page.locator(".repair-case").nth(1).click()
    await page.wait_for_selector("#repair-live-start:enabled")
    totals = await page.locator(".repair-totals").inner_text()
    page.once("dialog", lambda dialog: dialog.dismiss())
    await page.click("#repair-live-start")
    assert not posts
    page.once("dialog", lambda dialog: dialog.accept())
    await page.click("#repair-live-start")
    await page.wait_for_selector(".live-progress:has-text('运行中')")
    assert await page.locator("#repair-live-start").is_disabled()
    await page.locator(".repair-case").first.click()
    assert "Q2" in await page.locator(".live-progress").inner_text()
    live.snapshot.return_value = {
        **idle, "case": "Q2", "state": "passed", "status": "passed",
        "steps": [{"label": "修复", "text": "保留符号。", "code": "+return a+b"}],
    }
    await page.click("#repair-live-refresh")
    await page.wait_for_selector(".repair-live .diff .add")
    assert await page.evaluate("document.documentElement.scrollWidth <= innerWidth")
    assert await page.locator(".repair-totals").inner_text() == totals
    assert posts == [("/api/repair-live", '{"case":"Q2"}')]
    live.submit.assert_called_once()

    with patch.object(repair_runs, "_read", return_value=b"changed"):
        await page.click("#recount-repair-runs")
        await page.wait_for_selector("#recount-note.error")
    inbox.credentials.error = ApprovalError("revoked", 401)
    await page.click("#repair-live-refresh")
    await page.wait_for_selector("#login-view")
    assert not await page.locator("#repair-runs").inner_text()
    assert not failures, failures
    await context.close()


async def run(chromium, bundled=False):
    from playwright.async_api import async_playwright

    async with async_playwright() as playwright:
        browser = await playwright.chromium.launch(executable_path=chromium, args=[
            "--disable-background-networking", "--disable-sync", "--disable-gpu",
            "--host-resolver-rules=MAP * ~NOTFOUND",
        ])
        try:
            if bundled:
                await exercise(browser, bundled=True)
                return
            raw = fixture()
            with patch.object(repair_runs, "_read", return_value=raw), patch.object(
                repair_runs, "DATA_SHA256", sha256(raw).hexdigest(),
            ):
                await exercise(browser)
        finally:
            await browser.close()


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--chromium", default="/usr/bin/google-chrome")
    parser.add_argument("--bundled", action="store_true", help="read the installed replay, no live job")
    if not __debug__:
        parser.error("assertions must be enabled for this probe")
    args = parser.parse_args()
    asyncio.run(run(args.chromium, args.bundled))
    print("Offline browser checks passed with " + (
        "the pinned replay (read-only)." if args.bundled else "synthetic records and a simulated live job."
    ))
