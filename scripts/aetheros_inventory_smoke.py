#!/usr/bin/env python3
"""Run two scripted decisions and a fresh rehearsal on a new synthetic Git project only."""

import argparse
import json
from pathlib import Path
import sys
from tempfile import TemporaryDirectory

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from aetheros.history.admission import require  # noqa: E402
from aetheros.workbench import delivery_bundle, delivery_receipts  # noqa: E402
from scripts import aetheros_delivery, aetheros_rule_example, aetheros_trial  # noqa: E402


def totals(events, doc, receipt, expected):
    actions = ["lexical", "reject", "lexical", "test", "accept", "bundle"]
    require(events == [(name, 200) for name in actions], "unexpected action or result")
    evidence = delivery_receipts.audit(doc, receipt, expected)
    proposal = doc["package"]["proposal"]
    require(
        evidence["origin"] == "grammar"
        and evidence["changed"] == ["stock.py"]
        and (evidence["public"], evidence["independent"]) == (1, 2)
        and proposal["model"] is None
        and proposal["tokens"] == 0,
        "unexpected fixture",
    )
    return dict(
        kind="synthetic_inventory",
        actions=actions,
        participants=0,
        model_calls=0,
        public=evidence["public"],
        independent=evidence["independent"],
        restored=receipt["original"] == receipt["restored"],
    )


def operate(browser, origin, token, path):
    page = browser.new_page(
        viewport=dict(width=1320, height=960), locale="zh-CN", service_workers="block"
    )
    page.set_default_timeout(45000)
    events = []
    errors = []

    def route(request):
        if request.request.url.startswith(origin + "/"):
            request.continue_()
        else:
            errors.append("unexpected destination")
            request.abort()

    def record(response):
        if response.url == origin + "/api/projects" and response.request.method == "POST":
            events.append((response.request.post_data_json["action"], response.status))

    def button(label):
        return page.get_by_role("button", name=label, exact=True)

    def proposal():
        page.select_option("#project-mode", "lexical")
        require(page.locator("#project-model").is_disabled(), "generator enabled")
        page.fill("#project-issue", "add_units incorrectly subtracts incoming units")
        page.fill("#project-examples", '[{"args":[3,2],"actual":1,"expected":5}]')
        button("授权规则搜索").click()
        button("批准公开测试").wait_for()
        require(
            "current + extra" in page.locator(".projects").inner_text()
            and not button("下载交付包").count()
            and page.evaluate("document.documentElement.scrollWidth <= innerWidth+1"),
            "unreviewable proposal",
        )

    page.route("**/*", route)
    page.on("response", record)
    page.on("pageerror", lambda _: errors.append("browser error"))
    page.goto(origin + "/#projects")
    page.fill("#token-input", token)
    page.click("#login-button")
    page.locator("#project-issue").wait_for()
    button("结项评测").click()
    button("审批演练").click()
    button("拒绝提案").click()
    button("重新演练").wait_for()
    require(not events, "replay changed live state")
    button("创建任务").click()
    proposal()
    button("拒绝并结束").click()
    page.get_by_text("已拒绝", exact=True).first.wait_for()
    button("创建任务").click()
    page.set_viewport_size(dict(width=390, height=870))
    proposal()
    button("批准公开测试").click()
    button("批准独立验收").wait_for()
    require(not button("下载交付包").count(), "early download")
    button("批准独立验收").click()
    button("下载交付包").wait_for()
    with page.expect_download() as download:
        button("下载交付包").click()
    download.value.save_as(str(path))
    digest = page.locator(".project-export code").inner_text()
    require(not errors and token.encode() not in path.read_bytes(), "browser or privacy check")
    return events, digest


def exercise(args):
    from playwright.sync_api import sync_playwright

    with TemporaryDirectory(prefix="r4-inventory-") as tmp:
        work = Path(tmp)
        repo = work / "inventory"
        spec = aetheros_rule_example.create(repo)
        source = repo / "stock.py"
        before = source.read_bytes()
        contract = aetheros_delivery.prepare(
            argparse.Namespace(
                repository=spec,
                test_revision=None,
                suite="tests/test_stock.py",
                output=work / "contract.json",
                test_dependency=[],
                public=None,
            )
        )
        path = work / "delivery.json"
        with aetheros_trial.private_host(args, project=(spec, contract["pin"])) as (peer, _, token):
            with sync_playwright() as pw:
                browser = pw.chromium.launch(
                    executable_path=args.chromium,
                    args=[
                        "--disable-background-networking",
                        "--disable-sync",
                        "--disable-default-apps",
                    ],
                )
                try:
                    events, digest = operate(browser, peer.origin, token, path)
                finally:
                    browser.close()
        doc = delivery_bundle.load(path)
        replay = delivery_bundle.rehearse(spec, [], doc, digest)
        require(before == source.read_bytes() and b"Uncommitted" in before, "source changed")
        return totals(events, doc, replay, digest)


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    parser.add_argument("--image-id", required=True)
    parser.add_argument("--test-image-id", required=True)
    parser.add_argument("--hermes-python", type=Path, required=True)
    parser.add_argument("--chromium", default="/usr/bin/google-chrome")
    parser.set_defaults(agent=False)
    args = parser.parse_args(argv)
    try:
        result = exercise(args)
    except Exception as error:
        print(json.dumps(dict(status="blocked", error=type(error).__name__)), file=sys.stderr)
        return 1
    print(json.dumps(result, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
