// One renderer for the authenticated workbench and the standalone offline review.
// Only text nodes are populated from evidence. There is no execution or storage API.
const evNode = (tag, cls, ...items) => {
  const element = document.createElement(tag);
  if (cls) element.className = cls;
  element.append(...items);
  return element;
};
const evBox = (cls, ...items) => evNode("div", cls, ...items);
const evText = (value, cls = "") => evNode("p", cls, value);
const evStrong = value => evNode("strong", "", value);
const evTag = value => evNode("span", "ev-tag", value);
const evH = value => evNode("h3", "", value);
const evNum = x => new Intl.NumberFormat("en-US").format(x);
const evPct = value => (100 * value).toFixed(1) + "%";
const evSigned = value => (value > 0 ? "+" : "") + value;
const evDuration = ms => (ms / 1000).toFixed(1) + " 秒";
const evButton = (title, action, cls = "") => {
  const b = evNode("button", cls, title);
  b.type = "button";
  b.addEventListener("click", action);
  return b;
};
const evSelected = (el, yes) => el.setAttribute("aria-pressed", String(yes));
const evStage = (head, body, pass = true) => evBox(pass ? "ev-mark" : "ev-mark ev-miss",
  evStrong(head), evText(body));
const evLabel = {
  ambiguous:"同名函数无法区分", not_located:"尚未定位", wrong_location:"目标定位错误",
  no_progress:"重复失败，已停止", no_pass:"公开检查未通过", decline:"模型放弃",
  hidden_failed:"保留输入未通过", budget_exhausted:"用完编辑预算",
  invalid:"未形成有效修改", failed:"公开测试失败", independent_failed:"独立验收失败",
  invalid_expression:"表达式无效", unchanged:"修改没有生效", unbound_local:"局部变量未绑定",
  unsupported:"超出编辑范围", invalid_anchor:"无效行号", protected_effect:"涉及受保护的操作",
  declined:"模型放弃受限编辑", duplicate_ast:"修改与前次等价", invalid_edit:"编辑被拒绝",
  wrong_result:"结果仍不符", static_reject:"静态校验拦截", public_fail:"公开检查失败",
  diagnosis:"定位与诊断", public_pass:"公开检查通过", incomplete:"执行不完整",
  compile_error:"未通过编译检查", expected_guard:"条件保护不符合编辑要求",
  unknown_attribute:"引用未知属性", new_call:"引入新调用", signature_mismatch:"参数与原函数不匹配",
  verified:"独立验收通过"
};
const evReason = value => evLabel[value] || value || "未通过";
const evStats = (entries, missed=false) => evBox(missed?"ev-stats ev-shortfall":"ev-stats", ...entries.map(([k,v]) =>
  evBox("", evNode("span","",k), evStrong(v))));
const evHero = (tag, title, sub) => evBox("ev-hero",evTag(tag),evNode("h2","",title),evText(sub));
const evDisclosure = (name, ...children) => evNode("details","",evNode("summary","",name),...children);

