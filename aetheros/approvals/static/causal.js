// This component is shared with the standalone report. It never opens a connection.
export function mountCausal(root, data, view=data.transfer?"transfer":data.search?"search":data.holdout?"holdout":data.retry?"retry":"diagnosis", scope="all") {
  const extended=view==="transfer";
  const expression=extended || view==="search";
  const fresh=expression || view==="holdout";
  const retry=view!=="diagnosis";
  const primary=extended?"adaptive_plus":expression?"adaptive":retry?"guided":"causal";
  const groups=fresh?{[view]:data[view]}:retry?data.retry:data.groups;
  const scopes=extended?{transfer:"独立组 C"}:expression?{search:"独立组 B"}:fresh?{holdout:"独立组"}:data.scopes;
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
  if (data.local) {
    const info=data.local;
    const page=node("section","causal-report");
    const header=node("div","cr-header");
    header.append(node("small","","AetherOS   /   R5-03   /   本地回放"),
      node("h2","","从公开样例回看修复过程"),
      node("p","","此页包含源码和公开样例，请仅在本机查看。没有独立验收结果。"),
      node("p","cr-quiet",(info.executed?"已重新执行并核对。":"已用原始执行记录复核，未重新执行。")+" 记录摘要 "+info.receipt));
    page.append(header);
    if (info.examples.length) page.append(realPaths(info.examples,node,field,true));
    const list=node("ol","cr-notes");
    for (const s of info.notes) list.append(node("li","",s));
    page.append(node("h3","","本次决策"),list);
    root.replaceChildren(page);
    return;
  }
  const fmt = value => value.toLocaleString("zh-CN");
  const rate = (a,b) => b ? (100*a/b).toFixed(1)+"%" : "—";
  const share = (a,b) => a+"/"+b+" · "+rate(a,b);
  const time = ms => (ms/1000).toFixed(1)+" 秒";
  const passed = arm => arm.status === "passed";
  const names = {adaptive_plus:"模型与追加诊断",rules_plus:"纯规则与追加诊断",adaptive:extended?"模型原三轮":"表达式编辑与纠错",guided:"模型选取或重写",ordered:"初稿后按序尝试",rules:extended?"纯规则原三轮":"纯规则",causal:"根因诊断", direct:"直接编辑", reliable:"历史基线"};
  const stages = {diagnose:"首诊", reconsider:"复查", edit:"编辑", correct:"纠错", recover:"追加编辑"};
  const relation = {same:"同一位置",callee:"被调函数",caller:"调用方",definition:"定义处",
    consumer:"使用处",control:"控制条件",body:"控制范围内",elsewhere:"其他位置"};
  const flag = expression ?
    {both:"两者通过",[primary+"_only"]:"仅新版通过",other_only:"仅对照通过",neither:"均未通过"} : retry ?
    {both:"两者通过",guided_only:"仅模型选择组通过",other_only:"仅对照通过",neither:"均未通过"} :
    {both:"两者通过",causal_only:"仅诊断通过",comparison_only:"仅对照通过",neither:"均未通过"};
  const page = node("section","causal-report");
  const bar = node("div","cr-bar");
  const group = field("任务范围", fresh?Object.entries(scopes):[["all","两组合计"], ...Object.entries(scopes)]);
  group.control.value=fresh?view:Object.hasOwn(scopes,scope)?scope:"all";
  group.control.disabled=fresh;
  const compare = field("对照策略", extended?["adaptive","rules_plus","rules","guided"].map(n=>[n,names[n]]):expression?[["guided","上一版模型选取或重写"],["rules","纯规则"]]:retry?[["ordered","初稿后按序尝试"],["rules","纯规则"]]:[["direct","本轮直接编辑"],["reliable","历史 R5-02.1"]]);
  const results = node("div","cr-results");
  results.setAttribute("aria-live","polite");
  if (data.retry) {
    const version=field("评测轮次", [
      ...(data.transfer?[["transfer","R5-03.5.2 · 独立组 C 追加诊断"]]:[]),
      ...(data.search?[["search","R5-03.4 · 独立组 B 表达式纠错"]]:[]),
      ...(data.holdout?[["holdout","R5-03.2 · 独立组 A 全流程"]]:[]),
      ["retry","R5-03.2 · 已知题反例纠错"],["diagnosis","R5-03.1 · 已知题先诊断再编辑"]]);
    version.control.value=view;
    version.control.onchange=()=>{
      mountCausal(root,data,version.control.value,fresh?scope:group.control.value);
      root.querySelector('[aria-label="评测轮次"]').focus({preventScroll:true});
    };
    bar.classList.add("cr-experiment");
    bar.append(version.wrap);
  }
  bar.append(group.wrap, compare.wrap);
  const filters = node("div","cr-bar");
  const filter = field("筛选任务", [["all","全部结果"],...Object.entries(flag),["miss",fresh?"未命中目标":retry?"原定位缺失或错误":"诊断组未定位"],
    ...(extended?[["probed","执行过临时分支探测"],["added","尝试过追加编辑"],["new_pass","靠追加编辑通过保留"]]:[]),
    ...(fresh?[["no_anchor","无可编辑语句"]]:[]),
    ["held",expression?"新版仅公开通过":retry?"模型选择组仅公开通过":"诊断组仅公开通过"],["retry","执行失败后继续编辑"],["recovered","纠错后保留通过"],
    ...(expression?[["rule","规则贡献的保留通过"],["authored","模型编写后保留通过"],["movement","异常位置推移"],
      ["reached_edit","定位正确且执行过修改"],["reached_public","定位正确且公开通过"],["reached_held","定位正确且保留通过"],["located","正确定位"]]:retry?[["chosen","模型选取后保留通过"],["authored","模型编写后保留通过"],["mispredicted","预测未命中"]]:
      [["fallback","诊断回退"]]),["broken","曾破坏正常样例"],["stuck","有编辑但未执行"],["upstream","上游测试通过"],
    ...(retry?Object.entries(data.stops).filter(([k])=>["blocked","partial","none","first","after_static","inconclusive"].includes(k))
      .map(([k,label])=>["stop_"+k,label]):[])]);
  const query = field("搜索任务");
  const count = node("p","cr-count");
  count.setAttribute("role","status");
  filters.append(filter.wrap,query.wrap);
  const table = node("div","cr-cases");
  const header = node("div","cr-header");
  if (extended) {
    header.append(node("small","","AetherOS   /   R5-03.5.2   /   BGE-M3 + Qwen3 8B"),node("h2","","追加一次诊断，能多修好几道题"),
      node("p","","独立组 C 使用十道新题。先检索并完成至多三轮编辑。对仍未公开通过的任务，最多临时改变两次分支方向，再尝试一次修改。首次公开通过后立即停止。"));
  } else if (expression) {
    header.append(node("small","","AetherOS   /   R5-03.4   /   BGE-M3 + Qwen3 8B"),node("h2","","从定位到修复，哪些步骤最容易失败"),
      node("p","","从问题和公开样例出发，三组共享检索位置，分别尝试最多 3 次编辑。新版让模型给出表达式，根据反例纠错，必要时也尝试规则。独立组 B 使用另一批新题，单独计分。"));
  } else if (fresh) {
    header.append(node("small","","AetherOS   /   R5-03.2   /   BGE-M3 + Qwen3 8B"),node("h2","","独立任务的自主修复表现"),
      node("p","","从问题描述和公开样例开始检索。三组共享定位，各有 3 次编辑机会。两种模型策略共用初稿，失败后分别由模型选择或按顺序尝试。独立题单独计分，样本较少。"));
  } else if (retry) {
    header.append(node("small","","AetherOS   /   R5-03.2   /   Qwen3 8B"),node("h2","","反例纠错与修复表现"),
      node("p","","同一批已公开缺陷，固定原定位，各有 3 次编辑机会。两种模型策略共享初稿。失败后，模型可以根据反例挑选候选或重写。纯规则组不用模型。这是已知题回归，不能代表新题盲测。"));
  } else header.append(node("small","","AetherOS   /   R5-03.1   /   Qwen3 8B"),node("h2","","根因诊断与修复表现"),
    node("p","","同一批已公开的历史缺陷，固定原定位。每种方法最多编辑 3 次，诊断组另有最多 2 次诊断请求。结果用于回归分析，不能代表新题盲测。"));
  page.append(header,bar,results,node("h3","","逐题复核"),filters,count,table,
    node("p","cr-quiet","保留样例在全部候选封存后统一判定。上游检查仅覆盖随修复变更的测试方法。任务筛选不会改变上方统计。"));
  if (data.examples?.length) header.after(walkthrough(data.examples,node,field));
  if (data.real?.length) header.after(realPaths(data.real,node,field));
  root.replaceChildren(page);

  function card(stats,name) {
    const item = node("section","cr-card cr-"+name+(primary===name?" cr-primary":""));
    item.append(node("h3","",names[name]),node("strong","cr-big",share(stats.passed,stats.tasks)),
      node("p","cr-quiet","公开和保留样例全部通过"));
    const dl = node("dl");
    const metric = (key,value) => dl.append(node("dt","",key),node("dd","",value));
    metric("公开通过", stats.public+"/"+stats.tasks);
    metric("至少执行一次", stats.coverage+"/"+stats.tasks);
    metric("编辑执行率", share(stats.executions, stats.edits));
    metric("保留与上游均通过", stats.both_checks+"/"+stats.tasks);
    if (retry) {
      metric("执行失败后保留通过", stats.corrected_hidden+" 题");
      metric("模型编写通过",stats.written_passes+" 题");
      if (!expression || name==="guided") metric("模型选取通过",stats.selected_passes+" 题");
      metric("规则选取通过",stats.rule_passes+" 题");
      metric("自由编写执行率",stats.written?share(stats.written_runs,stats.written):"—");
    }
    if (extended && name.endsWith("_plus")) {
      metric("临时分支探测",stats.branch_probes+" 次");
      metric("追加执行 / 编辑",stats.extra_executed+"/"+stats.extra_edits);
      metric("追加后新增保留通过",stats.extra_passed+" 题");
    }
    metric(retry&&(!expression||extended)?"模型逻辑请求":"模型请求", stats.requests+" 次");
    metric("总 token", fmt(stats.tokens));
    metric("请求耗时合计", time(stats.model_ms));
    item.append(dl);
    return item;
  }

  function outcomes(values) {
    const labels={fixed:"已修好",broken:"新增失败",still:"仍失败",stable:"保持通过"};
    const strip=node("div","cr-witnesses");
    values.forEach((v,i)=>strip.append(node("span","cr-"+v,(i+1)+" "+labels[v])));
    return strip;
  }

  function experiments(arm,block) {
    if (!arm.interventions?.length) return;
    const item=node("div","cr-measures");
    item.append(node("strong","","临时分支探测 · 不计作编辑"));
    for (const probe of arm.interventions) {
      const effect=probe.enter===null?"临时反转条件":probe.enter?"临时进入分支":"临时跳过分支";
      item.append(node("div","",probe.at+" · "+effect+(probe.error_at?" · 异常转到 "+probe.error_at:"")));
      item.append(probe.witnesses?outcomes(probe.witnesses):node("p","cr-quiet","未取得完整的执行记录"));
    }
    block.append(item);
  }

  function trace(arm,name) {
    const block = node("section","cr-trace");
    block.append(node("h4","",names[name]+" · "+data.labels[arm.status]),
      node("p","cr-quiet","上游测试"+(data.native[arm.upstream]||arm.upstream)+" · "+
        arm.executions+"/"+arm.edits+" 次编辑执行 · "+fmt(arm.tokens)+" token · "+time(arm.model_ms)));
    let list = node("ol");
    for (const e of arm.events) {
      if (e.stage==="recover" && arm.interventions?.length) {
        if (list.children.length) block.append(list);
        experiments(arm,block);
        list=node("ol");
        list.start=arm.events.length;
      }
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
      if (retry) {
        const labels={written:"模型编写",selected:"模型选取",rule:"规则选取"};
        const effects={all:"全部通过",partial:"部分改善",none:"未改善",regression:"新增失败"};
        const facts=[labels[e.origin]];
        if (e.pick) {
          facts.push(e.offered+" 项候选",e.pick==="write"?(e.invalid?"选择无效，改为重写":"放弃候选"):"选择 "+e.pick);
          if (e.prediction) facts.push("预判"+effects[e.prediction]);
          if (e.outcome) facts.push("实测"+effects[e.outcome]);
        }
        if (e.action) facts.push(data.actions[e.action]);
        if (e.moved_to) facts.push("异常转到 "+e.moved_to);
        if (e.continued) facts.push("保留上一处修改");
        desc=facts.join(" · ")+" · "+desc;
      }
      const event=node("li","",stages[e.stage]+" · "+desc);
      if (e.witnesses) event.append(outcomes(e.witnesses));
      list.append(event);
    }
    if (list.children.length) block.append(list);
    if (arm.added===false) {
      experiments(arm,block);
      block.append(node("p","cr-quiet",arm.public?"原有提交通过公开检查，沿用该提交。":"未追加编辑。"));
    }
    if (retry) block.append(node("strong","cr-decision",data.stops[arm.stop]));
    block.append(node("p","",arm.note));
    return block;
  }

  let rows = [];
  function display() {
    const ref = compare.control.value;
    const key = filter.control.value;
    const term = query.control.value.trim().toLowerCase();
    table.replaceChildren();
    for (const button of results.querySelectorAll("button[data-filter]")) {
      button.setAttribute("aria-pressed",String(button.dataset.filter===key));
    }
    for (const row of rows) {
      const a = row.arms[primary], b = row.arms[ref];
      const match = row.pair===key || key==="all" || (retry && key==="stop_"+a.stop) ||
        (key==="miss" && (fresh?!row.locator.located:["no_location","wrong_location"].includes(a.status))) ||
        (key==="no_anchor" && a.status==="no_anchor") ||
        (key==="probed" && a.interventions?.length) ||
        (key==="added" && a.added) || (key==="new_pass" && a.added && passed(a)) ||
        (key==="held" && a.status==="hidden_failed") ||
        (key==="retry" && a.retry) || (key==="recovered" && a.retry && passed(a)) ||
        (key==="located" && row.locator.located) ||
        (key==="reached_edit" && row.locator.located && a.executions>0) ||
        (key==="reached_public" && row.locator.located && a.public) ||
        (key==="reached_held" && row.locator.located && passed(a)) ||
        (key==="movement" && a.events.some(e=>e.moved_to)) ||
        (key==="rule" && passed(a) && a.origin==="rule") ||
        (key==="chosen" && passed(a) && a.origin==="selected") ||
        (key==="authored" && passed(a) && a.origin==="written") ||
        (key==="mispredicted" && a.events.some(e=>e.prediction && e.outcome && e.prediction!==e.outcome)) ||
        (key==="fallback" && a.events.some(e=>e.status==="fallback")) ||
        (key==="broken" && a.events.some(e=>e.broken>0)) ||
        (key==="stuck" && a.edits>0 && !a.executions) ||
        (key==="upstream" && a.upstream==="passed");
      const title = [scopes[row.scope],row.id,row.repo,row.target];
      if (!match || !title.join(" ").toLowerCase().includes(term)) continue;
      const record = node("details","cr-row");
      const top = node("summary");
      top.append(node("span","cr-id",title.slice(0,2).join(" ")),node("span","cr-name",row.repo+" / "+row.target),
        node("span","cr-badge cr-"+row.pair,flag[row.pair]));
      const body = node("div","cr-grid");
      body.append(trace(a,primary),trace(b,ref));
      let info;
      if (fresh) {
        const loc=row.locator;
        info=["探测 "+loc.probes+" 次",loc.ambiguous?"已复现，位置不唯一，另有 "+loc.unseen_peers+" 个同名位置未探测":loc.reproduced?"已复现":"未复现",loc.located?"命中目标":"未命中目标",
          loc.editable?"可编辑":"无可编辑位置"].join(" · ");
      } else {
        const reason={no_location:"原定位缺失",unpaired:"无法对齐",unchanged:"范围内无可比变化",inserted:"仅新增语句"};
        const positions=row.positions;
        info=positions.changed.length?"上游改动原位置 "+positions.changed.join("、"):reason[positions.kind];
        if (positions.choices?.length) info+=" · 首诊可选位置 "+positions.choices.join("、");
      }
      if ([a,b].some(arm=>arm.events.some(e=>e.witnesses))) {
        info+=" · 编号对应公开样例的原始顺序，每次修改均与父版比较";
      }
      record.append(top,node("p","cr-quiet cr-overlap",info),body);
      table.append(record);
    }
    count.textContent="显示 "+table.children.length+"/"+rows.length+(expression?" 题 · 展开核对定位、修改来源和执行反馈":retry?" 题 · 展开核对候选来源、预测和实测":" 题 · 展开查看诊断、编辑和执行结果");
    if (!table.children.length) table.append(node("p","cr-quiet","未找到匹配项，请调整筛选条件。"));
  }

  function switchFilter(box,key) {
    box.type="button";
    box.dataset.filter=key;
    box.onclick=()=>{
      filter.control.value=filter.control.value===key?"all":key;
      query.control.value="";
      display();
      filters.scrollIntoView({block:"start"});
      filter.control.focus({preventScroll:true});
    };
  }

  function milestones() {
    const list=node("div","cr-ladder");
    list.setAttribute("role","group");
    list.setAttribute("aria-label","新版各阶段累计通过题数");
    const found=rows.filter(r=>r.locator.located);
    const tested=found.filter(r=>r.arms[primary].executions>0);
    const submitted=tested.filter(r=>r.arms[primary].public);
    const accepted=submitted.filter(r=>passed(r.arms[primary]));
    for (const [key,label,items] of [["located","命中目标",found],["reached_edit","执行修改",tested],
        ["reached_public","公开全过",submitted],["reached_held","保留全过",accepted]]) {
      const box=node("button");
      switchFilter(box,key);
      box.setAttribute("aria-label","查看新版"+label+"的 "+items.length+" 题");
      const cells=node("span","cr-units");
      cells.setAttribute("aria-hidden","true");
      for (const row of rows) cells.append(node("i",items.includes(row)?"cr-on":""));
      box.append(node("span","",label),node("b","",items.length+"/"+rows.length),cells);
      list.append(box);
    }
    return list;
  }

  function evaluate() {
    const ref = compare.control.value;
    const selection = Object.entries(groups).filter(([k])=>group.control.value==="all"||group.control.value===k);
    const sum = name => {
      const total = {};
      for (const [,report] of selection) {
        for (const [k,v] of Object.entries(report.summary[name])) total[k]=(total[k]||0)+v;
      }
      return total;
    };
    const a = sum(primary), b = sum(ref);
    rows = [];
    const amounts = Object.fromEntries(Object.keys(flag).map(k=>[k,0]));
    const splits = [];
    for (const [scope,report] of selection) {
      const s=report.summary;
      splits.push(scopes[scope]+" "+s[primary].passed+"/"+s[primary].tasks+" 对 "+s[ref].passed+"/"+s[ref].tasks);
      for (const row of report.rows) {
        const pair = Object.keys(flag).find(key=>report.paired[ref][key].includes(row.id));
        amounts[pair]++;
        rows.push({...row, scope, pair});
      }
    }
    const delta = a.passed-b.passed;
    const diff = (delta>0?"+":"")+delta;
    const grid = node("div","cr-grid");
    grid.append(card(a,primary),card(b,ref));
    const paired = node("div","cr-paired");
    for (const [key,title] of Object.entries(flag)) {
      const box = node("button","cr-"+key);
      switchFilter(box,key);
      box.setAttribute("aria-label","查看"+title+"的任务");
      box.append(node("b","",amounts[key]),node("span","",title));
      paired.append(box);
    }
    results.replaceChildren(node("h3","cr-delta","相对"+names[ref]+"，保留通过数净变化 "+diff+" 题"),
      node("p","cr-quiet",splits.join("　·　")),paired,grid);
    if (fresh) {
      const summary=node("p","cr-quiet","共探测 "+a.probes+" 次。至少一次匹配父版行为 "+a.matching_tasks+"/"+a.tasks+
        " 题，其中 "+a.ambiguous_tasks+" 题因位置不唯一停止。确认位置 "+a.reproduced+" 题，命中目标 "+
        a.located+"/"+a.tasks+" 题，有可编辑语句 "+a.editable+"/"+a.tasks+" 题。");
      results.insertBefore(summary,paired);
      if (expression) {
        results.insertBefore(milestones(),paired);
        results.insertBefore(node("p","cr-quiet","新版累计通过数 · 每格代表同一道题，按题号排列。选择阶段查看对应任务。"),paired);
      }
    }
    if (retry) {
      const actual=k=>selection.reduce((n,[,item])=>n+item.physical[k],0);
      results.append(
        node("p","cr-quiet","各组包含未定位任务。三种来源按最终补丁互斥计数。自由编写执行率只计模型写出的编辑。"+
          (extended?"模型和纯规则各自沿用前三轮记录。临时探测只提供诊断证据，增加的编辑从原代码重新构建。":expression?(ref==="rules"?"纯规则组按公开反例重排候选。":"上一版在首稿失败后让模型挑选候选或重写。"):ref==="ordered"?"按序组在初稿失败后优先试用排在首位的规则候选。":"纯规则组从第一轮就按顺序试用候选，无适用候选时停止。")),
        node("h3","","反例是否促成修复"),
        node("p","",(expression?"新版有 ":"模型组有 ")+a.retries+" 题在执行失败后继续尝试，随后 "+a.corrected_public+" 题通过公开样例，"+
          a.corrected_hidden+" 题通过保留样例。仅静态拒绝后再试的任务不计入纠错。"),
        expression?node("p","","新版自由编写 "+a.written+" 次，完整执行 "+a.written_runs+" 次。另尝试 "+a.rule+" 次规则编辑。只有模型编写的补丁通过保留检查，才计入模型编写通过。"):
        node("p","","模型在 "+a.menu_tasks+" 题中收到候选，共 "+a.routes+" 次选择，其中 "+a.invalid_routes+" 次无效。"+
          (a.predictions?"可核对的预测中，预计全部通过 "+a.predicted_all+" 次，预计部分改善 "+a.predicted_partial+
            " 次，实测命中 "+a.matched+"/"+a.predictions+" 次。":"没有可核对的效果预测。")),
        ...(ref==="ordered" && a.shared?[node("p","","两种模型策略都提交候选的 "+a.shared+" 题中，有 "+
          a.identical+" 题的变更文件内容相同。")]:[]),
        extended?node("p","cr-quiet","五种策略合计发出 "+actual("requests")+" 次本地请求，复用 "+actual("reused")+" 次。去重后共 "+fmt(actual("tokens"))+" token，耗时 "+time(actual("model_ms"))+"。耗时只计模型请求。"):
        expression?node("p","cr-quiet","三组独立编辑，不复用模型回复。两种模型策略共发出 "+actual("requests")+" 次本地请求，合计 "+fmt(actual("tokens"))+" token，耗时 "+time(actual("model_ms"))+"。模型耗时不包含检索和执行。"):
        node("p","cr-quiet","两种模型策略共用相同请求的回执，表内用量按各自单独运行计。三组去重后实际调用 "+
          actual("requests")+" 次，复用 "+actual("reused")+" 次，合计 "+fmt(actual("tokens"))+" token，耗时 "+time(actual("model_ms"))+"。"));
      if (extended) {
        const prev=sum("adaptive"), rules=sum("rules_plus");
        results.append(node("h3","","单看追加步骤"),
          node("p","","模型路径临时探测 "+a.branch_probes+" 次，追加 "+a.extra_edits+" 次编辑，完整执行 "+a.extra_executed+" 次，新增保留通过 "+a.extra_passed+
            " 题。纯规则路径临时探测 "+rules.branch_probes+" 次，追加 "+rules.extra_edits+" 次编辑，完整执行 "+rules.extra_executed+" 次，新增保留通过 "+rules.extra_passed+" 题。"),
          node("p","cr-quiet","追加请求 "+(a.requests-prev.requests)+" 次，使用 "+fmt(a.tokens-prev.tokens)+" token。追加步骤同时改变诊断方法和预算，不能单独归因于模型。"));
      }
      const breakdown=node("details","cr-breakdown");
      breakdown.append(node("summary","","查看每题停在哪一步"));
      const tally=node("table");
      const line=(tag,values)=>{
        const row=node("tr");
        values.forEach((v,i)=>{
          const cell=node(i?tag:"th","",v);
          if (tag==="th"||!i) cell.scope=tag==="th"?"col":"row";
          row.append(cell);
        });
        tally.append(row);
      };
      line("th",["过程与结果",names[primary],names[ref]]);
      for (const [key,title] of Object.entries(data.stops)) {
        const k="stop_"+key;
        if (a[k]||b[k]) line("td",[title,a[k],b[k]]);
      }
      breakdown.append(node("p","cr-quiet","每题只计一行。以父版为基准，比较是否曾减少公开样例中的失败数。实际提交仍取首次公开全过的补丁。"),tally);
      results.append(breakdown);
    } else results.append(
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

const meaning={true:"条件成立",false:"条件不成立",body:"进入循环",exhausted:"循环耗尽",
  break:"提前跳出",continue:"继续循环",next:"顺序执行",error:"异常转移",caught:"进入处理器",
  try:"进入受保护代码",case:"检查模式",match:"模式命中",miss:"未命中或守卫失败"};
const cue={identity:"对象身份比较",exit:"退出",loop:"循环",boundary:"边界",branch:"分支",ordering:"比较",
  exception:"异常处理",call:"函数调用",default_none:"默认值 None",falsey_fallback:"假值回退",
  short_circuit:"短路求值",yield:"生成元素",mutation:"原地更新",recursive:"递归调用"};

// Compare the same public input across the archived program, temporary
// experiment (if available) and first passing edit. No source is evaluated.
function realPaths(examples,node,field,local=false) {
  const section=node("details","cr-real");
  const controls=node("div","cr-bar cr-inputs");
  const pick=local?null:field("选择真实缺陷",examples.map(x=>[x.key,(x.panel||"B")+" · "+(x.number||x.key)+" · "+x.title]));
  const input=field("公开输入",[]);
  const context=node("p"), provenance=node("p","cr-quiet");
  const choices=node("div","cr-versions");
  choices.setAttribute("role","group");
  choices.setAttribute("aria-label","将同一输入切换到不同代码版本");
  const verdict=node("p","cr-output");
  const viewer=node("div","cr-program");
  const listing=node("div","cr-listing");
  const inspector=node("div","cr-inspect");
  const stepper=node("div","cr-nav");
  const prev=node("button","","上一步"), next=node("button","","下一步");
  const position=node("strong"), facts=node("div","cr-live");
  const guide=node("p","cr-lesson"), bound=node("p","cr-quiet");
  facts.setAttribute("aria-live","polite");
  prev.type=next.type="button";
  stepper.append(prev,position,next);
  inspector.append(stepper,facts);
  viewer.append(listing,inspector);
  if (local) {
    controls.classList.add("cr-single");
    section.open=true;
  } else controls.append(pick.wrap);
  controls.append(input.wrap);
  section.append(node("summary","",local?"逐步查看执行记录":"真实缺陷复盘 · "+examples.length+" 个案例"),
    node("p","cr-quiet",local?"选择同一输入，对照父版本与取得完整记录的各次执行。临时探测仅用于诊断。":
      "只展示公开输入，调用环境有所简化。B 组包含一次独立通过和三次事后复盘，C 组为揭晓后复盘。可在不同版本间切换并回看语句。"),
    controls,context,provenance,choices,verdict,viewer,guide,bound);

  const titles={parent:"父版本",probe:"临时探测",partial:"模型初稿",candidate:"候选补丁"};
  const format=pair=>pair[0]==="error"?"抛出 "+pair[1]:JSON.stringify(pair[1]);
  let example,active,index,at;
  function move(to) {
    const variant=example.variants[active], row=variant.rows[index];
    at=to;
    if (!row.path.length) {
      prev.disabled=next.disabled=true;
      position.textContent="—";
      listing.replaceChildren(node("p","cr-unavailable","当前输入没有可对应的语句。"));
      facts.replaceChildren(node("p","cr-quiet","只展示已确认的执行结果。"));
      return;
    }
    const key=row.path[at], following=row.path[at+1];
    const detail=variant.facts[key];
    const [tag,n]=key.split(":");
    const lines=variant.blocks[tag].split("\n");
    const offset=Math.max(0,Math.min(Number(n)-5,lines.length-10));
    listing.replaceChildren();
    for(let i=offset;i<Math.min(lines.length,offset+10);i++) {
      const id=tag+":"+(i+1);
      const cell=node("div","cr-statement");
      cell.classList.toggle("cr-hit",row.path.includes(id));
      cell.classList.toggle("cr-here",key===id);
      if (key===id) cell.setAttribute("aria-current","step");
      const marked=variant.marked.includes(id);
      cell.append(node("span","",id+(marked?" •":"")),node("code","",lines[i]));
      listing.append(cell);
    }
    prev.disabled=at<=0;
    next.disabled=at+1>=row.path.length;
    position.textContent=(at+1)+" / "+row.path.length;
    const edge=following?(meaning[row.edges[at]]||"下一条记录")+" → "+following:"本次路径结束";
    facts.replaceChildren(node("h4","",key+" · "+edge));
    if (row.exception[at]) facts.append(node("p","cr-observed","观察到 "+row.exception[at]));
    function fact(label,items) {
      if (items?.length) facts.append(node("p","",label+"　"+items.join("、")));
    }
    fact("语义",detail.signals.map(s=>cue[s]||s));
    fact("可能读取",detail.read);
    fact("写入目标",detail.write);
    fact("外层条件",detail.controls);
    const refs=node("div","cr-backlinks");
    function jump(label,j) {
      const button=node("button","",label+" · "+row.path[j]+"（第 "+(j+1)+" 步）");
      button.type="button";
      button.onclick=()=>{
        move(j);
        next.focus({preventScroll:true});
      };
      refs.append(button);
    }
    for (const write of row.links[at].writes) jump("可能写入 "+write.names.join("、"),write.index);
    for (const guard of row.links[at].guards) jump("回看外层条件",guard);
    if (row.links[at].caller!=null) jump("回看可能的调用方",row.links[at].caller);
    if (refs.children.length) facts.append(refs);
    const visits=row.path.filter(p=>p===key).length;
    if (visits>1) facts.append(node("p","cr-quiet","当前语句在这条轨迹中出现 "+visits+" 次。"));
    if (local && variant.offset!=null) facts.append(node("p","cr-quiet","当前显示返回的内层函数。行号相对内层函数，首行在外层第 "+(variant.offset+1)+" 行。"));
    facts.append(node("p","cr-quiet",local?"行号相对各自函数。圆点标记源码差异。父版与最后执行完整的编辑比较。":"行号相对各自函数。圆点标记与另一版本不同的行，临时探测标记条件行。"));
  }
  function select(name) {
    active=name;
    const row=example.variants[name].rows[index];
    for (const item of choices.children) item.setAttribute("aria-pressed",String(item.value===name));
    const label=local?example.variants[name].title:titles[name];
    const wanted=local?example.expected[index]:format(example.want[index]);
    verdict.textContent=label+" · 期望 "+wanted+"　实际 "+(local?row.display:format(row.result))+(row.ok?"　符合":"　不符");
    verdict.classList.toggle("cr-bad",!row.ok);
    move(row.focus);
  }
  function change() {
    index=Number(input.control.value);
    choices.replaceChildren();
    for (const [id,v] of Object.entries(example.variants)) {
      const button=node("button");
      button.type="button";
      button.value=id;
      button.append(node("span","",local?v.title:titles[id]),node("strong","",local?v.rows[index].display:format(v.rows[index].result)),
        node("span","","公开通过 "+v.passed+"/"+v.rows.length));
      button.onclick=()=>select(id);
      choices.append(button);
    }
    select(active);
  }
  function load() {
    example=local?examples[0]:examples.find(x=>x.key===pick.control.value);
    input.control.replaceChildren();
    const inputs=local?example.inputs:example.args.map(v=>JSON.stringify(v));
    inputs.forEach((v,i)=>input.control.add(new Option((i+1)+" · "+v,String(i))));
    context.textContent=local?"当前输入参数　"+inputs[0]:example.context;
    if (local) input.control.onchange=()=>{
      context.textContent="当前输入参数　"+inputs[Number(input.control.value)];
      change();
    };
    provenance.textContent=example.file+" · "+example.symbol+" · 父版 "+example.revision;
    guide.textContent=local?"读取和写入来自静态语法。回看链接按当前输入的执行顺序查找可能的赋值和控制条件。递归、别名和同行多个操作会造成歧义。":example.lesson;
    bound.textContent=local?"静态拒绝和执行不完整的修改只在决策列表中显示。":(example.original?"独立评测 · 模型首稿":"揭晓后复盘 · "+(example.attribution||"额外规则")+"，未改动原评测成绩")+
      " · 候选通过原保留输入 "+example.held+"/"+example.total+" 项。临时探测不计作候选。";
    active="parent";
    input.control.value="0";
    change();
  }
  prev.onclick=()=>move(at-1);
  next.onclick=()=>move(at+1);
  if (pick) pick.control.onchange=load;
  input.control.onchange=change;
  load();
  return section;
}

// Display only fixed teaching examples. All source text is rendered as text.
function walkthrough(examples,node,field) {
  const section=node("details","cr-demo");
  section.append(node("summary","","跟着执行路径找原因 · 6 个演示"),
    node("p","cr-quiet","合成 Python 示例，使用已记录的行事件。切换失败与正常输入，逐步查看语句和证据。示例不参与评测，也不调用模型。"));
  const controls=node("div","cr-bar cr-inputs");
  const pick=field("选择场景",examples.map(x=>[x.key,x.title]));
  const input=field("选择输入",[]);
  controls.append(pick.wrap,input.wrap);
  const body=node("div","cr-program");
  const source=node("div","cr-listing");
  const info=node("div","cr-inspect");
  const output=node("p","cr-output");
  const guide=node("p","cr-lesson");
  const stepper=node("div","cr-nav");
  const live=node("div","cr-live");
  live.setAttribute("aria-live","polite");
  const previous=node("button","","上一步");
  const next=node("button","","下一步");
  const pos=node("strong");
  for (const b of [previous,next]) b.type="button";
  stepper.append(previous,pos,next);
  info.append(stepper,live);
  body.append(source,info);
  section.append(controls,output,body,guide);

  const value=x=>JSON.stringify(x);
  let sample, row, index, lines;
  function move(to) {
    index=to;
    previous.disabled=index<1;
    next.disabled=index+1>=row.path.length;
    const key=row.path[index], detail=sample.detail[key];
    const at=sample.rows[0].path.includes(key);
    const following=row.path[index+1];
    pos.textContent=(index+1)+" / "+row.path.length;
    for (const [k,line] of lines) {
      line.classList.toggle("cr-hit",row.path.includes(k));
      line.classList.toggle("cr-here",key===k);
      if (key===k) line.setAttribute("aria-current","step");
      else line.removeAttribute("aria-current");
    }
    const path=row.edges[index];
    const change=following?(meaning[path]||"下一条记录")+" → "+following:"本次路径结束";
    live.replaceChildren(node("h4","",key+" · "+change));
    function fact(label,values) {
      if (values?.length) live.append(node("p","",label+"　"+values.join("、")));
    }
    fact("语义",detail.signals.map(s=>cue[s]||s));
    fact("读取",detail.read);
    fact("写入目标",detail.write);
    fact("递归省略", detail.omitted);
    if (at) {
      fact("失败路径的定义",detail.sources);
      fact("失败路径的调用",detail.calls);
    }
    fact(detail.origin?"失败路径的最终异常":"此处观察到的异常",detail.exceptions);
    const visits=sample.rows.filter(s=>!s.failed && s.path.includes(key)).length;
    live.append(node("p","cr-quiet","失败输入"+(at?"经过":"未经过")+"，正常输入有 "+visits+"/"+(sample.rows.length-1)+" 组经过。"));
  }
  previous.onclick=()=>move(index-1);
  next.onclick=()=>move(index+1);
  function select() {
    row=sample.rows[Number(input.control.value)];
    output.textContent="期望 "+value(row.expected)+"　"+(row.result[0]==="error"?"抛出 "+row.result[1]:"得到 "+value(row.result[1]));
    output.classList.toggle("cr-bad",row.failed);
    const start=row.path.indexOf(sample.start);
    move(start<0?0:start);
  }
  function load() {
    sample=examples.find(x=>x.key===pick.control.value);
    input.control.replaceChildren();
    sample.rows.forEach((r,i)=>input.control.add(new Option((r.failed?"失败":"正常")+" · "+value(r.arg),String(i))));
    input.control.value="0";
    source.replaceChildren();
    lines=new Map();
    for (const [label,code] of Object.entries(sample.sources)) {
      code.split("\n").forEach((text,i)=>{
        const key=label+":"+(i+1);
        const line=node("div","cr-statement");
        line.append(node("span","",key),node("code","",text));
        lines.set(key,line);
        source.append(line);
      });
    }
    guide.textContent=sample.lesson;
    select();
  }
  pick.control.onchange=load;
  input.control.onchange=select;
  load();
  return section;
}
