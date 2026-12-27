// The workbench owns the session. Never cache a credential or repository in the browser.
const states = {
  generating:"正在取证与生成补丁", testing:"正在测试原版与候选", review:"等待审核",
  denied:"已拒绝", invalid:"编辑未通过校验", failed:"测试未通过", passed:"仓库测试通过",
  unconfirmed:"结果未确认", unreproduced:"原版也已通过", inconclusive:"用例集合发生变化",
  interrupted:"上次执行中断"
};
const models = {q8:"Qwen3 8B", r32:"DeepSeek-R1 32B"};
const modelName = id => models[id] || "Qwen Coder";
const errors = {invalid_code:"替换中包含不允许的代码格式", unknown_name:"使用了未定义的名称",
  line_range:"替换行号超出可编辑范围", protected_effect:"改变了受保护的操作",
  output_truncated:"回答超出长度限制", test_failed:"仍有失败用例", duplicate:"与上一轮补丁相同",
  ambiguous:"多个函数符合现象，请补充区分样例", not_located:"未找到符合现象的函数", no_pass:"未得到合格的提案", wrong_result:"执行结果不符",
  incomplete_block:"语句块不完整", no_statement:"没有可编辑的完整语句", new_call:"引入了未获准的调用", unsafe_lookup:"改动超出允许的表达式范围",
  overlapping_edits:"改动的语句范围重叠", invalid_anchor:"编辑位置不在可替换的语句内",
  duplicate_anchor:"重复选择同一位置", stale_anchor:"位置或依赖文件已变化", outside_expression:"修改越过表达式边界",
  signature_mismatch:"实参与父版函数签名不匹配", duplicate_keyword:"关键字参数重复", unbound_local:"局部变量尚未赋值",
  nested_scope:"内层方法的作用域不明确或修改超过一处", empty_edit:"未返回编辑内容",
  unknown_attribute:"使用了原函数中未读取的属性", incomplete_execution:"未获得完整执行结果",
  duplicate_ast:"重复的修改", compile_error:"无法编译修改后的模块", unchanged:"修改未改变语法树"};
const roles = {condition:"分支条件",return:"返回值",value:"赋值右侧",dict_value:"字典值",
  element:"推导式元素",argument:"位置参数",keyword:"关键字值",keywords:"新增关键字参数",
  index:"下标",iterable:"迭代对象",transform:"结果计算",guard:"异常保护",producer:"上游赋值",
  boundary:"边界检查",undecoded:"未解析"};
const corrections = {compile_error:"只返回一条有效表达式",unknown_name:"核对当前可用名称",
  unbound_local:"检查赋值前可见的变量",protected_effect:"保留受保护的调用和写操作",
  signature_mismatch:"核对父版签名及已传入的参数",duplicate_keyword:"修改原参数的值",
  unchanged:"选择不同操作",duplicate_ast:"排除已尝试的修改",wrong_result:"对照失败样例与原本通过的样例",
  new_call:"沿用原调用名和已有依赖",output_truncated:"缩短替换内容"};