function evReview(root, cases) {
  const pick = evBox("ev-segment");
  const header = evBox("ev-line", evH("natural_list"), pick);
  const issue = evText("空列表应返回空字符串。单项列表要保留它唯一的元素，多项列表的连接方式保持不变。");
  const patch = evNode("pre", "ev-patch");
  patch.tabIndex = 0;
  const left = evBox("ev-diff", header, issue, patch, evText("humanize   /   src/humanize/lists.py", "ev-code"));
  const results = evBox("ev-result");
  results.setAttribute("aria-live", "polite");
  const right = evBox("ev-review", evTag("REVIEW  /  审核台"),results);
  let active = 0;
  function step(index) {
    const item = cases[active];
    const good = item.independent.after === 0;
    const controls = evBox("ev-actions");
    const reset = evButton("重新演练", () => step(0));
    const stop = evButton("拒绝提案", () => step(-1));
    results.replaceChildren();
    if (index < 0) {
      results.append(evH("已拒绝，未运行测试"),evText("本次决定只在浏览器内生效，归档保持原样。"));
      controls.append(reset);
    } else if (index === 0) {
      results.append(evH("允许这份修改进入测试吗？"),
        evText("检查新增条件会命中哪些输入。你可以停止，也可以逐步查看当时的真实测试记录。"));
      controls.append(evButton("查看公开测试", () => step(1), "ev-primary"), stop);
    } else {
      const score = r => (r.total - r.after) + " / " + r.total;
      results.append(evStage("01　公开测试　" + score(item.public),
        "原版失败 " + item.public.before + " 项，候选失败 " + item.public.after + " 项。"));
      if (index === 1) {
        results.append(evText("空列表通过了。其余输入仍待单独检验。"));
        controls.append(evButton("查看独立验收", () => step(2), "ev-primary"), reset);
      } else {
        results.append(evStage("02　独立验收　" + score(item.independent), good ?
          "保留测试全部通过，可以核对导出的交付包。" : "长度为 1 的列表也被清空了，独立测试检出了回归。",good));
        if (!good) {
          results.append(evH("已拦截交付"),evText("人工构造的过宽修改。系统拒绝导出这份候选。"));
        } else if (index === 2) {
          controls.append(evButton("查看新副本复验", () => step(3), "ev-primary"));
        } else if (item.restored) {
          results.append(evStage("03　已撤回并核对原版",
            "模型提案在新副本重新应用，两组测试均通过。撤回后源文件摘要与原版一致。"),
            evDisclosure("交付包 SHA-256",evNode("code","",item.digest)));
        }
        controls.append(reset);
      }
    }
    results.append(controls);
  }
  function select(index) {
    active = index;
    Array.from(pick.children).forEach((b, i) => evSelected(b, i === active));
    const lines = cases[index].patch.trimEnd().split("\n");
    const start = lines.findIndex(s => s.startsWith("+") && !s.startsWith("+++"));
    patch.replaceChildren(...lines.slice(start).map(s => evNode("span",
      s.startsWith("+") ? "ev-added" : "", s)));
    step(0);
  }
  cases.forEach((_,i) => pick.append(evButton("候选 " + "AB"[i], () => select(i))));
  root.append(evHero("01   /   HUMANIZE", "公开测试通过，就能交付吗？",
    "比较同一缺陷的两份补丁。所有操作均为本地回放，不会执行代码或提交更改。"),
    evBox("ev-split", left, right));
  select(0);
}

const evNotes = {
  E07:"规则通过了公开样例，但在保留输入上失败。模型利用执行反馈在受限选项中调整版本区间，保留从 14.5 开始的判断，去掉错误的上限。",
  E09:"模型把非阻塞传输的判断收紧为关闭。两个规则组也通过了独立判题，这一题没有带来净增。",
  E11:"模型在收集额外模型前，对正负输入共享的控制网络按首次出现顺序去重。两组规则均失败，这是开发集上的模型独胜。",
  F09:"三组的规则候选通过了公开输入。对非法参数的处理发生回归，独立判题未通过。",
  F21:"三组的规则候选通过了公开输入。保留输入发现尾组和计数错误，独立判题未通过。"
};

const evEdits = row => row.trace.filter(t=>t.origin==="model" && t.stage!=="diagnose");
const evExecuted = row => evEdits(row).filter(t=>t.execution!=="static_reject").length;

function evDiagnostic(row) {
  const ref = row.reference;
  const conclusion = {
    outside_search:"当前编辑器只枚举最多三处表达式替换，未找到与上游相同的改法。",
    validator_refused:"能对齐上游改法，校验器拒绝了替换。"+ref.errors.map(evReason).join("、")+"。",
    accepted:"参考修法可以表达，也能通过校验。本次运行没有形成公开通过的候选。"
  };
  return evBox("ev-diagnostic",
    evStrong((row.located?"定位命中":"定位未命中")+"　·　模型编辑执行 "+evExecuted(row)+" / "+evEdits(row).length+" 次"),
    evText(conclusion[ref.result]),
    evText("揭晓后比对参考版本。只检查这种写法，不计入修复成绩。","ev-caption"));
}

