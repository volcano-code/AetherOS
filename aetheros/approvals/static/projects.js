// The workbench owns the session. Never cache a credential or repository in the browser.
const states = {
  generating:"正在取证与生成补丁", testing:"正在测试原版与候选", review:"等待审核",
  accepting:"正在独立验收", verified:"独立验收通过", independent_failed:"独立验收未通过",
  cancelled:"已停止", superseded:"已被新提案替代", denied:"已拒绝", invalid:"编辑未通过校验", failed:"测试未通过", passed:"仓库测试通过",
  unconfirmed:"结果未确认", unreproduced:"未复现故障", inconclusive:"证据不可比",
  interrupted:"上次执行中断", ambiguous:"多个候选", not_located:"未定位", located:"已定位",
  static_only:"仅静态建议", dependency_missing:"缺少测试依赖", missing_data:"缺少数据文件",
  timed_out:"测试超时", environment_missing:"测试环境不可用", no_tests:"缺少仓库测试",
  reference_failed:"参考版仍有失败", reproduced:"历史缺陷已复现", baseline_failed:"基准测试有失败",
  invalid_receipt:"测试回执不完整", setup_error:"测试初始化失败", collection_error:"无法收集测试",
  output_limit:"测试输出超过上限", runner_failed:"执行器失败", encoder_missing:"缺少向量模型",
  index_invalid:"向量索引不可用", encoder_timeout:"检索超时", encoder_unavailable:"编码器不可用",
  unsupported_config:"配置暂不支持", incompatible_environment:"测试环境不一致"
};
const models = {q8:"Qwen3 8B", r32:"DeepSeek-R1 32B"};
const modelName = id => models[id] || ({pytest:"原生测试",bge:"BGE-M3",lexical:"词法检索 + 规则",rules:"混合检索 + 规则"})[id] || "Qwen Coder";
const reasonOf = j => j.status==="invalid" && ["ambiguous","not_located"].includes(j.attempts.at(-1)?.error || j.attempts.at(-1)?.summary?.status) ?
  (j.attempts.at(-1).error || j.attempts.at(-1).summary.status) : j.status;
function stateName(j) {
  if (j.progress?.stopping) return "正在停止";
  if (j.status==="generating" && j.rules_only) return "正在搜索规则候选";
  if (j.status==="generating" && j.locate) return "正在定位函数";
  if (j.status==="testing" && j.native) return "正在复现仓库测试";
  return states[reasonOf(j)] || "待核对";
}
const errors = {no_reached_statement:"未找到执行过的可编辑语句",contradicted_goal:"诊断与期望结果冲突，已改用执行证据",
  loop_boundary:"修改可能扩大循环的执行范围",lost_default_provider:"修改移除了原有的默认值来源",
  predicate_drift:"修改范围超出了分支条件",loop_drift:"循环体发生了额外变化",declined:"模型放弃了受限修改",invalid_expression:"内容不是有效表达式",invalid_code:"替换中包含不允许的代码格式", unknown_name:"使用了未定义的名称",
  line_range:"替换行号超出可编辑范围", protected_effect:"改变了受保护的操作",
  output_truncated:"回答超出长度限制", test_failed:"仍有失败用例", duplicate:"与上一轮补丁相同",
  ambiguous:"多个函数符合现象，请补充区分样例", not_located:"未找到符合现象的函数", no_pass:"未得到合格的提案", wrong_result:"执行结果不符",
  incomplete_block:"语句块不完整", no_statement:"没有可编辑的完整语句", new_call:"引入了未获准的调用", unsafe_lookup:"改动超出允许的表达式范围",
  function_contract:"函数声明或文档发生变化",new_iteration:"新增循环超过限制",excessive_change:"函数改动过大",
  outside_function:"修改越过函数边界",stale_site:"原函数与快照不一致",overlap:"多处修改范围重叠",
  shadowed_name:"新增变量遮蔽了原有名称",invalid_header:"分支或循环头格式无效",call_arity:"函数参数数量不符",
  rewrite_target:"重写需选取整个函数",invalid_text:"编辑内容含无效字符或长度超限",module_drift:"模块包含预期外改动",
  overlapping_edits:"改动的语句范围重叠", invalid_anchor:"编辑位置不在可替换的语句内",
  duplicate_anchor:"重复选择同一位置", stale_anchor:"位置或依赖文件已变化", outside_expression:"修改越过表达式边界",
  signature_mismatch:"实参与父版函数签名不匹配", duplicate_keyword:"关键字参数重复", unbound_local:"局部变量尚未赋值",
  nested_scope:"内层方法的作用域不明确或修改超过一处", empty_edit:"未返回编辑内容",
  unknown_attribute:"使用了原函数中未读取的属性", incomplete_execution:"未获得完整执行结果",
  ineffective_output:"输出与原版完全相同",ineffective:"修改未改变有效逻辑",duplicate_hypothesis:"同一修复思路已被排除",
  repeated_output:"不同修改产生同样的失败",runtime_error:"引入新的异常",regression:"原本通过的样例失败",
  constant_guard:"条件未有效区分输入",dead_tail:"存在无法执行的后续语句",mixed_output:"回复混入无关内容",
  invalid_reply:"无法解析完整回复",preserve_suite:"必须保留原语句块",invalid_parent:"未确认原版故障",
  missing_return:"原有返回值丢失",expression_drift:"表达式影响了周边代码",guard_drift:"保护条件和返回值不一致",
  duplicate_rejection:"重复提交已被排除的修改",no_executable_anchor:"无可编辑的语句",no_visible_anchor:"上下文内未找到可编辑语句",
  duplicate_ast:"重复的修改", compile_error:"无法编译修改后的模块", unchanged:"修改未改变语法树"};
const roles = {condition:"分支条件",return:"返回值",value:"赋值右侧",dict_value:"字典值",
  element:"推导式元素",argument:"位置参数",keyword:"关键字值",keywords:"新增关键字参数",
  index:"下标",iterable:"迭代对象",transform:"结果计算",guard:"异常保护",producer:"上游赋值",
  boundary:"边界检查",undecoded:"未解析"};
const corrections = {compile_error:"只返回一条有效表达式",unknown_name:"核对当前可用名称",
  unbound_local:"检查赋值前可见的变量",protected_effect:"保留受保护的调用和写操作",
  signature_mismatch:"核对父版签名及已传入的参数",duplicate_keyword:"修改原参数的值",
  unchanged:"选择不同操作",duplicate_ast:"排除已尝试的修改",wrong_result:"对照失败样例与原本通过的样例",
  ineffective_output:"换一个会影响失败输入的位置", repeated_output:"排除产生相同错误的方案",
  regression:"保留原来通过的行为",runtime_error:"核对异常位置和变量类型",
  duplicate_rejection:"改用其他表达式或位置",preserve_suite:"只修改条件，保留原有分支内容",
  new_call:"沿用原调用名和已有依赖",output_truncated:"缩短替换内容"};

