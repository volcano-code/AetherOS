"""Offline Chromium exercise on an explicitly authorized disposable test instance only.

Use a fresh signed-in page per registered issue. No worker, model, test or storage
methods are called here. A missing response aborts the walk without resubmission.
"""

from time import monotonic
from urllib.parse import urlsplit

from aetheros.history.admission import require, save_new
from aetheros.workbench.delivery_bundle import load, check_digest

LABELS = {
    "deliver": "授权自主定位与修复",
    "test": "批准公开测试",
    "revise": "根据仓库失败重新提案",
    "accept": "批准独立验收",
    "bundle": "下载交付包",
}


def next_action(status, number):
    require(number in (1, 2), "reproposal limit")
    if status == "failed" and number == 1:
        return "revise"
    return {"review": "test", "passed": "accept", "verified": "bundle"}.get(status)


def check_job(job, entry):
    require(
        job["delivery"] is True
        and job["model"] == "q8"
        and job["repo"] == entry["repo"]
        and job["revision"] == entry["parent"]
        and job["contract"] == entry["contract"]
        and job["issue"] == entry["issue"],
        "different registration",
    )


def _latest(page, responses, action, start):
    request = None
    while monotonic() < start + 1800:
        page.wait_for_timeout(100)
        while responses:
            response = responses.pop(0)
            require(response.status == 200, "workbench request failed")
            if response.request.method == "POST":
                body = response.request.post_data_json
                require(not request and body["action"] == action, "unexpected submission")
                request = body
            elif request:
                state = response.json()
                if not state["busy"]:
                    ident = request.get("proposal", request["id"])
                    return next(j for j in state["jobs"] if j["id"] == ident)
    raise TimeoutError("missing browser receipt, stop without resubmission")


def walk(page, entry, folder, *, approved):
    url = urlsplit(page.url)
    require(approved is True and url.hostname == "127.0.0.1", "local disposable exercise only")
    require(page.input_value("#project-repo") == entry["repo"], "unexpected selection")
    page.select_option("#project-mode", "deliver")
    page.select_option("#project-model", "q8")
    page.fill("#project-issue", entry["issue"])
    require(not page.input_value("#project-examples"), "no scripted probes")
    responses = []
    endpoint = f"{url.scheme}://{url.netloc}/api/projects"

    def collect(response):
        if response.url == endpoint:
            responses.append(response)

    page.on("response", collect)
    steps = []
    action = "deliver"
    try:
        for index in range(6):
            button = page.get_by_role("button", name=LABELS[action], exact=True)
            button.wait_for(timeout=15000)
            start = monotonic()
            responses.clear()
            if action == "bundle":
                with page.expect_download(timeout=30000) as download:
                    button.click()
                path = folder / "bundle.json"
                require(not path.exists(), "refuse to replace an existing export")
                download.value.save_as(str(path))
                receipt = page.locator(".project-export code").inner_text()
                package = check_digest(load(path), receipt)
                require(
                    package["job"]["binding"] == steps[-1]["result"]["binding"], "wrong download"
                )
                return steps, receipt
            button.click()
            job = _latest(page, responses, action, start)
            check_job(job, entry)
            row = dict(action=action, elapsed=round(monotonic() - start, 3), result=job)
            save_new(folder / f"{index}.json", row)
            steps.append(row)
            print(action, job["status"], row["elapsed"], flush=True)
            action = next_action(job["status"], job["round"])
            if not action:
                return steps, None
        raise ValueError("action limit")
    finally:
        page.remove_listener("response", collect)