function evDetail(root, row) {
  const ok = row.wins[2];
  const source = row.source === "grammar" ? "规则回退" : row.constrained ? "模型 · 受限编辑" : "模型 · 表达式编辑";
  const line = evBox("ev-line",evStrong(row.id + "   /   " + row.repo),
    evNode("span",ok ? "ev-pass" : "ev-fail",ok ? source : evReason(row.reason)));
  const trace = evNode("ol","ev-trace");
  for (const step of row.trace) {
    const label = ({diagnose:"诊断",edit:"编辑",correct:"修正",rule:"规则"})[step.stage] || step.stage;
    const reason = step.execution === "static_reject" && step.error ? "拦截 · "+evReason(step.error) : evReason(step.execution);
    trace.append(evNode("li","",evTag(label),evStrong(reason),evNode("small","",
      step.tokens ? evNum(step.tokens) + " token" : "无模型调用")));
  }
  const status = ok ? "独立通过" : row.submitted ? "公开通过，独立未过" : "没有提交通过公开检查的补丁";
  const verdicts = row.wins.map((ok,i)=>"ABC"[i]+(ok?" 通过":" 未过")).join("　·　");
  root.replaceChildren(line, evText(verdicts, "ev-caption"), evText(row.issue,"ev-issue"),
    ...(evNotes[row.id]?[evText(evNotes[row.id])]:[]),
    ...(row.reference?[evDiagnostic(row)]:[]),
    evText(row.public+" 条公开输入 · "+row.hidden+" 条保留输入","ev-caption"),
    trace, evStage(status, (row.recovered ? "执行失败后修正 · " : "") +
      evNum(row.tokens)+" token · 模型用时 "+evDuration(row.ms), ok));
}

function evTiming(timing, rows) {
  const modes = [["cold","冷启动"],["documents","复用文档向量"],["memory","复用检索结果"]];
  const count = rows.filter(r=>r.submitted).length;
  const failed = rows.filter(r=>!r.submitted).map(r=>r.id).join("、");
  const display = evBox("ev-times");
  display.setAttribute("aria-live","polite");
  const chart = evBox("ev-timing");
  let submitted = false, estimate = false;
  const both = evButton("全部 "+rows.length+" 题",()=>{submitted=false;draw();});
  const ready = evButton("有提案 "+count+" 题",()=>{submitted=true;draw();});
  const observed = evButton("实测回放",()=>{estimate=false;draw();});
  const combined = evButton("含模型估算",()=>{estimate=true;draw();});

  function draw() {
    evSelected(both,!submitted);
    evSelected(ready,submitted);
    evSelected(observed,!estimate);
    evSelected(combined,estimate);
    const metric = submitted ? (estimate ? "review_estimated" : "review") :
      (estimate ? "estimated" : "elapsed");
    const peak = Math.max(...modes.map(([k])=>timing[k][metric].p50));
    display.replaceChildren(evBox("ev-time-row ev-caption",
      evText("缓存状态"),evText("中位数"),evText("P95")));
    for (const [mode,name] of modes) {
      const {p50,p95} = timing[mode][metric];
      const meter = evNode("meter","");
      meter.max = peak;
      meter.value = p50;
      meter.setAttribute("aria-hidden","true");
      display.append(evBox("ev-time-row",
        evText(name),evStrong(evDuration(p50)),evText(evDuration(p95)),meter));
    }
    display.append(
      evText((submitted ? "仅比较形成提案的同一组题。" : failed+" 未形成提案，仍计入停止前的耗时。")+
        (estimate ? "逐题加上历史模型用时后重新计算分位数。" : "重跑检索与工具，复用生成回复，不计模型推理。"),"ev-caption"),
      evText("不含人工审批与独立验收。每种状态每题一条完整记录，P95 为该组最大值。","ev-caption"));
  }

  chart.append(evBox("ev-time-choices",both,ready),evBox("ev-time-choices",observed,combined),display);
  draw();
  return evDisclosure("冷暖启动与提案耗时",chart);
}

