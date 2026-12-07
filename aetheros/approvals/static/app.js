"use strict";

(() => {
  const byId = (id) => document.getElementById(id);
  const labels = {
    pending: "待审批", approved: "已批准", denied: "已拒绝", expired: "已过期",
    blocked: "暂不可审批", unavailable: "暂不可用", workspace: "代码修改",
    test: "测试执行", github: "GitHub 交付", workspace_edit: "代码修改",
    test_execution: "测试执行", github_delivery: "GitHub 交付",
  };
  const fieldLabels = {
    goal: "任务目标", task_id: "任务编号", owner_id: "所有者", operation: "操作",
    path: "文件路径", unified_diff: "完整变更", diff: "完整变更", replacement: "替换后的完整内容",
    before_digest: "修改前 SHA-256", after_digest: "修改后 SHA-256",
    before_sha256: "修改前 SHA-256", after_sha256: "修改后 SHA-256",
    expected_sha256: "预期原文件 SHA-256", workspace_digest: "工作区摘要",
    command_id: "测试配置", snapshot: "测试快照", files: "文件清单", revision: "文件版本摘要",
    backend: "测试运行环境", image_id: "镜像身份", limits: "执行限制", timeout_seconds: "超时（秒）",
    memory_bytes: "内存上限（字节）", output_bytes: "输出上限（字节）", cpu_limit: "CPU 上限",
    repository_full_name: "GitHub 仓库", repository_id: "仓库编号", repository: "仓库",
    base_branch: "目标分支", head_branch: "新建分支", commit_sha: "提交 SHA",
    base_commit_sha: "基线提交 SHA", tree_sha: "文件树 SHA", title: "标题", body: "完整 PR 正文",
    pr_title: "PR 标题", pr_body: "完整 PR 正文", commit_message: "提交说明",
    issue: "来源 Issue", issue_url: "Issue 地址", issue_digest: "Issue 内容摘要",
    test_evidence_digest: "通过测试的证据摘要", source: "来源与测试证据", preview: "变更预览",
    request_id: "审批请求编号", action_digest: "操作摘要", review_digest: "审批内容摘要",
    harness_digest: "Harness 摘要", expires_at: "有效期至", credential_id: "凭证编号",
    draft: "草稿 PR", replay: "允许重放", update_existing_ref: "允许更新已有分支",
    author_name: "提交作者", author_email: "作者邮箱", committed_at: "提交时间",
    size: "大小（字节）", sha256: "SHA-256", before: "修改前完整内容", after: "修改后完整内容",
  };
  let token = null;
  let epoch = 0;
  let selected = null;
  let currentReview = null;
  let rows = [];
  let deciding = false;
  const requests = new Set();

  function node(tag, className, text) {
    const item = document.createElement(tag);
    if (className) item.className = className;
    if (text !== undefined) item.textContent = text;
    return item;
  }
  function message(text, error = false) {
    const box = byId("status-message");
    box.textContent = text;
    box.classList.toggle("is-error", error);
    box.hidden = !text;
  }
  function resetSession(text = "") {
    epoch += 1;
    token = null;
    for (const controller of requests) controller.abort();
    requests.clear();
    rows = [];
    selected = null;
    currentReview = null;
    deciding = false;
    byId("token-input").value = "";
    byId("identity").replaceChildren();
    byId("review-list").replaceChildren();
    byId("review-detail").replaceChildren();
    byId("review-detail").hidden = true;
    byId("empty-detail").hidden = false;
    byId("decision-bar").hidden = true;
    for (const id of ["pending-count", "approved-count", "denied-count", "review-count"]) byId(id).textContent = "0";
    byId("app-shell").hidden = true;
    byId("session-controls").hidden = true;
    byId("login-view").hidden = false;
    byId("public-label").hidden = false;
    byId("login-button").disabled = false;
    message(text);
  }
  async function api(path, options = {}) {
    const issuedEpoch = epoch;
    const controller = new AbortController();
    requests.add(controller);
    try {
      const response = await fetch(path, {
        ...options, credentials: "omit", mode: "same-origin", cache: "no-store",
        redirect: "error", referrerPolicy: "no-referrer", signal: controller.signal,
        headers: {Authorization: "Bearer " + token, ...(options.body ? {"Content-Type": "application/json"} : {})},
      });
      if (issuedEpoch !== epoch) throw new DOMException("Session changed", "AbortError");
      const data = await response.json();
      if (issuedEpoch !== epoch) throw new DOMException("Session changed", "AbortError");
      if (response.status === 401) {
        resetSession("凭证无效或已失效，请重新认证。");
        throw new DOMException("Authentication ended", "AbortError");
      }
      if (!response.ok) {
        const error = new Error(response.status === 409
          ? "审批内容或状态已变化，请刷新并重新查看。"
          : response.status === 404 ? "这项审批不可用，请刷新列表。" : "请求未能完成，请核对内容后重试。");
        error.status = response.status;
        throw error;
      }
      return data;
    } finally { requests.delete(controller); }
  }
  function reportError(error) {
    if (error.name !== "AbortError") message(error.message || "连接失败，请稍后重试。", true);
  }
  function readableTime(value) {
    const date = new Date(value);
    return Number.isNaN(date.getTime()) ? String(value) : date.toLocaleString("zh-CN", {hour12: false});
  }
  function summary(review) {
    if (typeof review.summary === "string") return review.summary;
    const data = review.summary || {};
    return data.title || data.goal || data.operation || labels[review.kind] || "审批请求";
  }
  function statusBadge(status) {
    const suffix = ["pending", "approved", "denied"].includes(status) ? status : "other";
    return node("span", "badge badge-" + suffix, labels[status] || status);
  }
  function renderList() {
    const list = byId("review-list");
    list.replaceChildren();
    for (const review of rows) {
      const item = node("button", "review-card");
      item.type = "button";
      item.dataset.reviewId = review.review_id;
      item.classList.toggle("is-selected", review.review_id === selected);
      item.setAttribute("aria-pressed", String(review.review_id === selected));
      const top = node("div", "review-card-top");
      top.append(node("span", "kind-label", labels[review.kind] || review.kind), statusBadge(review.status));
      item.append(top, node("h3", "", summary(review)), node("div", "review-card-sub", "有效期至 " + readableTime(review.expires_at)));
      item.addEventListener("click", () => loadReview(review.review_id).catch(reportError));
      list.append(item);
    }
    if (!rows.length) list.append(node("p", "empty-list", "当前没有可查看的审批。新请求由任务主机准备后会出现在这里。"));
    byId("review-count").textContent = String(rows.length);
    for (const state of ["pending", "approved", "denied"]) byId(state + "-count").textContent = String(rows.filter((review) => review.status === state).length);
  }
  function leaf(value, key) {
    const text = value === null ? "未设置" : typeof value === "boolean" ? (value ? "是" : "否") : String(value);
    if (typeof value === "string" && (value.includes("\n") || /diff|body|replacement|^before$|^after$/.test(key))) {
      return node("pre", "code-content" + (/diff/.test(key) ? " diff-content" : ""), text);
    }
    return node("div", "data-text", key === "expires_at" ? readableTime(value) : text);
  }
  function renderValue(value, key) {
    if (Array.isArray(value)) {
      const list = node("div", "array-list");
      if (!value.length) list.append(node("p", "data-text", "无"));
      value.forEach((entry, index) => {
        const record = node("div", "nested-record");
        if (entry !== null && typeof entry === "object") record.append(node("h4", "kind-label", "记录 " + (index + 1)));
        record.append(renderValue(entry, key));
        list.append(record);
      });
      return list;
    }
    if (value !== null && typeof value === "object") {
      const grid = node("div", "data-grid");
      for (const [name, child] of Object.entries(value)) {
        if (child !== null && typeof child === "object") {
          const section = node("section", "detail-group");
          section.append(node("h3", "", fieldLabels[name] || name.replaceAll("_", " ")), renderValue(child, name));
          grid.append(section);
        } else {
          const row = node("dl", "data-row");
          const content = node("dd");
          content.append(leaf(child, name));
          row.append(node("dt", "", fieldLabels[name] || name.replaceAll("_", " ")), content);
          grid.append(row);
        }
      }
      return grid;
    }
    return leaf(value, key);
  }
  function renderReview(review) {
    currentReview = review;
    const detail = byId("review-detail");
    detail.replaceChildren();
    const heading = node("div", "detail-heading");
    const title = node("div");
    title.append(node("span", "eyebrow", labels[review.kind] || review.kind), node("h2", "", summary(review)));
    heading.append(title, statusBadge(review.status));
    detail.append(heading);
    const meta = node("div", "detail-meta");
    for (const [label, value] of [["所有者", review.owner_id], ["有效期至", readableTime(review.expires_at)]]) {
      const row = node("dl", "meta-item");
      row.append(node("dt", "", label), node("dd", "", value));
      meta.append(row);
    }
    detail.append(meta, renderValue(review.details || {}, "details"));
    const verification = node("details", "verification");
    verification.append(node("summary", "", "核验标识：当前决定绑定的请求与内容"), renderValue({
      request_id: review.request_id, action_digest: review.action_digest, review_digest: review.review_digest,
    }, "verification"));
    detail.append(verification);
    detail.hidden = false;
    byId("empty-detail").hidden = true;
    byId("decision-bar").hidden = false;
    const expired = new Date(review.expires_at).getTime() <= Date.now();
    const canDecide = review.status === "pending" && !expired && !deciding;
    byId("approve-button").disabled = !canDecide;
    byId("deny-button").disabled = !canDecide;
    byId("decision-note").textContent = review.status === "approved" ? "批准已记录，尚未执行。后续执行由任务主机独立领取。"
      : review.status === "denied" ? "拒绝已记录，尚未执行。这项决定不能被替换。"
      : expired ? "审批已到期，请由任务主机准备新的审批。"
      : "决定仅针对当前内容。记录审批不会立即执行操作。";
  }
  async function loadReview(id) {
    const loadEpoch = epoch;
    selected = id;
    currentReview = null;
    byId("review-detail").replaceChildren();
    byId("review-detail").hidden = true;
    byId("decision-bar").hidden = true;
    renderList();
    const review = await api("/api/reviews/" + encodeURIComponent(id));
    if (loadEpoch === epoch && selected === id) renderReview(review);
  }
  async function refresh() {
    const data = await api("/api/reviews");
    rows = data.reviews;
    renderList();
    if (selected && rows.some((row) => row.review_id === selected)) await loadReview(selected);
    else {
      selected = null;
      currentReview = null;
      byId("review-detail").replaceChildren();
      byId("review-detail").hidden = true;
      byId("decision-bar").hidden = true;
      byId("empty-detail").hidden = false;
    }
  }
  async function recordDecision(decision) {
    if (!currentReview || deciding || currentReview.status !== "pending") return;
    const review = currentReview;
    deciding = true;
    renderReview(review);
    message("");
    try {
      await api("/api/reviews/" + encodeURIComponent(review.review_id) + "/decision", {
        method: "POST", body: JSON.stringify({request_id: review.request_id, action_digest: review.action_digest,
          review_digest: review.review_digest, decision}),
      });
      await refresh();
      message(decision === "approved" ? "批准已记录，尚未执行。" : "拒绝已记录，尚未执行。");
    } catch (error) { reportError(error); }
    finally {
      deciding = false;
      if (currentReview && token) renderReview(currentReview);
    }
  }
  byId("login-form").addEventListener("submit", async (event) => {
    event.preventDefault();
    const entered = byId("token-input").value.trim();
    byId("token-input").value = "";
    if (!entered) return;
    resetSession();
    token = entered;
    byId("login-button").disabled = true;
    try {
      const identity = await api("/api/me");
      byId("identity").textContent = identity.owner_id;
      byId("session-controls").hidden = false;
      byId("public-label").hidden = true;
      byId("login-view").hidden = true;
      byId("app-shell").hidden = false;
      await refresh();
    } catch (error) {
      if (error.name !== "AbortError") { resetSession(); reportError(error); }
    } finally { byId("login-button").disabled = false; }
  });
  byId("logout-button").addEventListener("click", () => resetSession("已退出，当前页面中的凭证与审批内容已清除。"));
  byId("refresh-button").addEventListener("click", () => refresh().catch(reportError));
  byId("approve-button").addEventListener("click", () => recordDecision("approved"));
  byId("deny-button").addEventListener("click", () => recordDecision("denied"));
  window.addEventListener("pagehide", () => resetSession());
})();
