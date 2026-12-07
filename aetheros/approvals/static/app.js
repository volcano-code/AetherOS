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
    scope: "执行身份与范围", tool: "工具身份", action_arguments: "原始操作参数",
    workspace: "工作区身份", workspace_location: "目标工作区", effect_id: "效果编号", decision_only: "仅记录决定",
    source_review_digest: "源审批摘要", allowed_paths: "允许访问的文件", root: "主机目录",
    root_device: "目录设备编号", root_inode: "目录 inode", workspace_id: "工作区编号",
    version: "格式版本", profile_id: "配置档案", hermes_session_id: "Hermes 会话编号",
    principal_id: "主机执行身份", approver_id: "审批所有者", execution_id: "执行编号",
    origin: "操作来源", capability_digest: "权限清单摘要", schema_digest: "工具模式摘要",
    name: "名称", review_id: "工作台审批编号", kind: "操作类型", status: "审批状态",
    summary: "原始摘要", reason: "状态原因", source_events: "原决定事件",
    decision: "审批决定", decided_at: "记录时间", decision_id: "决定编号",
    credential_stream_id: "凭证事件流", credential_stream_head: "凭证事件流摘要",
    stream_id: "事件流", event_id: "事件编号", event_type: "事件类型", payload_digest: "事件内容摘要",
    argv: "命令参数", network: "网络访问", workspace_access: "源文件访问", user: "运行用户",
    cpus: "CPU 上限", pids: "进程数上限", tmpfs_bytes: "临时空间上限（字节）",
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
    if (typeof review.summary === "string") {
      const common = {"Review a workspace edit": "查看代码修改", "Review isolated Python tests": "查看测试计划",
        "Review a draft pull request": "查看草稿 PR"};
      return Object.hasOwn(common, review.summary) ? common[review.summary] : review.summary;
    }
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
      item.append(top, node("h3", "", summary(review)),
        node("div", "review-card-sub", "审批 " + review.review_id.slice(0, 8) + " · 有效期至 " + readableTime(review.expires_at)));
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
          section.append(node("h3", "", Object.hasOwn(fieldLabels, name) ? fieldLabels[name] : name.replaceAll("_", " ")), renderValue(child, name));
          grid.append(section);
        } else {
          const row = node("dl", "data-row");
          const content = node("dd");
          content.append(leaf(child, name));
          row.append(node("dt", "", Object.hasOwn(fieldLabels, name) ? fieldLabels[name] : name.replaceAll("_", " ")), content);
          grid.append(row);
        }
      }
      return grid;
    }
    return leaf(value, key);
  }
  function primarySection(title, content) {
    const section = node("section", "primary-section");
    section.append(node("h3", "primary-heading", title), content);
    return section;
  }
  function primaryFields(parent, title, fields) {
    const available = Object.fromEntries(Object.entries(fields).filter(([, value]) => value !== undefined));
    if (!Object.keys(available).length) return;
    const content = renderValue(available, "primary");
    content.classList.add("compact-fields");
    parent.append(primarySection(title, content));
  }
  function fileManifest(files) {
    const wrapper = node("div", "manifest-scroll");
    const table = node("table", "manifest-table");
    const head = node("thead");
    const header = node("tr");
    for (const title of ["文件路径", "大小（字节）"]) {
      const cell = node("th", "", title);
      cell.scope = "col";
      header.append(cell);
    }
    head.append(header);
    const body = node("tbody");
    for (const file of files) {
      const row = node("tr");
      row.append(node("td", "", file.path), node("td", "", String(file.size)));
      body.append(row);
    }
    table.append(head, body);
    wrapper.append(table);
    return wrapper;
  }
  function renderDecisionContent(review) {
    const data = review.details || {};
    const content = node("div", "decision-content");
    content.dataset.testid = "decision-content";
    if (typeof data.goal === "string") {
      const goal = node("section", "goal-card");
      goal.append(node("h3", "small-label", "任务目标"), node("p", "", data.goal));
      content.append(goal);
    }
    const diff = data.diff ?? data.unified_diff;
    if (["workspace", "workspace_edit"].includes(review.kind)) {
      primaryFields(content, "本次修改范围", {operation: "替换一个已存在的文件",
        workspace_location: data.workspace?.root ?? data.workspace?.workspace_id,
        path: data.path ?? data.action_arguments?.edit?.path});
      if (typeof diff === "string") content.append(primarySection("完整文件差异", leaf(diff, "diff")));
      else if (typeof data.replacement === "string") content.append(primarySection("替换后的完整内容", leaf(data.replacement, "replacement")));
    } else if (["test", "test_execution"].includes(review.kind)) {
      const backend = data.backend || {};
      primaryFields(content, "将运行的测试", {command_id: data.command_id, image_id: backend.image_id});
      if (Array.isArray(backend.argv)) {
        const command = backend.argv.map((argument) => JSON.stringify(argument)).join(" ");
        content.append(primarySection("完整命令参数", node("pre", "code-content command-content", command)));
      }
      primaryFields(content, "运行边界", {network: backend.network, workspace_access: backend.workspace_access, user: backend.user});
      if (backend.limits) primaryFields(content, "资源与时间限制", backend.limits);
      if (Array.isArray(data.snapshot?.files)) {
        content.append(primarySection("测试文件（" + data.snapshot.files.length + "）", fileManifest(data.snapshot.files)));
      }
    } else if (["github", "github_delivery"].includes(review.kind)) {
      const plan = data.plan || {};
      const base = plan.base || {};
      primaryFields(content, "交付范围", {repository_full_name: base.repository_full_name,
        base_branch: base.base_branch, head_branch: data.head_branch, draft: data.draft, path: plan.path,
        issue_url: data.source?.issue?.issue_url});
      if (typeof plan.title === "string") content.append(primarySection("PR 标题", node("p", "pr-title", plan.title)));
      if (typeof plan.body === "string") content.append(primarySection("完整 PR 正文", leaf(plan.body, "body")));
      if (typeof diff === "string") content.append(primarySection("完整文件差异", leaf(diff, "diff")));
    } else {
      content.append(node("p", "data-text", "请展开技术核验信息，查看此请求的完整原始审核内容。"));
    }
    return content;
  }
  function recordedMessage(decision) {
    return (decision === "approved" ? "批准" : "拒绝") + "已记录。本次审批未启动执行，后续执行状态由任务主机确认。";
  }
  function renderReview(review) {
    currentReview = review;
    const detail = byId("review-detail");
    detail.replaceChildren();
    const heading = node("div", "detail-heading");
    const title = node("div");
    const titles = {workspace: "修改 " + (review.details?.path || "已审阅文件"), test: "运行隔离测试", github: "创建草稿 PR"};
    title.append(node("span", "eyebrow", labels[review.kind] || review.kind),
      node("h2", "", Object.hasOwn(titles, review.kind) ? titles[review.kind] : summary(review)));
    heading.append(title, statusBadge(review.status));
    detail.append(heading);
    const meta = node("div", "detail-meta");
    for (const [label, value] of [["所有者", review.owner_id], ["有效期至", readableTime(review.expires_at)]]) {
      const row = node("dl", "meta-item");
      row.append(node("dt", "", label), node("dd", "", value));
      meta.append(row);
    }
    detail.append(meta, renderDecisionContent(review));
    const verification = node("details", "verification");
    verification.dataset.testid = "technical-details";
    verification.append(node("summary", "", "技术核验信息"),
      node("p", "verification-note", "展开可查看请求与内容绑定、完整原始审核字段，以及已有的审批记录。"));
    const bindings = Object.fromEntries(Object.entries(review).filter(([key]) => !["details", "receipt"].includes(key)));
    verification.append(primarySection("请求与内容绑定", renderValue(bindings, "verification")));
    const original = renderValue(review.details || {}, "details");
    original.dataset.testid = "original-review-content";
    original.classList.add("original-review-content");
    verification.append(primarySection("完整原始审核内容", original));
    if (review.receipt) verification.append(primarySection("已记录的审批凭据", renderValue(review.receipt, "receipt")));
    detail.append(verification);
    detail.hidden = false;
    byId("empty-detail").hidden = true;
    byId("decision-bar").hidden = false;
    const expiry = new Date(review.expires_at).getTime();
    const expired = !Number.isFinite(expiry) || expiry <= Date.now();
    const canDecide = review.status === "pending" && !expired && !deciding;
    byId("approve-button").disabled = !canDecide;
    byId("deny-button").disabled = !canDecide;
    byId("decision-note").textContent = ["approved", "denied"].includes(review.status) ? recordedMessage(review.status)
      : expired ? "审批已到期，请由任务主机准备新的审批。"
      : review.status !== "pending" ? "当前无法记录决定，请查看技术核验信息或刷新审批。"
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
      message(recordedMessage(decision));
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