function evControlled(root, data, blind, timing) {
  const total = data.rows.length;
  const hero = evHero(blind ? "02   /   HOLDOUT" : "04   /   DEVELOPMENT",
    blind ? "在新缺陷上检验修复策略" : "追踪开发集上的纠错过程",
    blind ? "模型侧盲测覆盖六仓，候选封存后统一判定。C 组未达到 12 题目标，模型没有带来净增。样本偏向小型 Python 函数。" :
    "已公开并用于调优的开发题。此处只展示三组共同策略，成绩不计入盲测。");
  const numbers = evStats([["C 组独立通过",data.wins[2]+" / "+total],
    ["相对 B 组净增",evSigned(data.net)+" 题"],["模型纠错挽回",data.recovered+" 题"],
    ["模型请求",evNum(data.requests)+" 次"]],blind && (data.wins[2]<12 || data.net<=0));
  const diagram = evBox("ev-chart");
  ["A　词法与规则","B　混合检索与规则","C　混合检索与 Agent"].forEach((label,i)=>{
    const segments = evBox("ev-segments");
    segments.setAttribute("aria-hidden","true");
    data.rows.forEach(row => segments.append(evNode("i",row.wins[i] ? "hit" : "")));
    diagram.append(evBox("ev-bar",evStrong(label),segments,evStrong(data.wins[i]+" / "+total)));
  });
  const stats = evDisclosure("配对结果、成功来源与用量",
    evText("C 与 B 同时通过 "+data.pairs[0]+" 题，仅 C 通过 "+data.pairs[1]+" 题，仅 B 通过 "+
      data.pairs[2]+" 题，两组均失败 "+data.pairs[3]+" 题。"),
    evText("C 组通过题中，表达式编辑 "+data.free+" 题，受限编辑 "+data.constrained+" 题，规则回退 "+
      data.rules+" 题。模型来源独胜 "+data.only_model+" 题。"),
    evText("正确定位 "+data.located+" 题，公开通过 "+data.public+" 题，模型编辑实际执行 "+
      data.executions+" / "+data.edits+" 次。模型累计 "+evNum(data.tokens)+" token，用时 "+evDuration(data.ms)+"。"),
    evText("独立通过率的 Wilson 95% 描述区间为 "+data.wilson.map(evPct).join(" – ")+
      "。同仓任务可能相关，不能直接外推到任意仓库。"),
    evNode("code","",data.seal));
  const left=evBox("ev-pane",evH("三组逐题对照"),diagram,evText("每列对应一道题，深色表示独立通过，边框标出当前题。","ev-caption"),stats);
  if (timing) left.append(evTiming(timing,data.rows));
  const detail=evBox("ev-pane ev-detail");
  detail.setAttribute("aria-live","polite");
  const tickets=evBox("ev-tickets");
  const filters=evBox("ev-filter");
  const repos=evNode("select","");
  repos.setAttribute("aria-label","按仓库筛选");
  repos.add(new Option("全部仓库",""));
  [...new Set(data.rows.map(t=>t.repo))].sort().forEach(r=>repos.add(new Option(r,r)));
  const focus=evNode("select","ev-focus");
  const tests={
    missed:r=>!r.located, executed:r=>evExecuted(r)>0, regression:r=>r.submitted&&!r.wins[2],
    outside_search:r=>r.reference.result==="outside_search",
    validator_refused:r=>r.reference.result==="validator_refused",
    accepted:r=>r.reference.result==="accepted"
  };
  if (blind) {
    focus.setAttribute("aria-label","按复盘条件筛选");
    focus.add(new Option("全部复盘条件",""));
    for (const [key,title] of [
      ["missed","定位未命中"],["executed","模型编辑已执行"],["regression","公开通过，独立未过"],
      ["outside_search","参考修法超出范围"],["validator_refused","参考修法被拦截"],["accepted","参考修法可表达"]
    ]) {
      focus.add(new Option(title+" · "+data.rows.filter(tests[key]).length+" 题",key));
    }
    focus.addEventListener("change",list);
  }
  let failed=false;
  const flag=evButton("只看失败",()=>{failed=!failed; list();});
  const caption=evText("","ev-caption");
  function choose(row,button) {
    for (const b of tickets.children) evSelected(b, b===button);
    for (const strip of diagram.querySelectorAll(".ev-segments")) {
      Array.from(strip.children).forEach((bar, i) => bar.classList.toggle("current", data.rows[i] === row));
    }
    evDetail(detail,row);
  }
  function list() {
    const shown=data.rows.filter(r=>(!failed || !r.wins[2]) && (!repos.value || r.repo===repos.value) &&
      (!focus.value || tests[focus.value](r)));
    tickets.replaceChildren();
    evSelected(flag,failed);
    caption.textContent="当前 "+shown.length+" / "+total+" 题 · 筛选不改变总成绩";
    for (const row of shown) {
      const b=evButton(row.id,()=>choose(row,b),row.wins[2]?"ev-yes":"ev-no");
      b.title=row.repo+" · "+(row.wins[2]?"通过":evReason(row.reason));
      tickets.append(b);
    }
    if (!shown.length) {
      diagram.querySelectorAll(".current").forEach(bar=>bar.classList.remove("current"));
      detail.replaceChildren(evText("当前筛选下没有任务。"));
    } else {
      const index=Math.max(0,shown.findIndex(r=>r.recovered));
      choose(shown[index],tickets.children[index]);
    }
  }
  repos.addEventListener("change",list);
  filters.append(repos,flag);
  left.append(filters);
  if (blind) left.append(focus,evText("复盘条件可重叠，选项题数按全体 24 题计算。","ev-focus-note"));
  left.append(tickets,caption);
  root.append(hero,numbers,evBox("ev-split ev-research",left,detail));
  list();
}

