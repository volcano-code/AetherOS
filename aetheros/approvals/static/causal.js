// This component is shared with the standalone report. It never opens a connection.
export function mountCausal(root, data) {
  const node = (tag, cls="", text="") => {
    const item = document.createElement(tag);
    if (cls) item.className = cls;
    item.textContent = text;
    return item;
  };
  function field(label, choices) {
    const wrap = node("label", "cr-field", label);
    const control = node(choices ? "select" : "input");
    control.setAttribute("aria-label", label);
    if (choices) {
      for (const [value, title] of choices) control.add(new Option(title, value));
    } else {
      control.type = "search";
      control.placeholder = "编号、仓库或函数";
      control.autocomplete = "off";
    }
    wrap.append(control);
    return {wrap, control};
  }
  const fmt = value => value.toLocaleString("zh-CN");
  const rate = (a,b) => b ? (100*a/b).toFixed(1)+"%" : "—";
  const share = (a,b) => a+"/"+b+" · "+rate(a,b);
  const time = ms => (ms/1000).toFixed(1)+" 秒";
  const passed = arm => arm.status === "passed";
  const names = {causal:"根因诊断", direct:"直接编辑", reliable:"历史基线"};
  const stages = {diagnose:"首诊", reconsider:"复查", edit:"编辑", correct:"纠错"};
  const relation = {same:"同一位置",callee:"被调函数",caller:"调用方",definition:"定义处",
    consumer:"使用处",control:"控制条件",body:"控制范围内",elsewhere:"其他位置"};
  const flag = {both:"两者通过",causal_only:"仅诊断通过",comparison_only:"仅对照通过",neither:"均未通过"};
  const page = node("section","causal-report");
  const bar = node("div","cr-bar");
  const group = field("任务范围", [["all","两组合计"], ...Object.entries(data.scopes)]);
  const compare = field("对照策略", [["direct","本轮直接编辑"],["reliable","历史 R5-02.1"]]);
  const results = node("div","cr-results");
  results.setAttribute("aria-live","polite");
  bar.append(group.wrap, compare.wrap);
  const filters = node("div","cr-bar");
  const filter = field("筛选任务", [["all","全部结果"],...Object.entries(flag),["miss","诊断组未定位"],
    ["held","诊断组仅公开通过"],["retry","执行失败后继续编辑"],["recovered","纠错后保留通过"],
    ["fallback","诊断回退"],["stuck","有编辑但未执行"],["upstream","上游测试通过"]]);
  const query = field("搜索任务");
  const count = node("p","cr-count");
  count.setAttribute("role","status");
  filters.append(filter.wrap,query.wrap);
  const table = node("div","cr-cases");
  const header = node("div","cr-header");
  header.append(node("small","","AetherOS   /   R5-03.1   /   Qwen3 8B"),node("h2","","根因诊断与修复表现"),
    node("p","","同一批已公开的历史缺陷，固定原定位。每种方法最多编辑 3 次，诊断组另有最多 2 次诊断请求。结果用于回归分析，不能代表新题盲测。"));
  page.append(header,bar,results,node("h3","","逐题复核"),filters,count,table,
    node("p","cr-quiet","保留样例在两组候选封存后统一判定。上游检查仅覆盖随修复变更的测试方法。任务筛选不会改变上方统计。"));
  root.replaceChildren(page);

  function card(stats,name) {
    const item = node("section","cr-card cr-"+name);
    item.append(node("h3","",names[name]),node("strong","cr-big",share(stats.passed,stats.tasks)),
      node("p","cr-quiet","公开和保留样例全部通过"));
    const dl = node("dl");
    const metric = (key,value) => dl.append(node("dt","",key),node("dd","",value));
    metric("公开通过", stats.public+"/"+stats.tasks);
    metric("至少执行一次", stats.coverage+"/"+stats.tasks);
    metric("编辑执行率", share(stats.executions, stats.edits));
    metric("保留与上游均通过", stats.both_checks+"/"+stats.tasks);
    metric("模型请求", stats.requests+" 次");
    metric("总 token", fmt(stats.tokens));
    metric("请求耗时合计", time(stats.model_ms));
    item.append(dl);
    return item;
  }

  function trace(arm,name) {
    const block = node("section","cr-trace");
    block.append(node("h4","",names[name]+" · "+data.labels[arm.status]),
      node("p","cr-quiet","上游测试"+(data.native[arm.upstream]||arm.upstream)+" · "+
        arm.executions+"/"+arm.edits+" 次编辑执行 · "+fmt(arm.tokens)+" token · "+time(arm.model_ms)));
    const list = node("ol");
    for (const e of arm.events) {
      const error = data.reasons[e.error] || e.error;
      let desc;
      if (e.tool) {
        desc = e.at+" · "+data.faults[e.fault]+" · "+data.tools[e.tool];
        if (error) desc += "（"+error+"）";
      } else if (e.remaining !== undefined) {
        desc = (e.at?e.at+" · ":"")+(e.relation?(relation[e.relation]||e.relation)+" · ":"")+(error||"公开通过")+
          "，修复 "+e.fixed+"，新增失败 "+e.broken+"，剩余失败 "+e.remaining;
      } else {
        desc = (e.status==="inconclusive"?"未确认":"拒绝")+" · "+error;
      }
      list.append(node("li","",stages[e.stage]+" · "+desc));
    }
    if (list.children.length) block.append(list);
    block.append(node("p","",arm.note));
    return block;
  }

  let rows = [];
  function display() {
    const ref = compare.control.value;
    const key = filter.control.value;
    const term = query.control.value.trim().toLowerCase();
    table.replaceChildren();
    for (const button of results.querySelectorAll(".cr-paired button")) {
      button.setAttribute("aria-pressed",String(button.dataset.filter===key));
    }
    for (const row of rows) {
      const a = row.arms.causal, b = row.arms[ref];
      const match = row.pair===key || key==="all" ||
        (key==="miss" && ["no_location","wrong_location"].includes(a.status)) ||
        (key==="held" && a.status==="hidden_failed") ||
        (key==="retry" && a.retry) || (key==="recovered" && a.retry && passed(a)) ||
        (key==="fallback" && a.events.some(e=>e.status==="fallback")) ||
        (key==="stuck" && a.edits>0 && !a.executions) ||
        (key==="upstream" && a.upstream==="passed");
      const title = [data.scopes[row.scope],row.id,row.repo,row.target];
      if (!match || !title.join(" ").toLowerCase().includes(term)) continue;
      const record = node("details","cr-row");
      const top = node("summary");
      top.append(node("span","cr-id",title.slice(0,2).join(" ")),node("span","cr-name",row.repo+" / "+row.target),
        node("span","cr-badge cr-"+row.pair,flag[row.pair]));
      const body = node("div","cr-grid");
      body.append(trace(a,"causal"),trace(b,ref));
      const reason={no_location:"原定位缺失",unpaired:"无法对齐",unchanged:"范围内无可比变化",inserted:"仅新增语句"};
      const positions=row.positions;
      const matchInfo=positions.changed.length?"上游改动原位置 "+positions.changed.join("、"):reason[positions.kind];
      const options=positions.choices.length?" · 首诊可选位置 "+positions.choices.join("、"):"";
      record.append(top,node("p","cr-quiet cr-overlap",matchInfo+options),body);
      table.append(record);
    }
    count.textContent="显示 "+table.children.length+"/"+rows.length+" 题 · 展开查看诊断、编辑和执行结果";
    if (!table.children.length) table.append(node("p","cr-quiet","未找到匹配项，请调整筛选条件。"));
  }

  function evaluate() {
    const ref = compare.control.value;
    const selection = Object.entries(data.groups).filter(([k])=>group.control.value==="all"||group.control.value===k);
    const sum = name => {
      const total = {};
      for (const [,report] of selection) {
        for (const [k,v] of Object.entries(report.summary[name])) total[k]=(total[k]||0)+v;
      }
      return total;
    };
    const a = sum("causal"), b = sum(ref);
    rows = [];
    const amounts = {both:0,causal_only:0,comparison_only:0,neither:0};
    const splits = [];
    for (const [scope,report] of selection) {
      const s=report.summary;
      splits.push(data.scopes[scope]+" "+s.causal.passed+"/"+s.causal.tasks+" 对 "+s[ref].passed+"/"+s[ref].tasks);
      for (const row of report.rows) {
        const pair = Object.keys(flag).find(key=>report.paired[ref][key].includes(row.id));
        amounts[pair]++;
        rows.push({...row, scope, pair});
      }
    }
    const delta = a.passed-b.passed;
    const diff = (delta>0?"+":"")+delta;
    const grid = node("div","cr-grid");
    grid.append(card(a,"causal"),card(b,ref));
    const paired = node("div","cr-paired");
    for (const [key,title] of Object.entries(flag)) {
      const box = node("button","cr-"+key);
      box.type="button";
      box.setAttribute("aria-label","查看"+title+"的任务");
      box.dataset.filter=key;
      box.onclick=()=>{
        filter.control.value=filter.control.value===key?"all":key;
        query.control.value="";
        display();
        filters.scrollIntoView({block:"start"});
        filter.control.focus({preventScroll:true});
      };
      box.append(node("b","",amounts[key]),node("span","",title));
      paired.append(box);
    }
    results.replaceChildren(node("h3","cr-delta","相对"+names[ref]+"，保留通过数净变化 "+diff+" 题"),
      node("p","cr-quiet",splits.join("　·　")),paired,grid,
      node("p","cr-quiet","每组以所有题目为分母，包含未定位任务。编辑执行率按获得完整轨迹的编辑请求计算。时间仅累计模型请求。"+
        (ref==="reliable"?"历史版本与当前编辑器也有差异。":"直接编辑组同样使用执行图与编辑约束。")),
      node("h3","","诊断和纠错"),
      node("p","","在上游改动可对齐的 "+a.comparable+" 题中，首诊位置重合 "+a.first_match+
        " 题，系统排序第一的位置重合 "+a.rank_match+" 题。有多个位置可选时，模型首诊重合 "+
        a.multi_match+"/"+a.multi+" 题。位置重合只能作为参考，不能证明根因正确。"),
      node("p","","共 "+a.diagnostic_calls+" 次诊断，含 "+a.reconsidered+" 次失败复查。"+
        a.moved+" 次复查换了位置。诊断回退 "+a.fallbacks+" 次，其中 "+a.contradictions+" 次与目标类型矛盾。"+
        "诊断合计 "+fmt(a.diagnostic_tokens)+" token，耗时 "+time(a.diagnostic_ms)+"。"),
      node("p","","执行失败后继续编辑 "+a.retries+" 题，其中 "+a.corrected_public+" 题随后公开通过，"+
        a.corrected_hidden+" 题通过保留样例。仅校验拒绝后再试的任务不计入这里。"));
    display();
  }
  group.control.onchange=compare.control.onchange=evaluate;
  filter.control.onchange=query.control.oninput=display;
  evaluate();
}