export function render(root, data, {el, fold, diff, request, benchmark, errorMessage}) {
  const panel = el("div", "projects"), view = el("div"), tabs = el("div","project-tabs");
  const status = el("p","project-notice");
  status.setAttribute("role","status");
  root.replaceChildren(panel);
  panel.append(el("h1","","本地仓库修复"), tabs, status, view);
  let version = 0, busy = false, timer;
  const repositories = new Map((data.repositories || []).map(r => [r.id,r]));
  const button = (label, action, cls="") => {
    const b = el("button",cls,label);
    b.type="button";
    b.onclick=action;
    return b;
  };
  const box = (cls,...children) => {
    const div=el("div",cls);
    div.append(...children);
    return div;
  };
  const label = (text, field, id) => {
    const name=el("label","",text);
    field.id=id;
    name.htmlFor=id;
    return box("project-field",name,field);
  };
  function reset(index) {
    clearTimeout(timer);
    version++;
    status.textContent="";
    view.replaceChildren();
    Array.from(tabs.children).forEach((item,i)=>item.setAttribute("aria-pressed",String(i===index)));
  }
  async function load(operation, done, write=false) {
    if (busy || !panel.isConnected) return;
    const v=version;
    busy=true;
    panel.inert=true;
    try {
      const value=await operation();
      if (v===version && panel.isConnected) done(value);
    } catch (error) {
      if (!panel.isConnected || v!==version) return;
      if (error.status===401) errorMessage(error);
      else status.textContent = error.status===409 ? "任务状态已变化，请到修复记录核对结果。" :
        error.status===400 ? "请核对模型、复现样例和问题描述，描述上限为 1,200 字节。" :
        error.status===413 ? "请精简问题和样例，整个请求不能超过 4,096 字节。" :
        write ? "请求结果待核实，请打开修复记录，勿重复提交。" : "读取失败，请检查服务与本地证据文件。";
    } finally {
      busy=false;
      panel.inert=false;
    }
  }
  function refresh(next) {
    return load(()=>request(), value=>{data=value; next();});
  }
  function action(body) {
    load(()=>request(body), job=>{
      reset(1);
      view.append(el("p","","正在读取任务…"));
      timer=setTimeout(()=>refresh(()=>detail(job.id)),30);
    },true);
  }
  function intake() {
    reset(0);
    if (!data.enabled) {
      view.append(el("h2","","尚未授权本地仓库"),
        el("p","","在启动工作台的命令后追加仓库参数，再重新登录。仅选择你信任的 Python 项目。"),
        el("pre","source","--repository /path/to/project"),
        el("p","","可以重复指定仓库，或在路径后追加 :: 和完整提交号。模型不会访问云端。"));
      return;
    }
    const repo=el("select"), model=el("select"), issue=el("textarea"), meta=el("p","project-meta");
    const results=el("div","project-results"), guide=el("div","project-guide");
    for (const r of repositories.values()) repo.add(new Option(r.name+"  ·  "+r.revision.slice(0,9),r.id));
    const options=data.auto_models||data.models;
    for (const m of options) {
      const option=new Option((models[m.id]||m.name)+(m.ready?"":" · 缺少本机文件"),m.id);
      option.disabled=!m.ready;
      model.add(option);
    }
    model.value=options.find(m=>m.ready)?.id || "";
    issue.rows=4;
    issue.maxLength=1200;
    issue.placeholder="描述实际行为和预期结果。请包含英文业务关键词，无需指定文件或函数。";
    const examples=el("textarea");
    const mode=el("select");
    if (data.guided_policy) mode.add(new Option("表达式填空 · 约束与纠错","guided"));
    if (data.compact_policy) mode.add(new Option("表达式填空 · 自动选择修改位置","compact"));
    if (data.expression_policy) mode.add(new Option("表达式 · 精准编辑与校验反馈","expression"));
    mode.add(new Option("长补丁 · 跨函数协同与两次纠错","extended"));
    mode.add(new Option("完整语句 · 反馈纠错与替代方案","statement"));
    mode.add(new Option("跨函数协同 · BGE-M3 语义检索","linked"));
    mode.add(new Option("单函数 · 关键词检索","auto"));
    if (data.guided_policy && data.preferred_policy==="guided") mode.value="guided";
    else if (data.compact_policy && data.preferred_policy==="compact") mode.value="compact";
    else if (data.expression_policy) mode.value="expression";
    else if (data.statement_policy) mode.value="statement";
    examples.rows=3;
    examples.placeholder='[{"args":[3,2],"expected":5,"actual":1}]';
    const auto=button("授权自主定位与修复",()=>{
      if (!issue.value.trim()) {issue.focus();status.textContent="请先填写问题描述。";return;}
      const raw=examples.value.trim()||"[]";
      try {
        if (!Array.isArray(JSON.parse(raw))) throw Error();
      } catch {
        examples.focus();status.textContent="请填写 JSON 数组，或留空。";return;
      }
      action({action:mode.value,repo:repo.value,issue:issue.value.trim(),examples:raw,
        model:model.value,id:crypto.randomUUID().replaceAll("-","")});
    },"primary");
    const budget=el("p","project-meta");
    function update() {
      const r=repositories.get(repo.value);
      meta.textContent=r.files+" 个 Python 文件 · "+r.functions+" 个函数 · "+
        (r.tests ? r.tests+" 个测试文件（"+r.framework+"）" : "未找到 tests/test_*.py");
      auto.disabled=!model.value||data.busy;
      const extended=["extended","statement","expression","compact","guided"].includes(mode.value);
      const active={guided:data.guided_policy,compact:data.compact_policy,expression:data.expression_policy,statement:data.statement_policy}[mode.value];
      const limits=active ? active.version+" · "+active.diagnostics+" 次诊断，最多 "+active.edits+" 次编辑，每轮 "+active.output_tokens+" 个输出 token" :
        extended ? "最多 4 轮，每轮 384 个输出 token，最多修改 6 处" : "自主模式最多 3 轮，每轮 96 个输出 token";
      budget.textContent=model.value ? limits : "本机暂不可推理，可先定位函数";
      results.replaceChildren();
      status.textContent="";
      guide.replaceChildren(el("h2","","本次快照"), el("strong","",r.name),el("code","",r.revision),
        el("p","","只读已提交的 Python 文件，不含工作区改动。"),
        el("h3","","自主模式"),el("p","","提供样例即授权在断网副本中探测最多 "+(active?active.probes:8)+" 个函数、执行最多 "+(active?active.executions:extended?6:4)+" 个候选。模型可修正"+(active?active.edits-1:extended?"两":"一")+"次，也可回退到规则搜索。仅使用可信仓库和无敏感信息的样例。"),
        el("p","","协同模式需要本地 BGE-M3，可同时修改调用方和一个直接依赖。样例留空仅做静态定位和提案。仓库测试需另行批准。原仓库保持不变。"),
        el("h3","","手动模式"),el("p","","先选择函数，再生成补丁。支持四处替换，每轮最多 224 个输出 token。Coder 仅用于自主模式。"));
      if (mode.value==="statement") guide.append(el("h3","","完整语句修复"),el("p","","按原始语句边界替换。若补丁失败，下一轮会排除已尝试的策略，并参考失败和回归样例。"));
      if (mode.value==="expression") guide.append(el("h3","","表达式修复"),el("p","","可修改条件、返回值、参数、字典值和下标。系统保留其余源码，检查作用域和调用签名，并把拒绝原因或失败样例交给下一轮。"));
      if (mode.value==="guided") guide.append(el("h3","","带约束的表达式填空"),el("p","","系统选定一至两处位置，说明原有条件、值类型和参数限制。模型填写表达式。修改失败时，下一轮会收到具体原因和失败样例。"));
      if (mode.value==="compact") guide.append(el("h3","","表达式填空"),el("p","","系统根据问题和样例选定一至两处位置。模型只填写替换内容。每轮核对作用域、参数和原有调用，失败时反馈错误和样例差异。"));
    }
    mode.onchange=repo.onchange=model.onchange=issue.oninput=update;
    update();
    const search=button("定位相关函数",()=>{
      const input={repo:repo.value,issue:issue.value.trim()};
      if (!input.issue) {issue.focus();status.textContent="请先填写问题描述。";return;}
      load(()=>request({action:"search",...input}),({hits})=>{
        results.replaceChildren();
        status.textContent="";
        if (!hits.length) {
          results.append(el("p","","没有命中可编辑函数。请补充准确的 Python 标识符，或检查函数是否超过 3,072 字节。"));
          return;
        }
        const picker=el("select"),source=el("pre","source");
        hits.forEach((hit,i)=>picker.add(new Option(hit.symbol+"  ·  "+hit.path+"  L"+hit.start,String(i))));
        const preview=()=>{
          const item=hits[Number(picker.value)];
          source.textContent=item.code.split("\n").map((line,n)=>String(n+item.start).padStart(4)+"   "+line).join("\n");
        };
        picker.onchange=preview;
        preview();
        const submit=button("用 "+modelName(model.value)+" 生成补丁",()=>{
          action({...input,action:"generate",choice:hits[Number(picker.value)].choice,model:model.value,
                  id:crypto.randomUUID().replaceAll("-","")});
        },"primary");
        if (!model.value || model.value==="coder" || data.busy) {
          submit.disabled=true;
          submit.textContent=data.busy?"已有任务执行中":model.value==="coder"?"Coder 仅支持自主模式":"本机模型未就绪";
        }
        results.append(label("候选函数 · "+hits.length,picker,"project-symbol"),source,submit);
      });
    });
    const form=box("project-composer",
      box("project-options",box("",label("仓库与提交",repo,"project-repo"),meta),
        box("",label("本地模型",model,"project-model"),budget)),
      label("问题描述",issue,"project-issue"),
      label("自主修复范围",mode,"project-mode"),
      label("公开复现样例（可选）",examples,"project-examples"),
      el("p","project-meta","最多 8 组不同位置参数。实际结果可填 actual 或异常名 actual_error，也可整批省略。填写样例后会断网执行函数和候选。"),
      box("project-actions",auto,search),results);
    if (data.busy) status.textContent="已有任务执行中，请在修复记录中查看。";
    view.append(box("project-layout",form,guide));
  }
  function history() {
    reset(1);
    if (!data.jobs?.length) view.append(el("p","","还没有仓库修复记录。"));
    for (const j of data.jobs||[]) {
      const row=button("",()=>detail(j.id),"project-row");
      row.append(box("",el("strong","",j.citation.symbol),el("p","",j.issue)),
        el("code","",repositories.get(j.repo).name+" · "+modelName(j.model)),el("span","",states[j.status]));
      view.append(row);
    }
    if (data.busy) timer=setTimeout(()=>refresh(history),2500);
  }
  function detail(id) {
    reset(1);
    const j=data.jobs.find(item=>item.id===id);
    if (!j) return history();
    const repo=repositories.get(j.repo), cite=j.citation;
    const header=box("heading",button("‹ 修复记录",()=>refresh(history)),el("strong","project-state",states[j.status]));
    const left=box("project-composer",el("h2","",cite.symbol),el("p","",j.issue),
      el("code","project-path",cite.path?cite.path+" · L"+cite.start+"–"+cite.end:"尚未锁定函数"));
    const right=box("project-guide",el("h2","",modelName(j.model)),el("strong","",repo.name),
      el("code","",j.revision),el("h3","",j.guided?"带约束的填空修复记录":j.compact?"表达式填空修复记录":j.expression?"表达式修复记录":j.statement?"完整语句修复记录":j.extended?"长补丁修复记录":j.auto?"自主修复记录":"第 "+j.round+" 轮"));
    view.append(header,box("project-layout",left,right));
    j.attempts.forEach((a,i)=>{
      const part=box("project-attempt");
      right.append(el("p","",(j.auto?"":"第 "+(i+1)+" 轮 · ")+"MCP "+a.calls+" 次 · "+a.tokens+" token · "+(a.elapsed_ms/1000).toFixed(1)+" 秒"));
      if (a.summary) {
        const s=a.summary;
        part.append(el("h3","","自主定位 · "+s.probes+" 个函数 · "+s.turns+" 轮推理"));
        if (s.decision) {
          const d=s.decision, c=d.counts;
          part.append(el("p","",d.policy+" · 诊断 "+c.diagnostics+" 次 · 编辑 "+c.edits+
            " 次 · 模型补丁执行 "+c.model_executions+" 次 · 规则补丁执行 "+c.rule_executions+" 次"));
          if (d.status==="unverified") part.append(el("strong","","未提供复现样例，仅有静态提案。"));
          if (d.origin) part.append(el("p","","候选来源 · "+(d.origin==="model"?"模型编辑":"规则回退")));
        }
        for (const site of s.anchors||[]) {
          const [start,col,end,stop]=site.position;
          part.append(el("code","project-path",site.at+" · "+(roles[site.role]||site.role)+" · "+site.scope+
            " · L"+start+":"+col+"–L"+end+":"+stop+"（UTF-8 字节列，起点为 0）"));
        }
        if (j.linked) {
          part.append(el("p","","BGE-M3 重排 "+s.semantic+" 个函数"));
          if (s.alias_grounded) part.append(el("p","","已向模型说明调用方使用的导入别名。"));
          for (const [key,site] of Object.entries(j.sites||{})) {
            part.append(el("code","project-path",key+" · "+site.symbol+" · "+site.path+" L"+site.start+"–"+site.end));
          }
          for (const frame of s.exceptions||[]) {
            part.append(el("p","",frame.error+" · "+frame.depth+" 层调用 · "+frame.types.join("、")));
          }
        }
        const tools={compare_paths:"比较执行路径",inspect_callee:"检查调用关系",inspect_exception:"检查异常栈",inspect_branch:"检查分支"};
        if (s.tool) part.append(el("p","",tools[s.tool]+
          (s.lines.length?" · 可疑行 "+s.lines.join("、"):" · 仅静态检查")));
        for (const step of s.steps||[]) {
          const anchors=step.anchors.length?step.anchors.join(" + "):"未选定位置";
          const outcome=step.executed?(step.error?"已执行":"公开样例通过"):(step.error?"未执行":"仅静态校验");
          const record=el("div","project-edit-step");
          record.dataset.result=!step.executed?"static":step.error?"failed":"passed";
          record.append(el("strong","","编辑 "+step.round+" · "+anchors+" · "+outcome));
          const details=[];
          const revision=s.revisions?.[step.round-1];
          if (step.error && revision && roles[revision.strategy]) details.push(roles[revision.strategy]);
          if (step.normalized) details.push("已规范化表达式");
          if (step.error) details.push(errors[step.error]||step.error);
          if (step.repeated) details.push("重复失败");
          if (step.failed) details.push("失败 "+step.failed+" 项，新增失败 "+step.regressed+" 项");
          const hint=corrections[step.error];
          if (hint) details.push(hint);
          if (details.length) record.append(el("p","",details.join(" · ")));
          part.append(record);
        }
        for (const t of s.trials) if (!s.steps?.length||t.origin!=="model") part.append(el("p","", (t.origin==="model"?"模型":"规则")+" · "+(t.functions?t.functions.join(" + "):"L"+t.line)+
          (s.status==="unverified"?" · 未提供样例，仅静态校验":t.failures?" · "+t.failures+" 个样例失败":" · 公开样例通过")));
        if (!s.steps?.length && s.revisions?.length) {
          for (const r of s.revisions) {
            const hint=j.expression && corrections[r.error];
            part.append(el("p","",(roles[r.strategy]||r.strategy)+" · "+(errors[r.error]||r.error)+(r.repeated?" · 重复失败":"")+
              (r.failed?" · 失败 "+r.failed+" 项，新增失败 "+r.regressed+" 项":"")+(hint?" · "+hint:"")));
          }
        } else if (!s.steps?.length && s.errors.length) part.append(fold("排除的假设",el("p","",s.errors.map(e=>errors[e]||e).join("、"))));
      }
      if (a.error) part.append(el("p","error",(errors[a.error]||"未通过校验")+" · "+a.error));
      if (a.diff) part.append(diff(a.diff,false));
      if (a.before && a.after) {
        const score=t=>(t.total-t.failed)+"/"+t.total;
        part.append(el("strong","","原版 "+score(a.before)+" → 候选 "+score(a.after)+" · 跳过 "+a.after.skipped));
        if (a.after.detail || a.before.detail) part.append(fold("测试反馈",el("pre","source",a.after.detail||a.before.detail)));
      }
      part.append(fold("模型回执摘要",el("code","",a.receipt)));
      left.append(i===j.attempts.length-1 ? part : fold("上一轮",part));
    });
    const command=(title,op,cls="primary")=>{
      const b=button(title,()=>action({action:op,id,binding:j.binding}),cls);
      b.disabled=data.busy;
      return b;
    };
    const last=j.attempts.at(-1);
    if (["generating","testing"].includes(j.status)) {
      right.append(el("p","","可以离开此页，稍后从修复记录查看。"));
      timer=setTimeout(()=>refresh(()=>detail(id)),2200);
    } else if (j.status==="review") {
      if (repo.tests) {
        right.append(el("p","","将分别执行原版与候选的 tests/ 测试。只批准你信任的代码。"),command("批准断网测试","test"));
      } else right.append(el("p","","缺少 tests/test_*.py，仅可导出未验证的提案。"));
    } else if (!j.auto&&["invalid","failed"].includes(j.status)&&j.round===1) {
      right.append(command("根据反馈再改一次","correct"));
    } else if (["unconfirmed","interrupted"].includes(j.status)) {
      right.append(el("p","","请核对本机模型、测试依赖和容器状态。系统不会自动重放。"));
    } else if (j.status==="passed") right.append(el("p","","仓库样例通过，尚未独立判题。"));
    if (["review","invalid","failed"].includes(j.status)) right.append(command("拒绝并结束","reject","danger"));
    if (j.status==="passed" || (j.status==="review"&&!repo.tests)) {
      right.append(button(j.status==="passed"?"下载补丁":"下载未验证提案",()=>{
        const a=el("a");
        a.download="aetheros-"+j.id+".patch";
        a.href=URL.createObjectURL(new Blob([last.diff],{type:"text/plain;charset=utf-8"}));
        a.click();
        setTimeout(()=>URL.revokeObjectURL(a.href),10000);
      },"primary"));
    }
    if (j.binding) right.append(fold("提案绑定摘要",el("code","",j.binding)));
  }
  function scores() {
    reset(2);
    load(benchmark,({summary,rows})=>{
      view.append(el("h2","","R4-11 · 10 道开源历史缺陷"),
        el("p","","两组使用同一批任务。下表列出独立验收结果，不含本地仓库新任务或事后开发回放。"));
      for (const [id,name] of Object.entries(models)) {
        const m=summary[id];
        view.append(box("project-score",el("strong","",name),el("b","",m.passed+" / "+m.tasks),
          el("span","",m.total_tokens+" token · "+(m.model_ms/1000).toFixed(1)+" 秒")));
      }
      rows.slice(0,10).forEach((r,i)=>{
        const pair=[r,rows[i+10]].map(item=>models[item.arm]+" · "+item.status+" · "+item.total_tokens+" token");
        view.append(fold(r.case+"  "+r.selected,el("p","",pair.join(" ｜ "))));
      });
    });
  }
  tabs.append(button("创建任务",()=>refresh(intake)),button("修复记录",()=>refresh(history)),button("双模型评测",scores));
  intake();
}