function evStages(timeline) {
  const verbs={deliver:"首次生成",test:"公开测试",revise:"根据失败纠错"};
  const labels={queue:"排队",index:"检索",read:"读代码",diagnose:"诊断",edit:"编辑",
    review:"校验",correct:"纠错",container:"容器"};
  const precise=ms=>(ms/1000).toFixed(3)+" 秒";
  const steps=evBox("ev-runtime");
  for (const event of timeline) {
    const row=evBox("ev-phase",evStrong(verbs[event.action]+" · "+precise(event.elapsed_ms)));
    const pieces=event.stages.map(s=>(labels[s.name]||s.name)+" "+precise(s.elapsed_ms));
    if (event.waiting_ms) pieces.unshift("操作前间隔 "+precise(event.waiting_ms));
    row.append(evText(pieces.join("　/　"),"ev-caption"));
    steps.append(row);
  }
  steps.append(evText("各阶段用时计入服务端操作。操作前间隔含脚本等待，不是用户思考时间。","ev-caption"));
  return steps;
}

function evNative(root,data) {
  const m=data.metrics;
  const names=["复现","提案","测试","公开通过","独立通过","下载","复验"];
  root.append(evHero("03   /   WORKBENCH","从问题描述到新副本复验",
    "另选三仓六项任务，从浏览器提交问题，使用仓库自带测试。审批由脚本模拟，未进入的步骤保留为空。"),
    evStats([["全链完成",m.rehearsed+" / "+m.tasks],["交付覆盖",m.delivery_repos+" 仓"],
      ["生成提案",m.proposed+" 题"],["发起纠错",m.revised+" 题"]], !m.goal_met));
  const list=evBox("ev-pane ev-native");
  for (const row of data.rows) {
    const stages=evBox("ev-steps");
    names.forEach((s,i)=>stages.append(evNode("span",row.stages[i]?"hit":"", (row.stages[i]?"✓ ":"– ")+s)));
    const title=evBox("ev-line",evStrong(row.id+"　"+row.repo),evText(row.symbol,"ev-code"));
    const meta=evText("公开 "+row.public+" 项，独立 "+row.independent+" 项，其中父版失败 "+
      row.independent_failures+" 项。合计 "+evNum(row.tokens)+" token，模型用时 "+evDuration(row.ms)+"。");
    const more=evDisclosure(row.digest?"查看交付摘要":"查看停止原因",evText(row.issue,"ev-issue"),meta,
      evText(row.requests+" 次请求，浏览器操作累计 "+row.seconds+" 秒。"+(row.revised?"首次公开测试失败，获准纠错，编译未通过，未形成新提案。":"")),
      row.digest ? evNode("code","",row.digest) : evText("停止原因　"+evReason(row.reason)));
    if (row.timeline) more.append(evStages(row.timeline));
    if (row.digest && !row.stages[6]) more.append(evText("已下载，尚未核对新副本。"));
    list.append(evBox("ev-case",title,stages,more));
  }
  root.append(list, evText("只有 N01 的保留测试另有一项可复现原缺陷，其余五项的保留测试用于检测回归。","ev-caption"));
}

