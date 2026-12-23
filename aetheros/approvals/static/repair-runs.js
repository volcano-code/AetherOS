// The server only supplies the public replay. Keep evidence, including code, as text.
const statusNames = {
  passed: "通过复验", regression_failed: "回归失败", native_failed: "原生测试失败",
  independent_failed: "独立判题失败", recheck_failed: "复验不一致", apply_failed: "应用失败",
  invalid: "无效编辑", off_scope: "超出范围", stopped: "已停止", unknown: "待核实",
  public_failed: "公开样例失败", invalid_rank: "候选序号无效", invalid_decision: "诊断决策无效",
  no_matches: "未定位", read_limit: "已达读取上限", setup_failed: "启动检查失败，可修复后重试"
};
const number = value => value == null ? "未确认" : value.toLocaleString("zh-CN");
const cost = row => (row.tokens == null ? "Token 未确认" : number(row.tokens) + " Token")
  + " · " + number(row.elapsed_ms) + " ms";
const statusName = code => Object.hasOwn(statusNames, code) ? statusNames[code] : code;

export function render(root, data, {el, fold, diff, recount, live, errorMessage}) {
  const title = el("div", "heading");
  const verify = el("button", "", "重新核算");
  verify.type = "button";
  verify.id = "recount-repair-runs";
  verify.setAttribute("aria-describedby", "recount-note");
  title.append(el("h1", "", "跨仓修复复盘"), verify);
  const report = el("div", "recount-result");
  report.id = "recount-note";
  report.setAttribute("role", "status");
  report.textContent = "可重新校验离线记录并核算冻结成绩。不会重跑模型或测试。";
  verify.onclick = async () => {
    verify.disabled = true;
    report.classList.remove("error");
    report.textContent = "正在逐题核对判题记录…";
    try {
      const checked = await recount();
      if (!report.isConnected) return;
      const equal = ["version", "index_sha256", "data_sha256"].every(k => data[k] === checked[k])
        && ["A", "B"].every(arm => Object.entries(data.totals[arm])
          .every(([k, v]) => checked.totals[arm][k] === v));
      if (!equal) throw new Error();
      report.textContent = "核算一致。已核对文件摘要、冻结评测的逐题判定、累计 Token 和耗时。";
    } catch (error) {
      if (!report.isConnected) return;
      if (error.status === 401) return errorMessage(error);
      report.classList.add("error");
      report.textContent = "核算失败。当前结果未经确认，请重新打开复盘并核对安装包。";
    } finally {
      verify.disabled = false;
    }
  };

  const totals = el("div", "repair-totals");
  for (const [arm, label] of [["A", "首次编辑"], ["B", "最终提交"]]) {
    const count = data.totals[arm];
    const cell = el("div");
    cell.append(el("span", "", label), el("strong", "", count.passed + " / " + count.total),
      el("span", "", "题通过"), el("small", "", cost(count)));
    totals.append(cell);
  }

  function stage(run) {
    const box = el("section", "repair-stage");
    const top = el("div", "heading");
    const status = statusName(run.status);
    top.append(el("h3", "", run.label), el("span", "tag " + (run.status === "passed" ? "good" : "error"), status));
    const rows = el("dl");
    const row = (title, value) => rows.append(el("dt", "", title), el("dd", "", value));
    const score = suites => suites.map(s => {
      const name = {native:"原生", regression:"回归", independent:"独立"}[s.suite];
      return name + " " + s.matched + "/" + s.total;
    }).join("　");
    row("累计用量", cost(run));
    row("定位", run.selected || "未定位");
    const skipped = {
      invalid: "结构检查未通过，未执行判题",
      public_failed: "公开样例未通过，未执行判题",
      apply_failed: "补丁应用失败，未执行判题",
      unknown: "执行结果待核实"
    };
    row("判题", score(run.after) || skipped[run.status] || "未进入判题阶段");
    const uncertain = ["unknown", "recheck_failed"].includes(run.status);
    row("干净复验", score(run.clean) || (uncertain ? "结果待核实" : "未执行"));
    box.append(top, rows);
    // Keep structural refusals visible without expanding a long candidate list.
    const conclusion = run.steps.findLastIndex(step => step.label === "本次编辑结论");
    if (run.steps.length) box.append(timeline(run.steps, Math.max(0, conclusion)));
    else box.append(el("p", "", "无过程记录"));
    return box;
  }

  function timeline(records, openIndex = 0) {
    const steps = el("ol", "repair-steps");
    records.forEach((step, index) => {
      const entry = el("li");
      const content = el("div");
      if (step.text) content.append(el("p", "", step.text));
      if (step.code) content.append(diff(step.code, false));
      const item = fold(step.label, content);
      item.open = index === openIndex;
      entry.append(item);
      steps.append(entry);
    });
    return steps;
  }

  function supplement(kind, title, caption, records) {
    const section = el("section", "repair-supplement repair-" + kind);
    section.setAttribute("aria-label", title);
    section.append(el("h2", "", title), el("p", "", caption), timeline(records));
    return section;
  }

  const panel = el("section", "repair-live");
  panel.hidden = true;
  const controls = el("div", "live-controls");
  const start = el("button", "primary");
  const refresh = el("button", "", "刷新进度");
  start.type = refresh.type = "button";
  start.id = "repair-live-start";
  refresh.id = "repair-live-refresh";
  controls.append(el("h3", "", "本机运行 · 新纠错策略"), start, refresh);
  const progress = el("p", "live-progress");
  progress.setAttribute("role", "status");
  const trace = el("div");
  const scope = "新策略全程离线，最多 6 次本地推理。使用临时索引验证编辑，仅对通过公开样例的最终方案执行隔离判题。结果和用量不计入冻结成绩。";
  panel.append(controls, el("p", "", scope), progress, trace);
  let selected;
  async function requestLive(body) {
    start.disabled = refresh.disabled = true;
    progress.textContent = body ? "正在提交 " + body.case + "…" : "正在读取进度…";
    trace.replaceChildren();
    try {
      const job = await live(body);
      if (!panel.isConnected) return;
      panel.hidden = !job.enabled;
      if (!job.enabled) return;
      const states = {idle:"待启动", running:"运行中，点击刷新进度查看最新记录",
        passed:"已通过", failed:"未通过", unknown:"结果待核实，已暂停新任务。请核对本机容器和任务记录后重启工作台"};
      const item = data.cases.find(record => record.key === job.case);
      const words = [item ? "最近运行 " + item.key + " · " + item.title : job.case];
      words.push(states[job.state] || states.unknown);
      if (job.status && job.status !== job.state) words.push(statusName(job.status));
      if (job.state !== "idle") words.push(cost(job));
      progress.textContent = words.filter(Boolean).join(" · ");
      if (job.steps.length) {
        const last = job.steps.findLastIndex(step => step.label === "本次编辑结论");
        trace.append(timeline(job.steps, last < 0 ? job.steps.length - 1 : last));
      }
      start.disabled = !["idle", "passed", "failed"].includes(job.state);
    } catch (error) {
      if (!panel.isConnected) return;
      if (error.status === 401) return errorMessage(error);
      panel.hidden = false;
      progress.textContent = body ? "提交结果未确认，请先刷新进度，勿重复提交。"
        : "无法读取本机运行状态，请检查服务后刷新进度。";
    } finally {
      refresh.disabled = false;
    }
  }
  refresh.onclick = () => requestLive();
  start.onclick = () => {
    const item = selected;
    if (start.disabled || !panel.isConnected || !window.confirm(
      "确认在本机运行 " + item.key + " · " + item.repo + "？\n" + item.title + "\n\n" + scope
    )) return;
    requestLive({case: item.key});
  };

  const picker = el("div", "repair-cases");
  picker.setAttribute("role", "group");
  picker.setAttribute("aria-label", "选择缺陷");
  const current = el("div", "repair-detail");
  current.id = "repair-detail";
  function select(item, button) {
    selected = item;
    start.textContent = "运行 " + item.key;
    for (const other of picker.children) other.setAttribute("aria-pressed", String(other === button));
    const detail = el("div", "repair-issue");
    detail.append(el("h2", "", item.title), el("p", "", item.issue));
    const stages = el("div", "repair-stages");
    stages.append(...item.runs.map(stage));
    const toggle = el("button");
    toggle.type = "button";
    toggle.onclick = () => {
      const all = [...stages.querySelectorAll("details")];
      const show = all.some(item => !item.open);
      for (const step of all) step.open = show;
    };
    const entries = [...stages.querySelectorAll("details")];
    const update = () => {
      toggle.textContent = entries.every(step => step.open) ? "收起冻结步骤" : "展开冻结步骤";
    };
    for (const entry of entries) entry.addEventListener("toggle", update);
    update();
    if (entries.length) detail.prepend(toggle);
    current.replaceChildren(detail, panel, stages);
    const review = data.review?.[item.key];
    if (review?.length) {
      current.append(supplement("review", item.key + " · 开发复验",
        "冻结后对当前缺陷重新验证。此处的编辑、隔离测试和用量单独记录，不计入冻结成绩。", review));
    }
  }
  for (const item of data.cases) {
    const choice = el("button", "repair-case");
    choice.type = "button";
    choice.setAttribute("aria-controls", current.id);
    choice.append(el("small", "", item.key + " · " + item.repo), el("strong", "", item.title));
    choice.onclick = () => select(item, choice);
    picker.append(choice);
  }
  select(data.cases[0], picker.firstElementChild);
  const sources = el("dl");
  sources.append(el("dt", "", "冻结索引"), el("dd", "", data.index_sha256),
    el("dt", "", "回放文件"), el("dd", "", data.data_sha256));
  root.replaceChildren(title, report, totals,
    el("p", "", "冻结评测每题只跑一次。首次编辑与最终提交来自同一条轨迹，Token 和耗时为累计值。"),
    picker, current);
  const jumps = el("div", "repair-jumps");
  jumps.setAttribute("role", "group");
  jumps.setAttribute("aria-label", "跳转到补充实验");
  const jump = (label, selector) => {
    const link = el("button", "", label);
    link.type = "button";
    link.onclick = () => {
      const section = root.querySelector(selector);
      if (!section || section.closest("[hidden]")) return;
      const heading = section.querySelector("h2");
      heading.tabIndex = -1;
      heading.focus({preventScroll:true});
      section.scrollIntoView({block:"start"});
    };
    jumps.append(link);
  };
  if (data.review) jump("当前题开发复验", ".repair-review");
  for (const [key, steps] of Object.entries(data.reserve || {})) {
    const label = key === "K1" ? "K1 · 图像缩放" : "K2 · JSON 解析";
    root.append(supplement(key, "新题独立评测 · " + label,
      "冻结新策略后从父版本独立运行一次。未复用旧答案，两个新题与原四题分开计分。", steps));
    jump(label, ".repair-" + key);
  }
  if (data.fault?.length) {
    root.append(supplement("fault", "真实模块 · 人工注入错误",
      "沿用 Q1 的定位结果，人工替换首次编辑。只验证执行失败后的自主纠错，不计入成功率。", data.fault));
    jump("真实模块纠错", ".repair-fault");
  }
  if (data.synthetic?.length) {
    root.append(supplement("synthetic", "合成样例 · 纠错验证",
      "独立的合成任务用于检查 Agent 能否依据执行反馈纠错。结果与用量不计入开源缺陷的冻结成绩。", data.synthetic));
    jump("合成样例", ".repair-synthetic");
  }
  if (jumps.children.length) picker.before(jumps);
  root.append(fold(data.version + " · 核对 SHA-256 摘要", sources));
  requestLive();
}