export function render(root, data, {el, fold, diff, request, benchmark, evidence, editing, confirmation, causal, errorMessage}) {
  const panel = el("div", "projects"), view = el("div"), tabs = el("div","project-tabs");
  const status = el("p","project-notice");
  status.setAttribute("role","status");
  root.replaceChildren(panel);
  panel.append(el("h1","","本地仓库修复"), tabs, status, view);
  let version = 0, busy = false, timer, draft;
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
      if (body.examples) draft={id:job.id, examples:body.examples};
      reset(1);
      view.append(el("p","","正在读取任务…"));
      timer=setTimeout(()=>refresh(()=>detail(job.id)),30);
    },true);
  }
  function intake(previous) {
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
    const ruleMode=()=>data.rule_policy?.routes.includes(mode.value) || false;
    let selectedModel=model.value;
    if (data.rule_policy) {
      mode.add(new Option("词法检索 + 规则 · 无需模型","lexical"));
      mode.add(new Option("混合检索 + 规则 · 本地 BGE-M3","rules"));
      const noModel=new Option("无需生成模型","off");
      noModel.disabled=true;
      model.add(noModel);
    }
    const delivery=new Option("仓库原生测试 · 问题描述生成补丁","deliver");
    if (data.delivery_policy && Object.keys(data.contracts||{}).length) mode.add(delivery);
    const compose=new Option("R5-01 · 多处协同编辑","compose");
    if (data.atomic_policy && Object.keys(data.contracts||{}).length) mode.add(compose);
    const reliable=new Option("R5-02 · 根据执行结果自主纠错","reliable");
    if (data.reliable_policy && Object.keys(data.contracts||{}).length) mode.add(reliable);
    const scoped=new Option("R5-02.2 · 变量作用域提示（实验）","scoped");
    if (data.scoped_policy && Object.keys(data.contracts||{}).length) mode.add(scoped);
    const causal=new Option("R5-03 · 根因分析与多轮修复","causal");
    if (data.causal_policy && Object.keys(data.contracts||{}).length) mode.add(causal);
    const retry=new Option("R5-03.2 · 反例纠错与候选选择","causal_retry");
    if (data.retry_policy && Object.keys(data.contracts||{}).length) mode.add(retry);
    const moduleOption=new Option("R5-03.3 · 模块常量与反例纠错","causal_context");
    if (data.context_policy && Object.keys(data.contracts||{}).length) mode.add(moduleOption);
    const choosing=()=>mode.value==="causal_retry" || mode.value==="causal_context";
    const needsExamples=()=>mode.value==="causal" || choosing();
    const correctionMode=()=>needsExamples() || ["reliable","scoped"].includes(mode.value);
    const nativeMode=()=>["deliver","compose"].includes(mode.value) || correctionMode();
    const staticOnly=()=>nativeMode() && !correctionMode();
    if (data.recovery_policy) mode.add(new Option("全仓定位 · 执行反馈纠错","recover"));
    if (data.resolution_policy) mode.add(new Option("全仓定位与消歧 · 约束表达式修复","resolve"));
    if (data.guided_policy) mode.add(new Option("表达式填空 · 约束与纠错","guided"));
    if (data.compact_policy) mode.add(new Option("表达式填空 · 自动选择修改位置","compact"));
    if (data.expression_policy) mode.add(new Option("表达式 · 精准编辑与校验反馈","expression"));
    mode.add(new Option("长补丁 · 跨函数协同与两次纠错","extended"));
    mode.add(new Option("完整语句 · 反馈纠错与替代方案","statement"));
    mode.add(new Option("跨函数协同 · BGE-M3 语义检索","linked"));
    mode.add(new Option("单函数 · 关键词检索","auto"));
    if (data.rule_policy) mode.value="lexical";
    else if (data.recovery_policy) mode.value="recover";
    else if (data.resolution_policy) mode.value="resolve";
    else if (data.guided_policy && data.preferred_policy==="guided") mode.value="guided";
    else if (data.compact_policy && data.preferred_policy==="compact") mode.value="compact";
    else if (data.expression_policy) mode.value="expression";
    else if (data.statement_policy) mode.value="statement";
    examples.rows=3;
    examples.placeholder='[{"args":[3,2],"expected":5,"actual":1}]';
    if (previous) {
      repo.value=previous.repo;
      issue.value=previous.issue;
      if (draft?.id===previous.id && draft.examples!=="[]") examples.value=draft.examples;
      if (options.some(m=>m.ready && m.id===previous.model)) model.value=previous.model;
    }
    if (previous?.rules_only && data.rule_policy) mode.value=previous.model;
    function exampleProblem(rows) {
      if (needsExamples() && !rows.length) return "根因分析需要至少一组公开复现样例。";
      if (rows.length>8) return "最多填写 8 组不同的复现样例。";
      let known=0;
      for (const [index,row] of rows.entries()) {
        const where="第 "+(index+1)+" 组";
        if (!row || !Array.isArray(row.args) || row.args.length>12 || !Object.hasOwn(row,"expected")) {
          return where+"需要参数数组 args 和期望值 expected，每组最多 12 个参数。";
        }
        if (Object.keys(row).some(k=>!["args","expected","actual","actual_error"].includes(k))) {
          return where+"包含无法识别的字段。请检查 args、expected、actual 或 actual_error。";
        }
        if (Object.hasOwn(row,"actual_error")) {
          if (Object.hasOwn(row,"actual") || typeof row.actual_error!=="string" ||
              !/^[A-Za-z_][A-Za-z_0-9]{0,63}$/.test(row.actual_error)) {
            return where+"只能填写实际值 actual 或异常名 actual_error 中的一项，异常名可填 ValueError 等。";
          }
          known++;
        } else if (Object.hasOwn(row,"actual")) known++;
      }
      if (mode.value==="causal_context" && known!==rows.length) return "模块常量模式需要原版实际结果，请给每组填写 actual 或 actual_error。";
      if (known && known!==rows.length) return "请给每组都填写实际值或异常名，或全部省略。";
      return "";
    }
    function begin(preview) {
      if (!issue.value.trim()) {issue.focus();status.textContent="请先填写问题描述。";return;}
      if (!preview && staticOnly()) {
        action({action:mode.value,repo:repo.value,issue:issue.value.trim(),model:model.value,id:crypto.randomUUID().replaceAll("-","")});
        return;
      }
      const raw=staticOnly()?"[]":examples.value.trim()||"[]";
      try {
        const rows=JSON.parse(raw);
        if (!Array.isArray(rows)) throw Error();
        if (correctionMode()) {
          const problem=exampleProblem(rows);
          if (problem) { examples.focus();status.textContent=problem;return; }
        }
        if (!preview && ruleMode() && (!rows.length || !rows.every(row=>row && Array.isArray(row.args)
            && "expected" in row && (("actual" in row)!==("actual_error" in row)))
            || !rows.some(row=>"actual_error" in row || JSON.stringify(row.actual)!==JSON.stringify(row.expected)))) {
          examples.focus();
          status.textContent="请填写至少一个失败样例，包含参数、实际值或异常名，以及期望值。";
          return;
        }
      } catch {
        examples.focus();status.textContent=ruleMode()||needsExamples()?"请按示例填写 JSON 数组。":"请填写 JSON 数组，或留空。";return;
      }
      const job={repo:repo.value,issue:issue.value.trim(),examples:raw,id:crypto.randomUUID().replaceAll("-","")};
      if (preview) action({...job,action:"locate"});
      else if (ruleMode()) action({...job,action:mode.value});
      else action({...job,action:mode.value,model:model.value});
    }
    const auto=button("授权自主定位与修复",()=>begin(false),"primary");
    const locate=button("仅定位函数",()=>begin(true));
    locate.disabled=data.busy;
    const budget=el("p","project-meta");
    const exampleField=label("公开复现样例（可选）",examples,"project-examples");
    const help=el("p","project-meta","最多 8 组不同位置参数。实际结果可填 actual 或异常名 actual_error，也可整批省略。填写样例后会断网执行函数和候选。");
    const ordinaryHelp=help.textContent;
    const fallback=data.rule_policy ? "lexical" : mode.value;
    let current;
    function update() {
      const r=repositories.get(repo.value);
      const planForDelivery=data.contracts?.[r.id];
      delivery.disabled=compose.disabled=reliable.disabled=scoped.disabled=causal.disabled=retry.disabled=moduleOption.disabled=!planForDelivery;
      if (r.id!==current) {
        if (data.delivery_policy && planForDelivery && !previous && (!data.rule_policy || selectedModel)) mode.value="deliver";
        else if (planForDelivery && !current && previous?.module_context && data.context_policy) mode.value="causal_context";
        else if (planForDelivery && !current && previous?.retry && data.retry_policy) mode.value="causal_retry";
        else if (planForDelivery && !current && previous?.causal && data.causal_policy) mode.value="causal";
        else if (planForDelivery && !current && previous?.scoped && data.scoped_policy) mode.value="scoped";
        else if (planForDelivery && !current && previous?.reliable && data.reliable_policy) mode.value="reliable";
        else if (nativeMode()) mode.value=fallback;
        current=r.id;
      }
      const native=nativeMode(), rules=ruleMode();
      model.disabled=rules;
      if (rules) {
        if (model.value!=="off") selectedModel=model.value;
        model.value="off";
      } else if (model.value==="off") model.value=selectedModel;
      locate.hidden=rules && mode.value==="lexical";
      search.hidden=rules || mode.value==="compose" || correctionMode();
      auto.textContent=rules?"授权规则搜索":"授权自主定位与修复";
      exampleField.firstElementChild.textContent=rules||needsExamples()?"公开复现样例（必填）":"公开复现样例（可选）";
      help.textContent=rules?"请提供 1 至 8 组位置参数。每组填写实际值 actual 或异常名 actual_error，以及期望值 expected。至少有一组会失败。":ordinaryHelp;
      if (correctionMode()) help.textContent="每组填写 args 和 expected，可再填写 actual 或 actual_error。"+ordinaryHelp;
      if (mode.value==="causal_context") help.textContent="每组填写 args、expected 和原版实际结果 actual 或异常名 actual_error。"+ordinaryHelp;
      if (needsExamples()) help.textContent="需要能复现故障的参数和期望结果。建议再提供一组原本正常的样例，便于比较两条路径。"+help.textContent;
      exampleField.style.display=help.style.display=staticOnly()?"none":"";
      const plan=data.native?.find(p=>p.repo===r.id && p.reference===r.id);
      const files=plan&&!plan.problem ? plan.suites.filter(p=>p.endsWith(".py")).length : r.tests;
      meta.textContent=r.files+" 个 Python 文件 · "+r.functions+" 个函数 · "+
        (files ? files+" 个测试文件" : "未找到仓库测试");
      auto.disabled=(!rules && !model.value)||data.busy;
      const extended=["extended","statement","expression","compact","guided"].includes(mode.value);
      const active={causal_context:data.context_policy,causal_retry:data.retry_policy,causal:data.causal_policy,scoped:data.scoped_policy,reliable:data.reliable_policy,compose:data.atomic_policy,deliver:data.delivery_policy,recover:data.recovery_policy,resolve:data.resolution_policy,guided:data.guided_policy,compact:data.compact_policy,expression:data.expression_policy,statement:data.statement_policy}[mode.value];
      const limits=active ? active.version+" · "+(needsExamples()?"最多 ":"")+active.diagnostics+
        (choosing()?" 次选择，最多 ":" 次诊断，最多 ")+active.edits+" 次编辑，每轮 "+active.output_tokens+" 个输出 token" :
        extended ? "最多 4 轮，每轮 384 个输出 token，最多修改 6 处" : "自主模式最多 3 轮，每轮 96 个输出 token";
      const experiment=data.rule_policy?"实验功能 · ":"";
      budget.textContent=experiment+(model.value ? limits : "本机暂不可推理，可先定位函数");
      results.replaceChildren();
      status.textContent="";
      if (rules) {
        const policy=data.rule_policy;
        budget.textContent=mode.value==="lexical"?"不加载向量或生成模型":"仅调用本机 BGE-M3 做检索";
        guide.replaceChildren(el("h2","","规则搜索"),el("strong","",r.name),el("code","",r.revision),
          el("p","",mode.value==="lexical"?"用问题描述中的词定位函数。适合独立函数和静态方法。":"用 BGE-M3 对全仓函数做混合检索，首次建立索引需要时间。"),
          el("h3","","授权范围"),
          el("p","","在断网副本探测最多 "+policy.probes+" 个函数，执行最多 "+policy.executions+" 个规则候选。只填写可信且无敏感信息的样例。"),
          el("p","","仓库测试需要另外批准。"+(planForDelivery?"本仓库有独立验收，需再次确认后执行。":"本次没有独立验收，不能导出已验证交付包。")),
          el("h3","","适用范围"),
          el("p","","R4-25 的 24 道新缺陷中，两个规则组和实验模型组均未通过独立判题。请逐份审核差异，结项评测中可查看全部结果。"));
        return;
      }
      if (native) {
        const plan=planForDelivery;
        guide.replaceChildren(el("h2","","仓库验收"),el("strong","",r.name),el("code","",r.revision),
          el("h3","","公开 "+plan.public+" 项 · 独立 "+plan.independent+" 项"),
          el("code","project-path",plan.suite),
          el("p","",mode.value==="causal_context"?
            "在断网副本中补齐同一文件的模块常量。只采用可从原版追溯的简单声明与有限查表运算。必须复现填写的实际结果，才会进入模型编辑与候选选择。":
            mode.value==="causal_retry"?
            "先由模型编写补丁。修改被拒绝或执行失败后，模型结合反例，从原代码推导的候选中选择，也可以放弃候选并重写。每次选择和实测结果都会记录。":
            mode.value==="causal"?
            "比较失败与正常样例的执行路径。模型选择可疑语句，检查分支、变量来源、异常或参数传递。补丁运行失败后，可再检查一次修复假设。":
            mode.value==="scoped"?
            "每轮以原函数为起点。遇到复杂编辑或格式错误时，提示局部变量和可替换的位置。模型填写代码，每轮最多执行一份补丁。":
            mode.value==="reliable"?
            "每轮以原函数为起点，检查替换语句、表达式和提前返回等不同方案。过滤重复和无效改动，每轮最多执行一份补丁。":
            mode.value==="compose"?
            "描述问题与预期行为。本地模型从 BGE-M3 检索结果中选取一个函数，可同时修改一个关联函数。支持整函数重写、语句增删及跨文件补丁。前两次修改未通过检查时，最后一次可改为只填一个表达式。":
            "只需填写问题与预期行为。BGE-M3 从父提交检索候选函数，本地模型选取并读取一个函数，生成可审核的语句修改。"),
          el("p","",needsExamples()?
            "在断网副本中探测最多 "+active.probes+" 个函数，每轮执行至多一份候选，共 "+active.executions+" 份。请使用可信仓库和无敏感信息的样例。":
            correctionMode()?
            "填写样例即授权在断网副本中探测最多 "+active.probes+" 个函数、执行最多 "+active.executions+" 份候选。留空仅做静态提案。请只使用可信仓库和无敏感信息的样例。":
            "提案不会自动运行仓库代码。"),
          el("p","","请先审核差异，再分别批准公开测试和独立验收。两者都通过后可以下载交付包。"),
          el("p","","公开测试失败可授权再提案一次。新补丁须重新审核。整个过程不会改写当前工作目录。"));
        return;
      }
      guide.replaceChildren(el("h2","","本次快照"), el("strong","",r.name),el("code","",r.revision),
        el("p","","仅索引已提交的 Python 文件，不含工作区改动。"),
        el("h3","","自主模式"),el("p","","提供样例即授权在断网副本中探测最多 "+(active?active.probes:8)+" 个函数、执行最多 "+(active?active.executions:extended?6:4)+" 个候选。模型可修正"+(active?active.edits-1:extended?"两":"一")+"次，也可回退到规则搜索。仅使用可信仓库和无敏感信息的样例。"),
        el("p","","协同模式需要本地 BGE-M3，可同时修改调用方和一个直接依赖。样例留空仅做静态定位和提案。仓库测试需另行批准。原仓库保持不变。"),
        el("h3","","手动模式"),el("p","","先选择函数，再生成补丁。支持四处替换，每轮最多 224 个输出 token。Coder 仅用于自主模式。"));
      if (mode.value==="recover") guide.append(el("h3","","执行反馈纠错"),
        el("p","","公开样例失败时，下一轮会看到失败位置、实际输出和新出现的回归。相同的修改不会重复执行。"),
        el("p","","批准的仓库测试失败后，可再请求一次独立提案。新补丁需要重新批准。"));
      if (["resolve","recover"].includes(mode.value)) guide.append(el("h3","","全仓定位"),
        el("p","","BGE-M3 扫描可索引函数，首次建立缓存可能较慢。仅定位会核对公开样例，不调用生成模型。多个定义无法区分时会停止。"),
        el("p","","JSON 支持独立函数和静态方法。需要实例、类状态或数据文件时，请使用原生复现。"));
      if (mode.value==="statement") guide.append(el("h3","","完整语句修复"),el("p","","按原始语句边界替换。若补丁失败，下一轮会排除已尝试的策略，并参考失败和回归样例。"));
      if (mode.value==="expression") guide.append(el("h3","","表达式修复"),el("p","","可修改条件、返回值、参数、字典值和下标。系统保留其余源码，检查作用域和调用签名，并把拒绝原因或失败样例交给下一轮。"));
      if (mode.value==="guided") guide.append(el("h3","","带约束的表达式填空"),el("p","","系统选定一至两处位置，说明原有条件、值类型和参数限制。模型填写表达式。修改失败时，下一轮会收到具体原因和失败样例。"));
      if (mode.value==="compact") guide.append(el("h3","","表达式填空"),el("p","","系统根据问题和样例选定一至两处位置。模型只填写替换内容。每轮核对作用域、参数和原有调用，失败时反馈错误和样例差异。"));
    }
    mode.onchange=repo.onchange=model.onchange=issue.oninput=update;
    const search=button(data.resolution_policy?"手动选函数":"定位相关函数",()=>{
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
    update();
    const form=box("project-composer",
      box("project-options",box("",label("仓库与提交",repo,"project-repo"),meta),
        box("",label("本地模型",model,"project-model"),budget)),
      label("问题描述",issue,"project-issue"),
      label("自主修复范围",mode,"project-mode"),
      exampleField,help,
      box("project-actions",auto,...(data.resolution_policy?[locate]:[]),search),results);
    if (data.busy) status.textContent="已有任务执行中，请在修复记录中查看。";
    view.append(box("project-layout",form,guide));
    if (previous) {
      status.textContent="请补充能复现差异的输入。再次提交会新建一条记录，旧提案保持原状。";
      requestAnimationFrame(()=>examples.focus());
    }
  }
  function nameOf(id) {
    const r=repositories.get(id);
    return r ? r.name+"  "+r.revision.slice(0,10) : "当前未加载";
  }
  function planInfo(plan) {
    const info=box("project-readout",el("h3","","测试环境"));
    const deps=(plan.dependencies||[]).map(p=>(p.releases?
      Object.keys(p.releases).length+" 个已核验的本地发行包":p.packages.join(", "))+" @ "+p.revision.slice(0,10));
    info.append(el("p","","只读快照，禁用网络。每版独立运行，最多 30 秒。"),
      fold("测试镜像指纹",el("code","",plan.image)),
      el("p","",deps.length?"固定依赖 "+deps.join("、"):"使用镜像内依赖"));
    for (const dep of plan.dependencies||[]) if (dep.releases)
      info.append(fold("本地发行包与摘要",box("project-readout",el("p","",Object.keys(dep.releases).join(" · ")),
        el("code","",dep.revision))));
    if (plan.catalogs) info.append(el("p","","已核对 "+plan.catalogs+" 个翻译文件的来源。"));
    if (plan.generated?.length) info.append(el("p","","装配版本文件 "+plan.generated.join("、")+"（0+offline）"));
    if (plan.entries && Object.keys(plan.entries).length) info.append(el("p","","本地命令 "+Object.keys(plan.entries).join("、")));
    if (plan.fixtures) info.append(el("p","","测试数据文件 "+plan.fixtures+" 个"));
    if (plan.config?.length) info.append(el("p","","配置 "+plan.config.join("、")));
    if (plan.environment) info.append(fold("环境摘要",el("code","",plan.environment)));
    return info;
  }
  function nativeForm() {
    reset(3);
    const pairs=data.native||[], pair=el("select"), suite=el("select");
    const title=el("h2","","用同一组测试复现故障");
    const description=el("p","", "只比较已授权的提交。两版复现使用参考版的测试和数据，代码分别取自两次提交。");
    if (!pairs.length) {view.append(title,el("p","","尚未配置受支持的仓库。")); return;}
    pairs.forEach((item,i)=>{
      const label=nameOf(item.repo)+(item.repo===item.reference?"（只测此版）":" → "+repositories.get(item.reference).revision.slice(0,10));
      pair.add(new Option(label,String(i)));
    });
    const compare=pairs.findIndex(p=>p.reference!==p.repo && !p.problem);
    if (compare>=0) pair.value=String(compare);
    const preview=box("native-preview"), help=el("p","project-meta"),guide=box("project-guide");
    const show=button("预览测试范围",()=>{
      const {repo,reference}=pairs[Number(pair.value)];
      const choice={repo,reference,suite:suite.value};
      load(()=>request({...choice,action:"plan_tests"}),plan=>{
        preview.replaceChildren(el("h3","","待批准的测试"),el("code","",plan.suite),
          el("p","","基准提交"),el("code","",plan.parent_revision));
        if (plan.runs===2) preview.append(el("p","","参考提交"),el("code","",plan.revision));
        const run=button(plan.runs===2?"批准两版断网测试":"批准单版断网测试",()=>{
          action({...choice,action:"reproduce",id:crypto.randomUUID().replaceAll("-",""),binding:plan.binding});
        },"primary");
        run.disabled=data.busy;
        preview.append(el("p","","将运行仓库代码、测试及其配置。只批准可信提交，不生成或应用补丁。"),
          box("project-actions",run,button("取消预览",()=>{clearPreview();show.focus();})));
        guide.replaceChildren(planInfo(plan));
        show.hidden=true;
        requestAnimationFrame(()=>run.focus());
      });
    },"primary");
    function clearPreview() {
      preview.replaceChildren();
      show.hidden=false;
      guide.replaceChildren(el("h2","","复现边界"),
        el("p","","两版必须来自同一授权仓库，基准是参考提交的第一父版本。单版测试只记录当前现象。"),
        el("p","","支持 tests/ 下的嵌套测试与测试类。只读配置和 fixtures、data、resources 里的受支持数据。"),
        el("p","","跳过测试、依赖不足、超时或用例不一致时，结果不能证明修复。"));
    }
    function selectPair() {
      const item=pairs[Number(pair.value)];
      suite.replaceChildren();
      for (const name of item.suites) suite.add(new Option(name==="tests"?"全部 tests/ 测试":name,name));
      if (item.suites.length>1 && item.suites[0]==="tests") suite.selectedIndex=1;
      suite.disabled=!suite.options.length;
      show.disabled=data.busy || suite.disabled;
      help.textContent=item.problem ? (states[item.problem]||"无法配置测试")+"。请补齐提交、测试或依赖后重新加载。" :
        item.repo===item.reference ? "将只运行当前提交，不判断修复效果。" : "将核对两版的测试节点和环境指纹。";
      clearPreview();
    }
    pair.onchange=selectPair;
    suite.onchange=clearPreview;
    selectPair();
    view.append(box("project-layout",box("project-composer native-form",title,description,
      label("基准与参考提交",pair,"native-pair"),label("原生测试范围",suite,"native-suite"),
      help,show,preview),guide));
    if (data.busy) status.textContent="已有任务运行中，请稍后回到此页。";
  }
  function nextStep(j) {
    const step=reasonOf(j), time=j.attempts.at(-1), s=time?.summary;
    if (["testing","accepting","generating","denied"].includes(step)) return null;
    const missing=time?.after?.missing || time?.before?.missing;
    const hints={
      cancelled:"本次授权已结束。未开始的操作不会继续执行。再次运行需创建新任务。",
      static_only:"没有公开样例。补充一组 args、actual 和 expected，确认故障出现在哪个函数。",
      located:"命中公开现象。可以再给一个应保持不变的输入，或另行授权修复。",
      ambiguous:"现有证据无法唯一确定函数。再补一条能区分候选的输入、实际值和期望值，或在问题中注明文件路径或调用函数。",
      not_located:"请核对参数数量、实际返回值或异常名 actual_error。需要实例或类状态时，请走原生复现。",
      no_tests:"请在新的 Git 提交中添加 tests/ 下的测试，再加载该版本。当前提案未经过仓库验证。",
      dependency_missing:"缺少依赖"+(missing?" "+missing:"")+"。请加载包含依赖的固定环境，或用 --test-dependency 指定本地包与提交。",
      missing_data:"请检查已提交的测试数据。数据应在 tests/ 下的 fixtures、data 或 resources 目录内。",
      timed_out:"已达到 30 秒执行上限。先选择单个测试文件复现，不会自动重试。",
      encoder_timeout:"本地编码超时。请检查模型和资源情况，核实运行结果后再提交。",
      encoder_missing:"未检测到本机 BGE-M3。仍可使用关键词定位或原生复现。",
      index_invalid:"模型回执或向量缓存校验失败。请核对固定文件和私有缓存，或选择关键词定位。",
      encoder_unavailable:"无法启动本地编码器。请检查模型文件、容器和缓存目录。",
      environment_missing:"请确认本机 Docker 与指定测试镜像均可用。不会下载依赖。",
      collection_error:"未收集到完整测试。请检查配置、依赖和测试路径。",
      setup_error:"测试初始化或清理失败。请检查测试夹具和依赖。",
      incompatible_environment:"两版配置不一致，或依赖包与项目重名。请核对本地提交。",
      unsupported_config:"请检查 pyproject.toml 的版本文件、命令声明和数据文件大小。",
      unconfirmed:"请先核实容器与回执。系统不会自动重复执行。",
      interrupted:"任务在完成前中断。请核实运行状态，系统不会自动重放。",
      baseline_failed:"已观察到测试失败。请核对是否与报告相同，可继续提供公开样例。",
      reference_failed:"参考版仍有失败。请先核对该版本的依赖、行为和原生测试。",
      reproduced:"基准有失败，参考版同组测试全部通过。这是历史版本对照，不计为 Agent 修复。",
      unreproduced:"基准测试没有失败。请增加能稳定触发原问题的测试。",
      inconclusive:"存在跳过项，或两次执行的测试节点、环境不一致。请核对测试集合。",
      failed:"候选仍有失败。请检查具体失败项，避免直接应用补丁。",
      invalid:"没有生成合格补丁。请核对失败原因和输入约束。",
      passed:"同一组仓库测试已通过。尚未独立判题。",
      verified:"当前补丁通过了已登记的公开和独立检查。交付前请核对基准提交和变更范围。",
      independent_failed:"独立检查发现未通过的用例。已停止交付，保留该候选与两次验收记录。",
      review:"请审核差异与证据。执行仓库测试需要单独批准。"
    };
    const headline=step==="review" ? (j.test_problem || (s?.status==="unverified" ? "static_only" : "review")) : step;
    const note=hints[headline]||"本次结果证据不足，请检查本机执行环境和测试回执。";
    const heading=headline===step ? (j.native ? "复现结论" : "下一步") : states[headline]||"等待核对";
    const block=box("project-next",el("strong","",heading),el("p","",note));
    if (["verified","reproduced","located"].includes(headline) || (headline==="passed" && !j.contract)) block.dataset.kind="confirmed";
    if (s?.status==="public_pass" && !j.checks?.independent) block.append(el("p","","公开样例通过。独立验收尚未执行。"));
    if (s?.status==="unverified" && headline!=="static_only" && !j.checks?.public?.seal) block.append(el("p","","仅静态建议，未验证公开样例。"));
    const controls=box("project-actions");
    if (!j.delivery && (j.resolve || j.locate) && !["cancelled","verified","independent_failed","interrupted","unconfirmed"].includes(step))
      controls.append(button("补充样例",()=>intake(j)));
    controls.append(button("返回记录",()=>refresh(history)));
    block.append(controls);
    return block;
  }
  function timing(j,side) {
    const names={queue:"排队",index:"索引与检索",diagnose:"首轮诊断",reconsider:"复查假设",read:"读取函数",probe:"复现现象",candidate:"执行候选",
      edit:"编辑",correct:"反馈纠错",review:"复核",container:"隔离测试",generate:"模型生成"};
    const seconds=ms=>(ms/1000).toFixed(1)+" 秒";
    const live=j.progress;
    if (live) {
      const panel=box("project-timing",el("strong","",(names[live.stage]||"处理中")+" · "+seconds(live.stage_ms)),
        el("p","project-meta","本次授权已运行 "+seconds(live.elapsed_ms)));
      panel.setAttribute("role","status");
      if (live.stopping) panel.append(el("p","","已请求停止。等待当前操作退出并清理。"));
      else if (live.stoppable===false) panel.append(el("p","","此模式在生成期间无法停止。生成结束后，你可以查看或拒绝提案。"));
      else panel.append(button("停止后续步骤",()=>action({action:"stop",id:j.id,binding:live.reservation}),"danger"),
        el("p","project-meta","正在进行的操作会先结束，后续步骤不再执行。"));
      side.append(panel);
    }
    const entries=j.timeline||[];
    if (!entries.length) return;
    const item=box("project-timing",el("h3","","阶段耗时"));
    for (const row of entries) {
      if (row.waiting_ms) item.append(el("p","project-meta","等待审核 "+seconds(row.waiting_ms)));
      const cache={cold:"建立索引",warm:"复用文档",memory:"复用同一查询"};
      const suffix=cache[row.cache] && !(j.rules_only && j.model==="lexical")?" · "+cache[row.cache]:"";
      item.append(el("strong","",(states[row.outcome]||row.outcome)+" · "+seconds(row.elapsed_ms)+suffix));
      const sums=new Map();
      for (const s of row.stages) sums.set(s.name,(sums.get(s.name)||0)+s.elapsed_ms);
      for (const [name,ms] of sums) {
        item.append(box("project-duration",el("span","",names[name]||name),el("span","",seconds(ms))));
      }
    }
    side.append(item);
  }
  function nativeDetail(j) {
    const last=j.attempts[0], plan=j.plan;
    const panel=box("project-composer",el("h2","","原生复现"), el("code","project-path",j.suite));
    timing(j,panel);
    const note=nextStep(j);
    if (note) panel.append(note);
    for (const [label,key,rev] of [["基准","before",plan.parent_revision],["参考","after",plan.revision]]) {
      if (key==="after" && plan.runs===1) continue;
      const row=last?.[key];
      const counts=row?.status==="completed" ? (row.total-row.failed)+" / "+row.total+" 通过" :
        row ? states[row.status] || "待核实" : j.status==="testing" ? "等待回执" : "未执行";
      const line=box("native-row",el("strong","",label),el("code","",rev.slice(0,12)),el("b","",counts));
      line.dataset.state=!row?"pending":row.status!=="completed"||row.failed?"failed":"passed";
      panel.append(line);
      if (row?.failures?.length) panel.append(el("code","project-path",row.failures.join(" · ")));
      if (row?.kind) panel.append(el("p","project-meta",row.kind));
    }
    if (last?.before?.suite) panel.append(fold("测试节点摘要",box("project-readout",el("code","",last.before.suite),
      ...(last.after?.suite?[el("code","",last.after.suite)]:[]))));
    if (last?.receipt) panel.append(fold("复现回执",el("code","",last.receipt)));
    view.append(box("project-layout",panel,box("project-guide",el("h2","",repositories.get(j.repo).name),planInfo(plan))));
    if (j.status==="testing") timer=setTimeout(()=>refresh(()=>detail(j.id)),1800);
  }
  function resolutionDetails(s) {
    const pt=s.resolution;
    const labels={matched:"现象一致",different_actual:"实际值不符",signature:"参数不符",
      receiver:"需要实例或类",no_trace:"缺少轨迹",no_failure:"未复现",static:"仅静态",
      incompatible:"异常不符",unsupported:"暂不支持"};
    const cache=pt.model===null?"未使用向量缓存":"命中缓存 "+pt.hits+" 个";
    const index=pt.model===null?"":"索引 "+(pt.index_ms/1000).toFixed(1)+" 秒，";
    const details=box("project-probes",el("h3","","函数取证"),
      el("p","",pt.functions+" 个函数 · "+cache+" · 复现现象 "+pt.matched+" 个"),
      el("p","project-meta",index+"排序 "+pt.ranking_ms+
        " 毫秒，探测 "+(pt.probe_ms/1000).toFixed(1)+" 秒"));
    for (const item of pt.candidates) {
      const row=box("project-probe",el("code","",item.symbol+"   "+item.path+" L"+item.start),
        el("strong","",item.selected?"已选择":labels[item.result]||"待核对"));
      if (item.selected || item.result==="matched") row.dataset.hit="yes";
      details.append(row);
    }
    if (pt.unseen_peers) details.append(el("p","","预算内未检查的同名定义还有 "+pt.unseen_peers+" 个。"));
    if (pt.reason==="caller") details.append(el("p","","依据问题中提到的调用函数和调用关系选定位置。"));
    if (pt.reason==="qualified") details.append(el("p","","依据问题中的限定名或路径选定位置。"));
    return details;
  }
  function history() {
    reset(1);
    if (!data.jobs?.length) view.append(el("p","","还没有仓库修复记录。"));
    for (const j of data.jobs||[]) {
      const row=button("",()=>detail(j.id),"project-row");
      row.append(box("",el("strong","",j.citation.symbol),el("p","",j.issue)),
        el("code","",repositories.get(j.repo).name+" · "+modelName(j.model)),el("span","",stateName(j)));
      view.append(row);
    }
    if (data.busy) timer=setTimeout(()=>refresh(history),2500);
  }
  function checks(j,bundle,side) {
    const panel=box("project-checks",el("h3","","验收范围"));
    if (!bundle) {
      panel.append(el("p","error","配置已变化，请重新加载原验收配置并核对摘要。"));
    } else {
      panel.append(el("code","project-path",bundle.suite),el("p","","pytest "+bundle.pytest+" · 公开 "+bundle.public+" 项 · 独立 "+bundle.independent+" 项"));
      for (const [key,title] of [["public","公开测试"],["independent","独立验收"]]) {
        const entry=j.checks?.[key];
        const score=r=>r?.status==="completed"?(r.total-r.failed)+" / "+r.total:"—";
        const done=Boolean(entry?.seal);
        const label=done ? "原版 "+score(entry.before)+" → 候选 "+score(entry.after) :
          entry ? (["accepting","testing"].includes(j.status)?"执行中":"未得到完整回执") : "尚未执行";
        const item=box("project-check",el("strong","",title),el("span","",label));
        item.dataset.result=done ? (entry.after.failed?"failed":"passed") : "pending";
        panel.append(item);
        if (done) panel.append(fold(title+"回执",el("code","",entry.seal)));
      }
    }
    panel.append(fold("验收配置摘要",el("code","",j.contract)));
    side.append(panel);
  }
  function detail(id) {
    reset(1);
    const j=data.jobs.find(item=>item.id===id);
    if (!j) return history();
    const repo=repositories.get(j.repo), cite=j.citation;
    const badge=el("strong","project-state",stateName(j));
    badge.dataset.kind=(["verified","reproduced","located"].includes(j.status) || (j.status==="passed"&&!j.contract))?"confirmed":"pending";
    const header=box("heading",button("‹ 修复记录",()=>refresh(history)),badge);
    if (j.native) {
      view.append(header);
      return nativeDetail(j);
    }
    const left=box("project-composer",el("h2","",cite.symbol),el("p","",j.issue),
      el("code","project-path",cite.path?cite.path+" · L"+cite.start+"–"+cite.end:"尚未锁定函数"));
    const right=box("project-guide",el("h2","",modelName(j.model)),el("strong","",repo.name),
      el("code","",j.revision),el("h3","",j.locate?"仅定位记录":j.rules_only?"规则搜索记录":j.reliable?(j.module_context?"模块常量与反例纠错 · 第 ":j.retry?"反例纠错与候选选择 · 第 ":j.causal?"根因分析与修复 · 第 ":j.scoped?"作用域提示纠错 · 第 ":"模型自主纠错 · 第 ")+j.round+" 份提案":j.atomic?"多处协同编辑 · 第 "+j.round+" 份提案":j.delivery?"原生修复 · 第 "+j.round+" 份提案":j.recover?"执行反馈修复 · 第 "+j.round+" 份提案":j.guided?"带约束的填空修复记录":j.compact?"表达式填空修复记录":j.expression?"表达式修复记录":j.statement?"完整语句修复记录":j.extended?"长补丁修复记录":j.auto?"自主修复记录":"第 "+j.round+" 轮"));
    const config=data.contracts?.[j.repo];
    const bundle=j.contract && config?.binding===j.contract ? config : null;
    timing(j,j.progress?left:right);
    if (j.contract) checks(j,bundle,right);
    const note=nextStep(j);
    if (note) left.prepend(note);
    if (j.parent) right.append(el("p","","本提案依据上次获批测试的失败生成。上次的批准已失效。"),
      fold("上一份提案编号",el("code","",j.parent)));
    if (j.successor) right.append(el("p","","旧提案已停用。请查看新提案并核对变更。"),
      fold("新提案编号",el("code","",j.successor)));
    if (j.locate) right.append(el("p","","只做定位，没有调用生成模型或更改仓库。"));
    view.append(header,box("project-layout",left,right));
    j.attempts.forEach((a,i)=>{
      const part=box("project-attempt");
      if (j.delivery && !a.receipt) {
        part.append(el("p","","未形成完整提案。没有可供批准的修改。"));
        left.append(part);
        return;
      }
      if (a.summary?.resolution) part.append(resolutionDetails(a.summary));
      if (j.locate) {
        part.append(fold("定位回执",el("code","",a.receipt)));
        left.append(part);
        return;
      }
      right.append(el("p","",(j.auto?"":"第 "+(i+1)+" 轮 · ")+"MCP "+a.calls+" 次 · "+a.tokens+" token · "+(a.elapsed_ms/1000).toFixed(1)+" 秒"));
      if (a.summary) {
        const s=a.summary;
        part.append(el("h3","",s.manual?"人工选择与编辑":"自主定位 · "+s.probes+" 个函数 · "+s.turns+" 轮推理"));
        if (s.correction) {
          const outcomes={corrected_public:"反馈纠错后通过公开样例",first_pass:"首次执行通过公开样例",
            rules_public:"规则回退通过公开样例",no_progress:"多次尝试没有进展",budget_exhausted:"已用完候选预算",
            unsupported:"没有可编辑的位置",unverified:"等待实际测试"};
          const label=outcomes[s.correction.outcome];
          if (label) part.append(el("strong","",label));
          s.correction.records.forEach((r,num)=>{
            part.append(el("p","","第 "+(num+1)+" 次执行 · 编辑轮次 "+r.round+" · 通过 "+r.passing.length+
              " 项，失败 "+r.broken.length+" 项，新增回归 "+r.regressed.length+" 项"));
          });
        }
        if (s.decision) {
          const d=s.decision, c=d.counts;
          if (j.module_context && d.constants) {
            const where=d.constants.lines;
            part.append(el("p","project-meta",where.length?"复用原版模块常量 "+where.length+" 处 · 原文件 "+where.map(n=>"L"+n).join("、"):
              "未补入模块常量，按原函数执行。"));
          }
          if (j.retry) {
            part.append(el("p","",d.policy+" · 选择请求 "+c.diagnostics+" 次 · 编辑 "+c.edits+" 次"));
            part.append(el("p","project-meta","已执行 / 已提出 · 自由编写 "+c.model_executions+"/"+c.written+
              " · 模型选取规则候选 "+c.rule_executions+"/"+(c.edits-c.written)));
          } else part.append(el("p","",(d.request_planner||d.policy)+" · 诊断 "+c.diagnostics+" 次 · 编辑 "+c.edits+
            " 次 · 模型补丁执行 "+c.model_executions+" 次 · 规则补丁执行 "+c.rule_executions+" 次"));
          if (j.scoped && Array.isArray(d.scope_hints)) {
            part.append(el("p","project-meta","调整提示的请求 "+d.scope_hints.filter(Boolean).length+
              "/"+c.edits+" 次。简单编辑沿用原提示，回复异常或复杂纠错时再调整可选位置和变量提示。"));
          }
          if (j.reliable && c.edits>0) {
            if (c.diagnostics && !j.causal) part.append(el("p","","未提供公开样例，此次只做静态校验。"));
            else {
              const executed=c.model_executions+(j.retry?c.rule_executions:0);
              part.append(el("p","","编辑执行率 "+(100*executed/c.edits).toFixed(1)+
                "%（"+executed+"/"+c.edits+"）。每次编辑最多计一次，结果不符也计入已执行。"));
            }
          }
          if (d.status==="unverified") part.append(el("strong","","未提供复现样例，仅有静态提案。"));
          if (d.origin) part.append(el("p","","候选来源 · "+(d.method==="selected"?"模型选取规则候选":d.origin==="model"?"模型编辑":d.origin==="operator"?"人工编辑":j.rules_only?"规则搜索":"规则回退")));
        }
        for (const site of s.anchors||[]) {
          const [start,col,end,stop]=site.position;
          part.append(el("code","project-path",site.at+" · "+(roles[site.role]||site.role)+" · "+site.scope+
            " · L"+start+":"+col+"–L"+end+":"+stop+"（UTF-8 字节列，起点为 0）"));
        }
        if (j.linked) {
          if (!s.resolution && !s.manual && Number.isInteger(s.semantic)) part.append(el("p","","BGE-M3 重排 "+s.semantic+" 个函数"));
          if (s.alias_grounded) part.append(el("p","","已向模型说明调用方使用的导入别名。"));
          for (const [key,site] of Object.entries(j.sites||{})) {
            part.append(el("code","project-path",[key,site.symbol,site.path].filter(Boolean).join(" · ")+" L"+site.start+"–"+site.end));
          }
          for (const frame of s.exceptions||[]) {
            part.append(el("p","",frame.error+" · "+frame.depth+" 层调用 · "+frame.types.join("、")));
          }
        }
        const tools={compare_paths:"比较执行路径",inspect_callee:"检查调用关系",inspect_exception:"检查异常栈",inspect_branch:"检查分支"};
        if (s.tool) part.append(el("p","",tools[s.tool]+
          (s.lines.length?" · 可疑行 "+s.lines.join("、"):" · 仅静态检查")));
        let editNumber=0, priorDiagnosis;
        function describeAnchor(id) {
          if (!j.causal) return id;
          const [tag,offset]=id.split(":");
          const site=j.sites?.[tag];
          const line=site?.start+Number(offset)-1;
          return site && line>=site.start && line<=site.end?id+"（"+site.path+" L"+line+"）":id;
        }
        for (const step of s.steps||[]) {
          const anchors=step.anchors.length?step.anchors.map(describeAnchor).join(" + "):"未选定位置";
          if (j.causal && step.evidence) {
            const tools={branch:"分支路径",data:"变量来源",exception:"异常位置",contract:"参数与调用约定"};
            const faults={boundary:"边界条件",computation:"计算逻辑",state:"状态更新",exception:"异常处理",
              default:"默认值",iteration:"迭代行为",propagation:"参数传递",format:"输出格式",guard:"提前退出",unresolved:"待核实"};
            const labels={true:"条件成立",false:"条件不成立",body:"进入循环",exhausted:"循环耗尽",error:"异常跳转",
              next:"顺序执行",return:"返回",caught:"捕获异常",miss:"未匹配",exit:"退出",continue:"下一次迭代",
              try:"进入保护块",raise:"抛出异常",enter:"进入上下文",break:"跳出循环",resume:"恢复执行",case:"匹配",match:"命中"};
            const record=el("div","project-edit-step");
            record.dataset.result="analysis";
            record.append(el("strong","",(step.stage==="diagnose"?"初步诊断":"复查假设")+" · "+anchors+" · "+faults[step.fault]));
            const e=step.evidence;
            const facts=[tools[step.tool],"经过这里的样例中，失败 "+e.failed+" 组，正常 "+e.stable+" 组"];
            const goals={number:"数值",text:"文本",true:"True",false:"False",none:"None",exception:"抛出异常",
              empty_sequence:"空序列",nonempty_sequence:"非空序列",mapping:"映射"};
            if (goals[step.goal]) facts.push("首个失败样例期望"+goals[step.goal]);
            if (step.result==="fallback") facts.push("诊断未采纳，按公开证据排序选择位置");
            if (priorDiagnosis && step.result!=="fallback" && priorDiagnosis.result!=="fallback") {
              const moves=[];
              if (priorDiagnosis.anchors[0]!==step.anchors[0]) moves.push("位置");
              if (priorDiagnosis.fault!==step.fault) moves.push("假设类别");
              if (priorDiagnosis.tool!==step.tool) moves.push("检查方法");
              facts.push(moves.length?"重新选择"+moves.join("、"):"复查同一位置与假设类别");
            }
            priorDiagnosis=step;
            for (const [name,n] of Object.entries(e.edges)) facts.push((labels[name]||name)+" "+n+" 组");
            for (const name of e.unseen||[]) facts.push("尚未观察到"+(labels[name]||name));
            for (const [id,when] of e.controls||[]) facts.push("受 "+id+" 控制（"+(labels[when]||when)+"）");
            if (e.repeated) facts.push("失败路径多次到达此处");
            if (e.calls?.length) facts.push("调用进入 "+e.calls.join("、"));
            if (e.uses?.length) facts.push("可能影响 "+e.uses.join("、"));
            if (e.omitted) facts.push("递归调用有 "+e.omitted+" 个参数可能使用默认值");
            if (e.definitions.length) facts.push("可能来自 "+e.definitions.join("、"));
            if (e.origins) facts.push(e.origins+" 组最终异常源于此处");
            if (e.signals.includes("recursive")) facts.push("存在递归调用");
            if (e.signals.includes("short_circuit")) facts.push("可能短路求值");
            if (e.signals.includes("default_none")) facts.push("参数默认值为 None");
            if (step.error) facts.push(errors[step.error]||step.error);
            facts.push(step.tokens+" token",(step.elapsed_ms/1000).toFixed(1)+" 秒");
            record.append(el("p","",facts.join(" · ")));
            part.append(record);
            continue;
          }
          editNumber++;
          const outcome=step.executed?(step.error?"已执行":"公开样例通过"):(step.error?"未执行":"仅静态校验");
          const record=el("div","project-edit-step");
          record.dataset.result=!step.executed?"static":step.error?"failed":"passed";
          record.append(el("strong","","编辑 "+(j.causal?editNumber:step.round)+" · "+anchors+" · "+outcome));
          const details=[];
          const revision=s.revisions?.[step.round-1];
          if (step.alternatives) details.push("候选 "+step.alternatives+" 份，排除 "+step.rejections.length+" 份");
          if (step.repaired) details.push("修正 "+step.repaired+" 个样例");
          if (step.layer) details.push(({execution:"断网样例执行",response:"模型输出",scope:"修改范围",syntax:"语法与编译",policy:"行为约束",review:"待审核"})[step.layer]||step.layer);
          if (step.operations) details.push(step.operations.map(op=>({before:"在前面插入",after:"在后面插入",rewrite:"重写函数",replace:"替换语句",delete:"删除语句",header:"修改分支或循环条件"})[op]||op).join("、"));
          if (step.route) {
            const r=step.route;
            const effects={all:"全部修好",partial:"部分修好",none:"未修好",regression:"新增失败"};
            details.push("对比 "+r.offered+" 项候选",r.choice==="write"?
              (r.error?"选择无效，转为模型重写":"放弃候选，模型重写"):"选择 "+r.choice);
            if (r.prediction) details.push("预判"+effects[r.prediction]);
            if (r.outcome) details.push("实测"+effects[r.outcome]);
          }
          if (step.intervention) {
            const actions={boundary:"调整比较边界",forward:"补传参数",prefix:"检查前缀长度",default:"区分默认值和空值",
              missing:"处理缺少的输入",exception:"区分异常类型",validation:"检查输入类型",arithmetic:"调整算术运算",
              item:"使用当前迭代项",terminate:"终止迭代",empty:"处理空输入",lookup:"避免读取时插入键",shape:"调整结果类型",
              count:"检查计数范围",zero:"检查分母",spacing:"调整分隔符间距",unformatted:"保留原始文本",eof:"处理输入结束"};
            details.push(actions[step.intervention]||"代码变换");
            if (step.reached) details.push("原路径经过此处的失败样例 "+step.reached.failed+" 个，正常样例 "+step.reached.stable+" 个");
          }
          if (step.format) details.push(({option:"模型选取规则候选",fix:j.causal?"模型首选修改":"模型替换语句",other:"模型备选修改",operand:"模型修改单个变量的用法",revision:"模型改写表达式",focus:"模型填入单个表达式",choice:"模型从限定条件中选择",guard:"模型补全保护条件和返回值",predicate:"模型补全分支条件"})[step.format]||"结构化编辑");
          if (step.error && revision && roles[revision.strategy]) details.push(roles[revision.strategy]);
          if (j.causal) {
            const link={same:"修改诊断位置",caller:"修改调用方",callee:"修改被调用函数",definition:"修改上游定义",consumer:"修改下游用法",control:"调整控制条件",body:"调整受控语句",elsewhere:"改试另一个位置"};
            if (link[step.relationship]) details.push(link[step.relationship]);
            if (step.witnesses) {
              const states={fixed:"已修好",broken:"新增失败",still:"仍失败",stable:"保持通过"};
              details.push("公开样例与原版相比　"+step.witnesses.map((v,i)=>(i+1)+" "+states[v]).join("、"));
            }
            details.push(step.tokens+" token",(step.elapsed_ms/1000).toFixed(1)+" 秒");
          }
          if (step.normalized) details.push(j.causal?"已核对语句范围":j.reliable?"已修正输出格式或语法":"已规范化表达式");
          if (step.error) details.push(errors[step.error]||step.error);
          if (step.repeated) details.push("重复失败");
          if (step.failed) details.push("失败 "+step.failed+" 项，新增失败 "+step.regressed+" 项");
          const hint=corrections[step.error];
          if (hint) details.push(hint);
          if (details.length) record.append(el("p","",details.join(" · ")));
          if (step.rejections?.length) {
            const removed=[...new Set(step.rejections)].map(key=>errors[key]||key);
            record.append(fold("查看排除原因",el("p","",removed.join("、"))));
          }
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
      if (a.error && !["ambiguous","not_located"].includes(a.error)) part.append(el("p","error",(errors[a.error]||"未通过校验")+" · "+a.error));
      if (a.diff) part.append(diff(a.diff,false));
      if (a.before && a.after && Number.isInteger(a.before.total) && Number.isInteger(a.after.total)) {
        const score=t=>(t.total-t.failed)+"/"+t.total;
        part.append(el("strong","","原版 "+score(a.before)+" → 候选 "+score(a.after)+" · 跳过 "+a.after.skipped));
        if (a.after.detail || a.before.detail) part.append(fold("测试反馈",el("pre","source",a.after.detail||a.before.detail)));
      }
      if (a.native_receipt) part.append(fold("仓库测试回执摘要",el("code","",a.native_receipt)));
      part.append(fold(a.summary?.manual?"人工编辑摘要":"模型回执摘要",el("code","",a.receipt)));
      left.append(i===j.attempts.length-1 ? part : fold("上一轮",part));
    });
    const command=(title,op,cls="primary")=>{
      const b=button(title,()=>action({action:op,id,binding:j.binding,
        ...(op==="revise"?{proposal:crypto.randomUUID().replaceAll("-","")}:{})}),cls);
      b.disabled=data.busy;
      return b;
    };
    const last=j.attempts.at(-1);
    if (["generating","testing","accepting"].includes(j.status)) {
      right.append(el("p","","可以离开此页，稍后从修复记录查看。"));
      timer=setTimeout(()=>refresh(()=>detail(id)),2200);
    } else if (j.status==="review") {
      if (j.contract) {
        if (bundle) right.append(el("p","","先对原版和提案运行公开部分。独立检查需另行批准。"),command("批准公开测试","test"));
      } else if (j.resolve ? !j.test_problem && j.native_binding : repo.tests) {
        right.append(el("p","","将分别执行原版与候选的 tests/ 测试。只批准你信任的代码。"),command("批准断网测试","test"));
      } else right.append(el("p","","仓库测试暂不可用，仅可导出未验证的提案。"));
    } else if (j.status==="passed" && bundle) {
      right.append(el("p","","补丁已封存。将在新容器中运行原版和候选的保留测试。"),
        command("批准独立验收","accept"));
    } else if (j.recover && j.status==="failed" && j.round===1 && last?.native_receipt && (!j.contract || bundle)) {
      const budget=j.module_context?data.context_policy:j.retry?data.retry_policy:j.causal?data.causal_policy:j.scoped?data.scoped_policy:j.reliable?data.reliable_policy:null;
      const limit=budget?budget.diagnostics+budget.edits:4;
      right.append(el("p","","可再生成一份提案，最多向本地模型发出 "+limit+" 次请求。新差异需要重新批准，系统不会自行重跑测试。"),
        command("根据仓库失败重新提案","revise"));
    } else if (j.recover && j.round===2 && j.status==="failed") {
      right.append(el("p","","本次修正仍未通过，已停止。请核对失败用例。"));
    } else if (!j.auto&&["invalid","failed"].includes(j.status)&&j.round===1) {
      right.append(command("根据反馈再改一次","correct"));
    } else if (["unconfirmed","interrupted"].includes(j.status)) {
      right.append(el("p","","请核对本机模型、测试依赖和容器状态。系统不会自动重放。"));
    }
    if (["review","invalid","failed"].includes(j.status)) right.append(command("拒绝并结束","reject","danger"));
    if (j.status==="verified" && bundle) {
      const receipt=el("div","project-export");
      right.append(button("下载交付包",()=>{
        load(()=>request({action:"bundle",id,binding:j.binding}),value=>{
          if (!/^[0-9a-f]{64}$/.test(value.digest) || !value.package) throw Error();
          receipt.replaceChildren(el("p","","复验时请核对下方交付包摘要，并将它传给 --expected。"),
            el("code","project-path",value.digest));
          const link=el("a");
          link.download="aetheros-"+j.id+".delivery.json";
          link.href=URL.createObjectURL(new Blob([JSON.stringify(value,null,2)+"\n"],{type:"application/json"}));
          link.click();
          setTimeout(()=>URL.revokeObjectURL(link.href),10000);
        });
      },"primary"),receipt);
    }
    if ((!j.contract && (j.status==="passed" || (j.status==="review"&&(j.resolve ? j.test_problem : !repo.tests)))) ||
        (j.status==="verified" && bundle)) {
      right.append(button(["verified","passed"].includes(j.status)?"下载补丁":"下载未验证提案",()=>{
        const a=el("a");
        a.download="aetheros-"+j.id+".patch";
        a.href=URL.createObjectURL(new Blob([last.diff],{type:"text/plain;charset=utf-8"}));
        a.click();
        setTimeout(()=>URL.revokeObjectURL(a.href),10000);
      },"primary"));
    }
    if (j.binding) right.append(fold(j.locate?"定位绑定摘要":"提案绑定摘要",el("code","",j.binding)));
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
      const verdict={passed:"独立验收通过",regression_failed:"独立回归失败",
        public_failed:"公开样例失败",invalid:"提案无效"};
      rows.slice(0,10).forEach((r,i)=>{
        const pair=[r,rows[i+10]].map(item=>models[item.arm]+" · "+(verdict[item.status]||item.status)+" · "+item.total_tokens+" token");
        view.append(fold(r.case+"  "+r.selected,el("p","",pair.join(" ｜ "))));
      });
    });
  }
  tabs.append(button("创建任务",()=>refresh(intake)),button("修复记录",()=>refresh(history)),button("双模型评测",scores));
  if (data.native?.length) tabs.append(button("原生复现",()=>refresh(nativeForm)));
  if (editing && data.reliable_policy) {
    const position=tabs.children.length;
    function assessment(extra,restoreFocus=false) {
      reset(position);
      const pending=el("p","","正在复算封存记录…");
      if (confirmation && data.scoped_policy) {
        const group=el("select");
        group.add(new Option("首批盲测 · R5-01 与 R5-02.1","primary"));
        group.add(new Option("补充盲测 · R5-02.1 与 R5-02.2","extra"));
        group.value=extra?"extra":"primary";
        group.onchange=()=>assessment(group.value==="extra",true);
        view.append(label("选择评测批次",group,"project-edit-group"));
        if (restoreFocus) group.focus();
      }
      view.append(pending);
      load(extra?confirmation:editing,({summary,rows,located,adapted_requests})=>{
        const versions=extra?{reliable:"R5-02.1",scoped:"R5-02.2"}:{baseline:"R5-01",reliable:"R5-02.1"};
        const [previous,current]=Object.keys(versions);
        const labels={passed:"独立通过",hidden_failed:"保留未过",failed:"结果不符",wrong_location:"定位偏差",
          rejected:"末轮被拒",no_location:"未定位",inconclusive:"无法确认"};
        const checks={passed:"通过",failed:"未通过",no_submission:"无提案",unsupported_snapshot:"仓库快照不兼容",
          unreproduced:"原版未复现",reference_failed:"上游修复未通过",no_changed_tests:"无可选测试",
          dependency_missing:"缺少依赖",collection_error:"测试收集失败",invalid_receipt:"回执未确认",inconclusive:"无法确认"};
        view.append(el("h2","",extra?"R5-02 · 补充盲测":"R5-02 · 新缺陷盲测"),
          el("p","project-meta","本地 Qwen3 8B · "+rows.length+" 道历史缺陷 · "+located+" 道命中目标函数。两版共用定位，每题各有三次编辑机会。"));
        for (const [name,version] of Object.entries(versions)) {
          const s=summary[name], rate=s.requests?(s.executions/s.requests*100).toFixed(2)+"%":"无请求";
          view.append(box("project-score",
            box("",el("strong","",version+" · 编辑执行率"),
              el("p","",s.executions+" 次执行 / "+s.requests+" 次请求 · 至少执行 "+s.coverage+"/"+s.tasks+" 题"),
              el("small","project-meta",s.tokens+" token · 模型累计 "+(s.model_ms/1000).toFixed(1)+" 秒")),
            el("b","",rate),el("span","","公开通过 "+s.public+"/"+s.tasks+" 题，独立通过 "+s.independent+"/"+s.tasks+" 题")));
        }
        const s=summary[current];
        if (extra) view.append(el("p","project-meta","补充组在首批公布后单独设计。新版按需调整了 "+adapted_requests+" 次请求，所有指标均只使用本批数据。"));
        view.append(el("p","project-meta","执行率目标为 60%。结果不符但取得完整观测仍计为执行。独立通过还要求入口正确且全部保留输入通过。"),
          el("h3","","新版纠错结果"),
          el("p","","首轮未执行、后续成功执行 "+s.executed_after_rejection+" 题。执行失败后改到公开通过 "+s.corrected_after_execution+" 题。"),
          el("p","","上游变更测试单列，"+versions[previous]+" 通过 "+summary[previous].upstream+" 题，"+versions[current]+" 通过 "+s.upstream+" 题。未复现、跳过或缺少依赖均未计入。"),
          ...rows.filter(row=>row.diagnosis && row.arms[current].status==="passed")
            .map(row=>el("p","project-alert",row.id+" · "+row.diagnosis)),
          el("h3","","逐题回看"));
        const filter=el("select"), tally=el("p","project-meta");
        tally.setAttribute("role","status");
        const groups=[
          ["all","全部",()=>true],
          ["new","仅新版独立通过",(r,b)=>r.status==="passed" && b.status!=="passed"],
          ["lost","仅旧版独立通过",(r,b)=>r.status!=="passed" && b.status==="passed"],
          ["failed","新版未独立通过",r=>r.status!=="passed"],
          ["retry","新版多轮纠错",r=>r.requests>1],
          ["miss","定位偏差或缺失",r=>["no_location","wrong_location"].includes(r.status)]
        ];
        view.append(label("按新版结果筛选",filter,"project-edit-filter"),tally);
        const reviews=[];
        for (const row of rows) {
          const title=row.id+" · "+row.repo+" · "+(labels[row.arms[current].status]||"未通过");
          const body=box("project-readout",el("code","project-path",row.symbol));
          for (const [name,version] of Object.entries(versions)) {
            const arm=row.arms[name];
            const steps=arm.errors.map(code=>code?(errors[code]||code):"公开通过").join(" → ");
            body.append(el("p","",version+" · "+(labels[arm.status]||"未通过")+" · 上游测试"+(checks[arm.upstream]||"未确认")),
              el("p","project-meta",arm.requests?arm.executions+"/"+arm.requests+" 次执行 · "+steps:"未发出模型请求"));
          }
          if (row.diagnosis) body.append(el("p","project-meta",row.diagnosis));
          const article=fold(title,body);
          reviews.push({article,arms:row.arms});
          view.append(article);
        }
        const matches=new Map();
        for (const [value,caption,test] of groups) {
          const list=new Set(reviews.filter(({arms})=>test(arms[current],arms[previous])));
          matches.set(value,list);
          filter.add(new Option(caption+" · "+list.size+" 题",value));
        }
        filter.onchange=()=>{
          const selected=matches.get(filter.value);
          for (const review of reviews) review.article.hidden=!selected.has(review);
          tally.textContent="显示 "+selected.size+"/"+rows.length+" 题。上方指标始终按全部题目计算。";
        };
        filter.onchange();
      }).finally(()=>pending.remove());
    }
    tabs.append(button("纠错评测",()=>assessment(false)));
  }
  if (causal && data.causal_policy) {
    const position=tabs.children.length;
    tabs.append(button("根因评测",()=>{
      reset(position);
      const pending=el("p","","正在复核独立任务、两轮回归和模型调用记录…");
      view.append(pending);
      load(causal,mount=>mount(view)).finally(()=>pending.remove());
    }));
  }
  if (evidence) {
    const position=tabs.children.length;
    tabs.append(button("结项评测",()=>{
      reset(position);
      const pending=el("p","","正在复核归档…");
      view.append(pending);
      load(evidence,mount=>mount(view)).finally(()=>pending.remove());
    }));
  }
  intake();
}