function evPractice(root, cards) {
  const selection=evBox("ev-line");
  const task=evBox("ev-pane ev-practice");
  const answer=evBox("ev-pane ev-detail");
  const limit=90;
  let current=0, timer;
  const stop=()=>clearInterval(timer);
  function load(index) {
    stop();
    current=index;
    const card=cards[index];
    Array.from(selection.children).forEach((b,i)=>evSelected(b, i===index));
    const clock=evNode("output","ev-clock","01:30");
    clock.setAttribute("role","timer");
    const bar=evNode("progress","ev-progress");
    bar.max=limit;
    bar.value=limit;
    bar.setAttribute("aria-label","剩余时间");
    const controls=evBox("ev-actions");
    const heading=card.key.startsWith("A")?"AI 应用开发":"Agent 开发";
    const titles=["补丁验收","交付边界","模型归因","盲测增益"];
    const note=evText("本机倒计时，不录音、不保存回答。","ev-caption");
    task.replaceChildren(evTag(heading+"   /   "+card.key),evH(titles[index]),evText(card.question),
      clock,bar,controls,note);
    answer.replaceChildren(evTag("答题提示"),evH("先给结论，再指出依据"),
      evText("用一条测试或一次具体操作支持结论。涉及成功率时，说明分母、失败原因和未测项目。"),
      evText("点击「答完并核对」查看参考证据和模拟答复的遗漏。","ev-caption"));
    function reveal(elapsed) {
      stop();
      note.textContent=elapsed===null?"未计时，直接查看要点。":elapsed>=limit?
        "计时结束。请核对回答中缺少的证据。":"本次用时 "+elapsed.toFixed(1)+" 秒。";
      controls.replaceChildren(evButton("再练一次",()=>load(current)),
        evButton("下一题",()=>load((current+1)%cards.length),"ev-primary"));
      answer.replaceChildren(evTag("答案核对"),evH("可核实的事实"),evText(card.answer),
        evStage("模拟答复的遗漏",card.lesson,false),
        evText("本地 Qwen3 8B 模拟候选人 · 两轮用时 "+evDuration(card.elapsed_ms)+
          " · "+card.tokens+" token。此处只用来练习追问。","ev-caption"));
    }
    function start() {
      const begin=performance.now();
      const elapsed=()=>(performance.now()-begin)/1000;
      const done=evButton("答完并核对",()=>{if (update()) reveal(elapsed());},"ev-primary");
      controls.replaceChildren(done);
      done.focus();
      function update() {
        if (!clock.isConnected) return stop();
        const left=Math.max(0,limit-elapsed());
        const whole=Math.ceil(left);
        const display="0"+Math.floor(whole/60)+":"+String(whole%60).padStart(2,"0");
        if (clock.value!==display) clock.value=display;
        bar.value=left;
        if (!whole) reveal(limit);
        return whole;
      }
      timer=setInterval(update,200);
    }
    controls.append(evButton("开始计时",start,"ev-primary"),evButton("查看要点",()=>reveal(null)));
  }
  cards.forEach((card,i)=>selection.append(evButton(card.key,()=>load(i))));
  root.append(evHero("05   /   PRACTICE","90 秒讲清一项证据",
    "A1 与 A2 练习应用交付，B1 与 B2 练习 Agent 评测。每题独立计时，换题会重置进度。"),
    selection,evBox("ev-split ev-drill",task,answer));
  load(0);
  return stop;
}

// The caller chooses the initial view. The same component works without a running server.
export function mountEvidence(target, data, initial = "challenge") {
  const tabs = evBox("ev-tabs");
  const content = evBox("ev-content");
  const root = evBox("ae-evidence", tabs, content);
  const entries = [
    ["challenge","审批演练",() => evReview(content,data.challenge)],
    ["blind","独立盲测",() => evControlled(content,data.blind,true)],
    ["native","原生交付",() => evNative(content,data.native)],
    ["development","开发集",() => evControlled(content,data.development,false,data.timing)],
    ["practice","面试自练",() => evPractice(content,data.practice)]
  ].filter(([key])=>data[key]);
  let cleanup;
  function show(i) {
    if (cleanup) cleanup();
    Array.from(tabs.children).forEach((el,n)=>evSelected(el,n===i));
    content.replaceChildren();
    cleanup=entries[i][2]();
  }
  entries.forEach((entry,i)=>tabs.append(evButton(entry[1],()=>show(i))));
  if (data.trial) {
    const t=data.trial;
    root.append(evBox("ev-foot",evText("真人试用　审批 "+t.review.participants+" / 3　·　工作台 "+
      t.workbench.participants+" / 5"+(t.status==="pending"?"　·　未测":"")),
      evText("生成模型　Qwen3 8B　·　Coder 未测")));
  }
  target.replaceChildren(root);
  show(Math.max(0,entries.findIndex(([key])=>key===initial)));
}
