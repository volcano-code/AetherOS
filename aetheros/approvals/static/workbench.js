"use strict";

(() => {
  const $ = (id) => document.getElementById(id);
  const labels = {
    search: "检索完成", read: "已读取匹配内容", cancel_requested: "已申请取消", queued: "等待执行", proposing: "正在生成提案", awaiting_edit: "待审批修改", editing: "正在修改",
    preparing_test: "准备测试审批", awaiting_test: "待审批测试", testing: "开发测试中",
    repairing: "正在重新提案", preparing_delivery: "准备交付审批", awaiting_delivery: "待审批交付",
    delivering: "正在模拟交付", published: "模拟交付完成", exhausted: "已用完修复次数",
    denied: "已拒绝", cancelled: "已取消", unknown: "结果待核实", failed: "失败",
    blocked: "已阻断", approved: "已批准", pending: "等待审批", expired: "审批已过期",
    unavailable: "审批暂不可用", accepted: "已接收", rejected: "校验未通过", passed: "通过",
    created: "已创建", planned: "已计划", running: "执行中", waiting_approval: "等待审批",
    waiting_event: "等待事件", retrying: "重试中", edit_failed: "修改失败",
    dispatch_denied: "审批已过期或授权条件已变化", candidate_unavailable: "候选代码缺失或校验失败",
    host_unavailable: "本地工作区或执行材料不可用",
    proposal_not_admitted: "提案未通过校验", review_unavailable: "审批暂不可用", review_expired: "审批已过期",
    completed: "已完成", succeeded: "成功", applied: "已写入", repairable: "进入下一轮",
    unconfirmed: "待核实", timed_out: "超时", invalid: "证据无效", output_limit: "输出超限",
    input_budget: "请求超出预算", config_explicit_false: "配置中的 false 被覆盖",
    config_preserve_zero: "配置中的 0 被覆盖", config_default_fallback: "默认配置未生效",
    pagination_next_offset: "分页游标不正确", pagination_end_cursor: "结束游标不正确",
    timezone_instant_order: "跨时区顺序不正确",
    csv_delimiter: "含逗号的字段未正确加引号", csv_quote: "字段内双引号转义不正确",
    csv_plain: "普通字段应保持原样", labels_preserve_first: "去重后未保留首次拼写和顺序",
    labels_discard_blank: "未过滤空白标签", billing_tie: "半美分舍入方向不正确",
    billing_round_up: "金额未正确进位", billing_exact: "整美分金额换算不准确",
    reopens_initial: "初始打开状态被计为重开", reopens_noise: "无关事件干扰了重开统计",
    reopens_cycles: "多次重开统计不正确", query_space: "空格未编码为 %20",
    query_separators: "查询参数中的分隔符未正确转义", workload_balance: "剩余分钟分配不均",
    workload_exact: "可整除的工时未均分", blockers_transitive: "遗漏间接依赖",
    refund_before_payment: "应拒绝早于支付的退款", refund_local_midnight: "本地午夜边界错误",
    refund_deadline: "截止日包含关系错误", refund_same_hour: "未正确处理同一时刻的申请",
    missing_evidence: "缺少商户退款政策。请补充时区和截止日约定后新建任务。",
    evidence_changed: "证据与当前版本不一致。请从干净版本重新取证。",
    conflict: "规则冲突，请明确适用版本。", unsupported: "当前能力不足，请人工核查。",
    budget: "本轮预算不足", step_limit: "已达到动作次数上限", repeat_action: "重复读取已被阻止",
    invalid_action: "模型返回了未获准的动作", invalid_rank: "引用不在搜索结果中",
    blockers_exclude_root: "循环依赖中未排除起点"
  };
  const guidance = {
    queued: "等待本地执行进程领取任务。长时间无变化时，请检查执行进程是否已启动。",
    proposing: "Hermes 正在处理预设模型回复。生成提案后需要你确认修改。",
    repairing: "开发测试发现可复现的问题。第二轮从原始版本开始，重新申请批准。",
    editing: "本地执行进程正在应用获批的修改。",
    testing: "正在断网容器中运行开发测试。测试针对本轮已批准的代码快照。",
    delivering: "正在本地仓库中模拟创建分支与草稿 PR。",
    published: "开发测试已通过，本地已模拟创建草稿 PR。远端 GitHub 仓库没有变化。",
    exhausted: "第二轮开发测试仍未通过。已停止修复，未交付。请查看两轮反馈。",
    cancelled: "任务已停止。已执行的动作保留在记录中。",
    denied: "本次操作被拒绝，任务已停止。已执行的动作保留在记录中。",
    blocked: "执行条件不满足。请核对下方记录和本地配置。",
    unknown: "操作可能已经执行。请联系主机维护者核实记录，勿重复提交。",
    failed: "执行失败。请先查看失败原因，再决定是否新建任务。"
  };
  const terminal = new Set(["published", "exhausted", "denied", "cancelled", "unknown", "failed", "blocked"]);
  const title = (code) => labels[code] || code || "暂无记录";
  const cancelling = (t) => t.cancel_requested && !terminal.has(t.status);
  const state = (t) => cancelling(t) ? "取消中" : title(t.status);
  const pending = (t) => t.status.startsWith("awaiting_");
  const date = (value) => value ? new Date(value).toLocaleString("zh-CN", {
    month: "2-digit", day: "2-digit", hour: "2-digit", minute: "2-digit", second: "2-digit", hour12: false
  }) : "未记录";
  const fmt = (value, unit = "") => value == null ? "未提供" : value + unit;
  const el = (tag, cls, text) => {
    const node = document.createElement(tag);
    if (cls) node.className = cls;
    if (text != null) node.textContent = text;
    return node;
  };
  function button(id, cls, text, action) {
    const b = el("button", cls, text);
    b.id = id;
    b.type = "button";
    b.addEventListener("click", action);
    return b;
  }
  function fields(data) {
    const dl = el("dl");
    for (const [name, value] of Object.entries(data)) {
      if (value != null) dl.append(el("dt", "", name), el("dd", "", value));
    }
    return dl;
  }
  function fold(label, child) {
    const node = el("details");
    node.append(el("summary", "", label), child);
    return node;
  }
  function tag(t) {
    const tone = pending(t) ? "attention" : t.status === "published" ? "good"
      : ["exhausted", "unknown", "failed", "blocked"].includes(t.status) ? "error" : "";
    return el("span", "tag " + tone, state(t));
  }
  let noticeTimer;
  function notice(text, error = false) {
    clearTimeout(noticeTimer);
    const bar = $("status-message");
    bar.textContent = text;
    bar.classList.toggle("error", error);
    bar.hidden = !text;
    if (text && !error) noticeTimer = setTimeout(() => notice(""), 4500);
  }

  let token = "", session = 0, refreshId = 0, busy = false, polling = false;
  let localModel = false;
  let workflows = [], issues = [], selected = "", rendered = "", listKey = "";
  let intakeRequest = null;
  const requests = new Set();
  const sent = new Set();
  // The rendered, owner-checked snapshot is the only acknowledgement. Losing a
  // frame or a fetch can therefore cause a re-read, never a replay of a POST.
  let watch = null, lastRead = 0;
  function signalStatus(mode, count) {
    const banner = $("stream-state");
    banner.hidden = !mode;
    banner.dataset.mode = mode;
    banner.textContent = mode ? ({
      live:"实时更新", connecting:"正在连接", fallback:"连接中断，轮询同步中", done:"记录已归档"
    })[mode] + " · 已同步 " + count + " 条" : "";
  }
  function stopWatch() {
    if (watch) {
      clearTimeout(watch.retry);
      watch.controller?.abort();
      watch = null;
    }
    signalStatus("", 0);
  }
  function follow(task) {
    lastRead = Date.now();
    const count = task.events.length;
    if (terminal.has(task.status)) {
      stopWatch();
      signalStatus("done", count);
      return;
    }
    if (!watch) {
      watch = {id:task.id, applied:count, received:count, mode:"connecting", failures:0};
      listen(watch);
    }
    watch.applied = count;
    signalStatus(watch.mode, count);
  }
  async function listen(w) {
    const controller = w.controller = new AbortController();
    let timeout, buffer = "", seq = w.applied, planned = false;
    const arm = () => {
      clearTimeout(timeout);
      timeout = setTimeout(() => controller.abort(), 15000);
    };
    try {
      arm();
      const response = await fetch("/api/workflows/" + w.id + "/events", {
        headers:{Authorization:"Bearer " + token, Accept:"text/event-stream", "Last-Event-ID":String(seq)},
        signal:controller.signal, credentials:"omit", redirect:"error", cache:"no-store"
      });
      if (w !== watch) return;
      if (response.status === 401) return errorMessage({status:401});
      if (!response.ok || !response.headers.get("Content-Type")?.startsWith("text/event-stream")) {
        throw new Error();
      }
      const reader = response.body.getReader(), decoder = new TextDecoder("utf-8", {fatal:true});
      while (w === watch) {
        const {value, done} = await reader.read();
        if (done || w !== watch) break;
        arm();
        buffer += decoder.decode(value, {stream:true});
        if (buffer.length > 32768) throw new Error();
        let split;
        while ((split = buffer.indexOf("\n\n")) !== -1) {
          const frame = buffer.slice(0, split);
          buffer = buffer.slice(split + 2);
          if (frame.startsWith("event: unauthorized\n")) return errorMessage({status:401});
          if (frame.startsWith("event: renew\n") || frame.startsWith("event: end\n")) {
            planned = true;
            break;
          }
          if (frame.startsWith(":")) continue;
          const match = /^id: ([1-9]\d?)\nevent: progress\ndata: (.+)$/.exec(frame);
          if (!match || Number(match[1]) !== seq + 1 || seq >= 50) throw new Error();
          JSON.parse(match[2]);
          w.received = ++seq;
        }
        w.mode = "live";
        w.failures = 0;
        signalStatus(w.mode, w.applied);
        if (w.received > w.applied && !busy && !polling) refresh();
      }
    } catch {
      // Timeouts, proxies and unsupported streaming all keep the JSON path usable.
    } finally {
      clearTimeout(timeout);
      controller.abort();
      if (w === watch) {
        w.mode = planned ? "connecting" : "fallback";
        signalStatus(w.mode, w.applied);
        if (!busy && !polling) refresh();
        w.retry = setTimeout(() => { if (watch === w) listen(w); },
          planned ? 250 : Math.min(15000, 1200 * 2 ** Math.min(w.failures++, 4)));
      }
    }
  }

  function reset() {
    stopWatch();
    hideReplay();
    session++;
    refreshId++;
    for (const c of requests) c.abort();
    requests.clear();
    sent.clear();
    token = selected = rendered = listKey = "";
    busy = polling = false;
    intakeRequest = null;
    localModel = false;
    document.querySelector(".mode").textContent = "离线演示";
    document.querySelector(".scope").textContent = "登录后查看合成 Issue 和当前模型来源。";
    issues = [];
    workflows = [];
    $("token-input").value = "";
    for (const b of document.querySelectorAll("#app-shell button, #issue")) b.disabled = false;
    $("app-shell").hidden = $("session").hidden = $("intake").hidden = $("loading").hidden = true;
    $("login-view").hidden = $("login-button").disabled = false;
    for (const id of ["identity", "task-list", "issue", "issue-description", "new-repository"]) {
      $(id).replaceChildren();
    }
    clearDetail();
    notice("");
  }
  async function api(path, body) {
    const controller = new AbortController();
    requests.add(controller);
    const id = setTimeout(() => controller.abort(), 12000);
    try {
      const headers = {Authorization: "Bearer " + token};
      if (body) headers["Content-Type"] = "application/json";
      const response = await fetch("/api/" + path, {
        method: body ? "POST" : "GET", headers, body: body ? JSON.stringify(body) : undefined,
        signal: controller.signal, credentials: "omit", redirect: "error", cache: "no-store"
      });
      if (!response.ok) throw Object.assign(new Error(), {status: response.status});
      return await response.json();
    } finally {
      clearTimeout(id);
      requests.delete(controller);
    }
  }
  function errorMessage(error, write = false) {
    if (error.status === 401) {
      reset();
      notice("凭证无效、已过期或已撤销，请重新登录。", true);
      return;
    }
    if (error.status === 409) notice("任务或审批状态已变化。请刷新并核对最新记录。", true);
    else if (error.status === 404) notice("未找到可访问的记录，请刷新任务列表。", true);
    else if (error.status === 403) notice("当前操作未获授权，请检查登录身份。", true);
    else notice(write ? "无法确认请求结果。请刷新核对记录，勿重复提交。"
      : "暂时无法读取最新状态，请检查本地服务后刷新。", true);
  }

  function clearDetail() {
    const target = $("task-detail");
    target.hidden = true;
    target.replaceChildren();
    for (const key of ["workflowId", "status", "round"]) delete target.dataset[key];
  }
  function selectTask(id) {
    stopWatch();
    hideReplay();
    selected = id;
    rendered = "";
    history.replaceState(null, "", id ? "#task-" + id : location.pathname);
    clearDetail();
    $("loading").hidden = !id;
    $("intake").hidden = !!id;
    renderList();
  }
  function hideReplay() {
    const root = $("repair-runs");
    if (root.hidden) return;
    document.querySelector(".mode").textContent = root.dataset.previous;
    $("show-repair-runs").setAttribute("aria-pressed", "false");
    $("show-projects").setAttribute("aria-pressed", "false");
    root.hidden = true;
    root.replaceChildren();
  }
  async function openReplay(projects = false) {
    if (busy || !token) return;
    const root = $("repair-runs"), identity = session;
    const mode = document.querySelector(".mode");
    if (root.hidden) root.dataset.previous = mode.textContent;
    stopWatch();
    refreshId++;
    polling = false;
    selected = rendered = "";
    notice("");
    clearDetail();
    renderList();
    $("intake").hidden = $("loading").hidden = true;
    $("show-repair-runs").setAttribute("aria-pressed", String(!projects));
    $("show-projects").setAttribute("aria-pressed", String(projects));
    history.replaceState(null, "", projects ? "#projects" : "#repair-runs");
    mode.textContent = projects ? "本地仓库" : "跨仓修复";
    root.setAttribute("aria-label", projects ? "本地仓库修复" : "跨仓修复复盘");
    const loading = el("p", "", "正在核对离线记录…");
    loading.setAttribute("role", "status");
    root.hidden = false;
    root.replaceChildren(loading);
    try {
      if (projects) {
        const [data, view] = await Promise.all([api("projects"), import("/projects.js")]);
        if (identity !== session || !loading.isConnected) return;
        return view.render(root, data, {el, fold, diff, errorMessage,
          request: body => api("projects", body), benchmark: () => api("projects/benchmark"),
          editing: () => api("projects/editing"),
          confirmation: () => api("projects/confirmation"),
          causal: async () => {
            const [data, component] = await Promise.all([api("projects/causal"), import("/causal.js")]);
            return target => component.mountCausal(target, data);
          },
          evidence: async () => {
            const [report, component] = await Promise.all([api("projects/evidence"), import("/evidence.js")]);
            return target => component.mountEvidence(target, report, "blind");
          }});
      }
      const [data, view] = await Promise.all([api("repair-runs"), import("/repair-runs.js")]);
      if (identity !== session || !loading.isConnected) return;
      view.render(root, data, {
        el, fold, diff, recount: () => api("repair-runs/recount"),
        live: body => api("repair-live", body), errorMessage
      });
    } catch (error) {
      if (identity !== session || !loading.isConnected) return;
      if (error.status === 401) return errorMessage(error);
      loading.textContent = projects ? "无法读取本地仓库，请检查主机配置或当前身份。" : "无法核验本地复盘记录。请检查版本和安装包后重新打开。";
    }
  }
  function renderList() {
    const key = JSON.stringify([selected, workflows]);
    if (key === listKey) return;
    listKey = key;
    const list = $("task-list");
    list.replaceChildren();
    if (!workflows.length) list.append(el("p", "empty", "暂无样例任务。仓库任务请在「本地仓库修复」中查看。"));
    for (const t of workflows) {
      const b = el("button", "entry");
      b.type = "button";
      b.dataset.workflowId = t.id;
      b.setAttribute("aria-current", String(t.id === selected));
      const meta = el("span", "entry-meta");
      meta.append(tag(t), el("time", "", date(t.created_at)));
      b.append(el("strong", "", "#" + t.issue_number + "  " + t.title), meta);
      b.onclick = () => {
        if (busy) return;
        notice("");
        selectTask(t.id);
        refresh();
      };
      list.append(b);
    }
  }
  function updateIssue() {
    const item = issues.find(i => String(i.issue_number) === $("issue").value);
    $("new-repository").textContent = item?.repository || "";
    $("issue-description").textContent = item?.description || "暂无可用样例。";
    $("submit-task").disabled = !item || busy;
  }
  function historyView(events) {
    const body = el("div", "receipts");
    const panel = fold("审批记录与代码差异", body);
    panel.addEventListener("toggle", async () => {
      if (!panel.open || body.childElementCount) return;
      const identity = session;
      body.textContent = "正在读取回执…";
      try {
        const reviews = await Promise.all(events.map(e => api("reviews/" + e.receipt_id)));
        if (identity !== session || !panel.isConnected) return;
        body.replaceChildren();
        for (const view of reviews) {
          const action = {workspace:"修改代码", test:"运行测试", github:"模拟交付"}[view.kind];
          body.append(el("strong", "", action + " · " + title(view.receipt.decision)),
            fields({"决定时间":date(view.receipt.decided_at), "回执编号":view.receipt.decision_id,
              "操作摘要":view.action_digest, "审批摘要":view.review_digest}));
          if (view.kind === "workspace") body.append(diff(view.details.diff, false));
        }
      } catch (error) {
        if (identity !== session || !panel.isConnected) return;
        body.textContent = "回执读取失败，可收起后重试。";
        errorMessage(error);
      }
    });
    return panel;
  }
  function showRounds(t) {
    const wrap = el("section", "history");
    wrap.append(el("h2", "", "修复记录"));
    if (!t.rounds?.length) wrap.append(el("p", "", "尚无已记录的提案。"));
    for (const r of t.rounds || []) {
      const item = el("section", "attempt");
      const head = el("div", "heading");
      head.append(el("h3", "", "第 " + r.round + " 轮"), el("strong", "", r.outcome && title(r.outcome)));
      item.append(head);
      const stages = el("div", "steps");
      for (const [name, value] of [["提案",r.proposal_status], ["编辑",r.edit_status], ["开发测试",r.test_status]]) {
        stages.append(el("span", value === "failed" ? "error" : "", name + " " + (value ? title(value) : "—")));
      }
      item.append(stages);
      if (r.feedback_codes?.length) item.append(el("p", "error", r.feedback_codes.map(title).join("、")));
      item.append(fold("本轮执行证据", fields({
        "提案耗时": fmt(r.elapsed_ms, " ms"), "快照摘要": r.snapshot_digest,
        "测试证据": r.evidence_digest
      })));
      const decisions = t.events.filter(e => e.round === r.round && e.receipt_id);
      if (decisions.length) item.append(historyView(decisions));
      wrap.append(item);
    }
    return wrap;
  }
  function downloadTrace(report, filename = "aetheros-trace.json") {
    const data = new Blob([JSON.stringify(report, null, 2) + "\n"], {type:"application/json"});
    const link = el("a");
    const url = URL.createObjectURL(data);
    link.href = url;
    link.download = filename;
    link.click();
    setTimeout(() => URL.revokeObjectURL(url), 1000);
  }
  function traceView(t) {
    const wrap = el("section", "trace");
    const body = el("div");
    body.hidden = true;
    body.id = "trace-data";
    const toggle = button("trace-toggle", "", "核对执行记录", async () => {
      const open = body.hidden;
      body.hidden = !open;
      toggle.setAttribute("aria-expanded", String(open));
      toggle.textContent = open ? "收起执行记录" : "核对执行记录";
      if (!open || body.childElementCount) return;
      const identity = session;
      toggle.disabled = true;
      body.textContent = "正在核对审批回执和执行记录…";
      try {
        const report = await api("workflows/" + t.id + "/trace");
        if (identity !== session || selected !== t.id || !body.isConnected) return;
        const metrics = el("div", "trace-metrics");
        for (const [key, value] of [["审批回执",report.receipts], ["已启动执行",report.dispatches],
                                   ["任务总耗时", fmt(report.elapsed_ms, " ms")]]) {
          const metric = el("div");
          metric.append(el("small", "", key), el("strong", "", value));
          metrics.append(metric);
        }
        if (report.totals) {
          const counts = report.totals;
          for (const [key, value] of [
            ["排队", fmt(report.queue_ms, " ms")], ["审批等待", fmt(counts.review_ms, " ms")],
            ["模型调用", fmt(counts.model_calls)], ["已核验取证", fmt(counts.verified_reads)],
            ["输入 token", fmt(counts.usage?.prompt_tokens)], ["输出 token", fmt(counts.usage?.completion_tokens)],
            ["模型总耗时", fmt(counts.provider_ms, " ms")], ["开发测试", fmt(counts.test_ms, " ms")]
          ]) {
            const metric = el("div");
            metric.append(el("small", "", key), el("strong", "", value));
            metrics.append(metric);
          }
        }
        body.replaceChildren(metrics);
        for (const round of report.rounds) {
          const heading = el("h3", "", "第 " + round.round + " 轮");
          heading.append(el("small", "", "提案耗时 " + fmt(round.proposal?.elapsed_ms, " ms")));
          body.append(heading);
          for (const call of round.proposal?.calls || []) {
            const line = el("div", "trace-model");
            const ms = ns => ns == null ? "未提供" : Math.round(ns / 1e6) + " ms";
            line.append(el("strong", "", "模型 #" + call.ordinal), el("span", "", call.action || "单次生成"),
              el("strong", "", fmt(call.provider_ms, " ms")),
              el("small", "", "输入 " + fmt(call.usage?.prompt_tokens) + "　输出 " +
                 fmt(call.usage?.completion_tokens) + " token　·　" + call.call),
              el("small", "", "加载 " + ms(call.timings_ns.load_duration) + "　预填充 " +
                 ms(call.timings_ns.prompt_eval_duration) + "　生成 " + ms(call.timings_ns.eval_duration)));
            if (call.tool) line.append(el("small", "", "MCP · " + call.tool.kind + "　" +
              ms(call.tool.mcp_ns) + "　" + call.tool.hits + " 条"));
            body.append(line);
          }
          for (const action of round.actions) {
            const name = {edit:"修改", test:"开发测试", delivery:"模拟交付"}[action.kind];
            const state = !action.dispatched ? "未启动" : ({
              succeeded:"成功", failed:"失败", reconciled_succeeded:"核实成功",
              reconciled_failed:"核实失败", reconciled_not_applied:"核实未执行"
            }[action.effect_status] || "待核实");
            const row = el("div", "trace-action");
            row.append(el("strong", "", name), el("span", "", title(action.decision)),
              el("strong", ["失败","待核实"].includes(state) ? "error" : "", state),
              el("small", "", "等待审批 " + fmt(action.review_ms, " ms") +
                (action.dispatched ? "　执行 " + fmt(action.execution_ms, " ms") : "")));
            body.append(row);
          }
        }
        body.append(el("p", "", "导出文件保留状态、耗时和任务内代号，省略账号、源码、凭证和原始编号。"),
          button("download-trace", "", "下载脱敏记录 · JSON", () => downloadTrace(report)));
      } catch (error) {
        if (identity !== session || !body.isConnected) return;
        body.textContent = "无法核对完整记录，未生成导出文件。请收起后重试。";
        if (error.status === 401) errorMessage(error);
      } finally {
        toggle.disabled = false;
      }
    });
    toggle.setAttribute("aria-expanded", "false");
    toggle.setAttribute("aria-controls", body.id);
    wrap.append(toggle, body);
    return wrap;
  }
  function rail(t) {
    const panel = el("section", "rail");
    panel.append(el("h2", "", "执行明细"), fields({
      "修复轮次": (t.round || 0) + " / 2", [localModel ? "本地模型请求" : "模拟请求"]: fmt(t.provider_attempts),
      "提案来源": localModel ? "Qwen3 8B · 本地 CPU" : "预设回复",
      "Token 用量": fmt(t.total_tokens), "预估费用": fmt(t.estimated_micro_usd, " 微美元"),
      "更新时间": date(t.updated_at)
    }));
    const log = el("ol", "timeline");
    const decisions = {editing:"处理修改决定", testing:"处理测试决定", delivering:"处理交付决定"};
    for (const event of [...(t.events || [])].reverse()) {
      const li = el("li");
      li.append(el("span", "", (event.round ? "第 " + event.round + " 轮　" : "") + (decisions[event.status] || title(event.status))),
        el("time", "", date(event.at).slice(-8)));
      if (event.reason) li.append(el("small", "", title(event.reason)));
      log.append(li);
    }
    panel.append(el("h2", "", "执行轨迹"), log);
    return panel;
  }
  function diff(text, current = true) {
    const pre = el("pre", "diff");
    if (current) pre.id = "diff";
    for (const line of text.split(/(?<=\n)/)) {
      const cls = /^@@|^--- |^\+\+\+ /.test(line) ? "file" :
        line.startsWith("+") ? "add" : line.startsWith("-") ? "remove" : "";
      pre.append(el("span", cls, line));
    }
    return pre;
  }
  function agentView(t) {
    const box = el("section", "agent-evidence");
    const row = t.agent_rounds.at(-1);
    const actions = row.steps.map(s => s.action === "search" ? "search · " + s.count + " 条"
      : s.action === "read" ? "read · #" + s.rank : s.action || "未确认");
    box.append(el("h3", "", "Qwen3  ·  第 " + row.round + " 轮"),
      el("strong", "actions", actions.join("  →  ")));
    for (const hit of row.citations) {
      box.append(el("h3", "citation", "BM25  ·  " + hit.path + "  L" + hit.start + "–" + hit.end),
        el("pre", "source", hit.text),
        el("small", "", "只读版本 " + hit.revision.slice(0, 12) + "  ·  内容 " + hit.sha256.slice(0, 12)));
    }
    const test = t.rounds.find(r => r.round === row.round)?.test_status;
    box.append(el("p", "", "开发测试　" + (test ? title(test) : "未执行")),
      fold("核对完整版本与动作回执", el("pre", "json", JSON.stringify(row, null, 2))));
    return box;
  }
  function approval(t, review) {
    const box = el("section", "review");
    box.id = "review-detail";
    const details = review.details;
    const kind = review.kind;
    const action = {workspace:"修改代码", test:"运行测试", github:"模拟交付"}[kind];
    const heading = {workspace:"审核代码修改", test:"审核开发测试", github:"审核模拟交付"}[kind];
    box.append(el("h2", "", heading || "审核操作"));
    if (review.reason) box.append(el("p", "error", title(review.reason)));
    if (kind === "workspace") {
      if (review.status === "pending" && review.review_hint === "same_python_ast") {
        const warning = el("div", "unchanged-warning");
        warning.setAttribute("role", "note");
        warning.append(el("strong", "", "请核对这次修改是否修复了问题"),
          el("p", "", "候选与原文件的 Python 语法树相同。差异可能只涉及格式或注释。若要修改运行逻辑，建议先拒绝这份候选。"));
        box.append(warning);
      }
      box.append(el("p", "", "批准后，执行进程将写入本轮本地副本。开发测试需另行审批。"));
    } else if (kind === "test") {
      const backend = details.backend;
      box.append(fields({"测试配置":details.command_id, "执行命令": backend.argv.join(" "),
        "快照文件": details.snapshot.files.map(f => f.path).join("、"),
        "网络": backend.network === "none" ? "禁用" : backend.network,
        "超时": fmt(backend.limits.timeout_seconds, " 秒"), "快照摘要":details.snapshot_digest}));
    } else if (kind === "github") {
      const plan = details.plan;
      box.append(el("p", "", "在本地模拟创建新分支和草稿 PR，不会向 GitHub 发送请求。"),
        fields({"仓库":plan.base.repository_full_name, "父提交":plan.base.commit_sha,
          "新分支":details.head_branch, "PR 标题":plan.title, "PR 正文":plan.body}));
    }
    if (t.agent_rounds?.length) {
      const pair = el("div", "agent-review");
      pair.append(agentView(t));
      if (details.diff) pair.append(diff(details.diff));
      box.append(pair);
    } else if (details.diff) box.append(diff(details.diff));
    box.append(fold("完整审批内容与核验摘要", el("pre", "json", JSON.stringify(review,null,2))));
    const bar = el("div", "decisions");
    const expired = !(new Date(review.expires_at).getTime() > Date.now());
    const valid = action && review.status === "pending" && !expired && !sent.has(review.review_id)
                  && {workspace:"awaiting_edit",test:"awaiting_test",github:"awaiting_delivery"}[kind] === t.status;
    if (valid) {
      bar.append(button("deny-button", "danger", "拒绝", () => decide(t, review, "denied")),
        button("approve-button", "primary", "批准" + action, () => decide(t, review, "approved")));
      box.append(el("p", "note", "仅针对本次操作，有效期至 " + date(review.expires_at)));
    } else if (review.status === "approved" || review.status === "denied") {
      bar.append(el("strong", "", title(review.status) + "，等待执行进程处理"));
    } else {
      bar.append(el("strong", "error", expired ? "审批已过期" :
        sent.has(review.review_id) ? "决定已发送，请核对记录。" : "此项暂不可审批，请刷新核对。"));
    }
    box.append(bar);
    return box;
  }
  function renderTask(t, review) {
    const key = JSON.stringify([t, review?.review_digest, review?.status, review?.review_hint, sent.has(t.review_id),
      Date.parse(review?.expires_at) <= Date.now()]);
    if (rendered === key) return;
    if (terminal.has(t.status) && !$("status-message").classList.contains("error")) notice("");
    const target = $("task-detail");
    const head = el("div", "heading");
    head.append(el("h1", "", t.title), tag(t));
    const columns = el("div", "columns");
    const article = el("div", "body");
    if (review) article.append(approval(t, review));
    else {
      const summary = el("section", "summary");
      summary.append(el("h2", "", state(t)), el("p", "", cancelling(t) ?
        "取消请求已记录。已启动的操作仍需核实结果，请等待最终状态。" :
        localModel && t.status === "proposing" ? "Hermes 正在等待本地 Qwen3 生成提案。写入前需要你确认。" :
        guidance[t.status] || "等待本地执行进程更新任务。"));
      if (t.reason && t.reason !== t.status) summary.append(el("p", "error", title(t.reason)));
      if (t.agent_rounds?.length) summary.append(agentView(t));
      if (t.draft_commit) summary.append(fields({"本地提交":t.draft_commit}));
      if (localModel && t.status === "published") {
        summary.append(button("download-patch", "", "下载已测试的补丁与回执 · JSON", async () => {
          const identity = session;
          try {
            const artifact = await api("workflows/" + t.id + "/patch");
            if (identity === session && selected === t.id) downloadTrace(artifact, "aetheros-patch.json");
          } catch (error) {
            if (identity === session) notice("无法核对交付记录，请重新登录并检查任务。", true);
          }
        }));
        const reasons = {
          accepted: "接受补丁",
          incorrect: "退回 · 行为与需求不符",
          not_reproducible: "退回 · 未能复现",
          needs_review: "退回 · 需要补充说明"
        };
        const panel = el("div", "acceptance");
        panel.append(el("h3", "", "补丁验收"));
        if (t.feedback) {
          panel.append(el("p", "", reasons[t.feedback.reason] + "　" + date(t.feedback.at)));
        } else {
          panel.append(el("p", "", "请在复验后记录结论。提交后仅留档，不触发执行或发布。"));
          const choice = el("select");
          choice.id = "acceptance-reason";
          choice.setAttribute("aria-label", "验收结论");
          choice.append(new Option("选择验收结论", ""));
          for (const [key, value] of Object.entries(reasons)) choice.append(new Option(value, key));
          panel.append(choice, button("save-acceptance", "", "记录验收", () => {
            if (!choice.value) return notice("请先选择验收结论。", true);
            if (t.id === selected) write("workflows/" + t.id + "/feedback",
              {draft_commit:t.draft_commit, reason:choice.value});
          }));
        }
        summary.append(panel);
      }
      if (t.status === "unknown") {
        const previous = [...t.events].reverse().find(e =>
          ["proposing", "editing", "testing", "delivering"].includes(e.status));
        const check = {
          proposing:"核对提案预留与模型结算，确认调用是否完成。",
          editing:"核对修改回执、文件摘要和工作区租约。",
          testing:"核对测试快照、容器退出状态与清理记录。",
          delivering:"核对本地 Git 对象、分支及模拟草稿记录。"
        }[previous?.status] || "核对最后一项操作的执行回执。";
        const panel = el("div", "reconcile");
        panel.append(el("h3", "", "需要维护者核对"),
          el("p", "", check + " 展开下方执行记录，保存任务编号。任务已冻结，不会自动重试。"),
          el("code", "", t.id));
        summary.append(panel);
      }
      if (terminal.has(t.status)) summary.append(traceView(t));
      article.append(summary);
    }
    article.append(showRounds(t), fold("任务与版本", fields({
      "任务编号":t.id, "父提交":t.base_commit, "创建时间":date(t.created_at)
    })));
    if (!terminal.has(t.status) && !cancelling(t)) {
      article.append(button("cancel-task", "danger", "取消任务", () => write("workflows/" + t.id + "/cancel", {})));
    }
    columns.append(article, rail(t));
    target.replaceChildren(el("div", "repo", t.repository + "  /  #" + t.issue_number), head,
      el("p", "", t.description), columns);
    Object.assign(target.dataset, {status:t.status, workflowId:t.id, round:t.round});
    target.hidden = false;
    $("loading").hidden = true;
    rendered = key;
  }

  async function refresh(initial = false) {
    if (!token || busy) return;
    const id = ++refreshId;
    polling = true;
    try {
      const data = await api("workflows");
      if (id !== refreshId) return;
      workflows = data.workflows;
      if (initial || !issues.length) {
        localModel = ["local_qwen", "local_agent"].includes(data.mode);
        const name = data.mode === "local_agent" ? "本地 Agent" : localModel ? "本地 Qwen3" : "离线演示";
        if ($("repair-runs").hidden) document.querySelector(".mode").textContent = name;
        else $("repair-runs").dataset.previous = name;
        document.querySelector(".scope").textContent = (localModel
          ? "合成 Issue 由 Qwen3 8B 在断网容器中生成修复建议。"
          : "使用合成 Issue 和预设模型回复。") + "编辑与测试在本机执行，GitHub 交付仅作模拟。";
        issues = data.issues;
        $("issue").replaceChildren(...issues.map(i => new Option("#" + i.issue_number + "  " + i.title, i.issue_number)));
        updateIssue();
      }
      if (initial && location.hash === "#repair-runs") return openReplay();
      if (initial && location.hash === "#projects") return openReplay(true);
      if (initial || (!selected && $("intake").hidden && $("repair-runs").hidden)) {
        const saved = workflows.find(t => "#task-" + t.id === location.hash);
        selectTask(saved?.id || workflows[0]?.id || "");
      }
      renderList();
      if (!selected) return;
      const task = await api("workflows/" + selected);
      if (id !== refreshId) return;
      const review = task.review_id && pending(task) && !cancelling(task) ?
        await api("reviews/" + task.review_id) : null;
      if (id === refreshId && task.id === selected && (!review || review.review_id === task.review_id)) {
        if (watch && task.events.length < watch.applied) return;
        renderTask(task, review);
        follow(task);
      }
    } catch (error) {
      if (id === refreshId) errorMessage(error);
    } finally {
      if (id === refreshId) polling = false;
    }
  }
  async function write(path, body, review) {
    if (busy || !token) return;
    busy = true;
    const identity = session;
    refreshId++;
    polling = false;
    if (review) sent.add(review.review_id);
    for (const b of document.querySelectorAll("#app-shell button, #issue")) b.disabled = true;
    notice("");
    try {
      const result = await api(path, body);
      if (identity !== session) return;
      if (path === "workflows") {
        intakeRequest = null;
        selectTask(result.id);
      }
      notice(review ? "决定已记录，由执行进程继续处理。" : path === "workflows" ?
        "任务已提交。" : path.endsWith("/feedback") ? "验收结论已记录。" : "取消请求已记录，等待执行进程确认。");
    } catch (error) {
      if (identity === session) errorMessage(error, true);
    } finally {
      if (identity === session) {
        busy = false;
        for (const b of document.querySelectorAll("#app-shell button, #issue")) b.disabled = false;
        updateIssue();
        refresh();
      }
    }
  }
  function decide(t, review, decision) {
    if (t.id !== selected || sent.has(review.review_id)) return;
    if (!(Date.parse(review.expires_at) > Date.now())) return refresh();
    write("reviews/" + review.review_id + "/decision", {
      request_id:review.request_id, action_digest:review.action_digest, review_digest:review.review_digest, decision
    }, review);
  }
  $("login-form").onsubmit = async (event) => {
    event.preventDefault();
    const entered = $("token-input").value.trim();
    reset();
    if (!entered) return;
    token = entered;
    const identity = session;
    $("login-button").disabled = true;
    try {
      const user = await api("me");
      if (identity !== session) return;
      $("identity").textContent = user.owner_id;
      $("login-view").hidden = true;
      $("session").hidden = $("app-shell").hidden = false;
      await refresh(true);
    } catch (error) {
      if (identity === session) {
        reset();
        errorMessage(error);
      }
    }
  };
  $("show-repair-runs").onclick = () => openReplay();
  $("show-projects").onclick = () => openReplay(true);
  $("new-task").onclick = () => {
    refreshId++;
    polling = false;
    notice("");
    selectTask("");
    $("issue").focus();
  };
  $("issue").onchange = () => {intakeRequest = null; updateIssue();};
  $("task-form").onsubmit = (event) => {
    event.preventDefault();
    const item = issues.find(i => String(i.issue_number) === $("issue").value);
    if (!item || busy) return;
    intakeRequest ||= crypto.randomUUID();
    write("workflows", {request_id:intakeRequest, repository:item.repository, issue_number:item.issue_number});
  };
  $("logout-button").onclick = () => {
    reset();
    history.replaceState(null, "", location.pathname);
    $("token-input").focus();
  };
  $("refresh-button").onclick = () => {notice(""); refresh();};
  window.addEventListener("pagehide", reset);
  setInterval(() => {
    if (!token || busy || polling || document.hidden || $("app-shell").hidden) return;
    // Reconcile changes outside the task stream (e.g. another tab's approval).
    if (!watch || watch.mode !== "live" || watch.received > watch.applied ||
        Date.now() - lastRead > 15000) refresh();
  }, 2200);
})();
