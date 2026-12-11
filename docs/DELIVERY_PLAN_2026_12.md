# AetherOS 近期研发与交付规划

更新日期：2026-12-11（Asia/Shanghai）。

状态：规划已更新；Phase 1.7 及以后尚未实现或验收。本次不改变运行时 gitlink，不调用付费模型，不改写既有运行证据。

## 1. 项目定位与本轮目标

**AetherOS 是基于 Hermes 的 Agent 执行控制平台，近期以受控的软件工程工作流作为第一个完整应用。**

第一版需要完成的用户任务：

1. 用户提交固定仓库中的 Issue，系统解析身份和允许的任务范围。
2. 系统取得确定版本的 Issue 与代码上下文，交给真实模型生成结构化修改提案。
3. 用户查看准确 diff 并独立批准修改；现有 Hermes workspace worker 执行该动作。
4. 用户独立批准固定测试配置，系统在真实 Docker 中运行不可由模型篡改的测试。
5. 在明确预算内，模型最多根据开发测试反馈再提一次修复；变更后的动作重新审批。
6. 测试通过后，用户独立审批准确交付内容，系统创建新分支和 draft PR。
7. 用户能查看全部结果、失败、费用与等待状态；不确定的外部结果保留 UNKNOWN。

长期 Personal Super Agent 愿景保留，包含 Memory、Skills、Multi-Agent、Always-on 和受控 Harness/Playbook 优化。近期版本以这一个可演示、可评测的应用场景为交付边界，不把所有长期中心做完作为前提。

## 2. 真实基线

基线为 [99f015d / Phase 1.6](https://github.com/volcano-code/AetherOS/commit/99f015db1c4123467de9ba28ce1df65f1f27f0f6)，开发 [PR #17](https://github.com/volcano-code/AetherOS/pull/17) 为 draft、未合并。

| 项目 | 已有证据 | 不能由此推出的结论 |
| --- | --- | --- |
| 审批与执行 | 精确动作审批、一次性 permit、Ledger、UNKNOWN、worker lease/fence | 任意工具都受控、任意第三方 API exactly-once |
| 编辑与测试 | 真实 Hermes registry worker、允许文件的有界编辑、独立 Docker unittest | 模型已经会理解 Issue 并自主修复 |
| GitHub | Issue 来源绑定、历史真实产品 draft PR #15、独立只读确认 | 历史修复是模型生成、所有历史验收均成功 |
| 身份与能力 | 审批 UI/API、owner 隔离、持久 grant/pin/revoke/migration | 已有任务入口、SSO 或完整多租户生产部署 |
| 测试 | 697 个确定性契约；独立的 Hermes、Docker、Chromium、HTTPS 探针 | 697 个 Agent 任务成功，或已有模型成功率 |
| 模型与 RSI | AIAgent adapter、模型路由名单、Harness/Playbook 合同 | 已通过真实 provider 提案链、独立评测或自优化实验 |

可追溯材料：[Phase 1.6 范围](PHASE_1_6_DURABLE_CAPABILITY_ADMISSION.md)、[CI 原始证据索引](evidence/phase1-6-ci-evidence-2026-12-08.json)、[历史交付结果](PHASE_1_4_1_ISSUE_LINKED_DELIVERY.md#actual-run-evidence)、[技术覆盖表](TECHNOLOGY_COVERAGE.md)。

当前技术基线是 Python、Hermes、SQLite、原生 ASGI 与可选 Uvicorn、HTML/CSS/JavaScript、Linux Docker、GitHub API/Actions。FastAPI、LangGraph、向量数据库、Java/Spring 和模型训练栈不是当前已接入技术。

## 3. Hermes 选型与更新

继续保留 Hermes 为唯一运行时，AetherOS 负责跨任务状态、审批、执行治理和评测。当前上游 pin 为 f7e2898aaefc8f967dbf7345e3999a65672fe60e；它的提交时间为 2026-11-18。

本次查证到官方 v1.0.0 于 12 月 8 日发布；最新稳定发行接口返回 v1.0.2，GitHub published_at 为 2026-12-11T08:05:57Z，发行说明中的日期写作 December 10。这里区分发布时间与说明日期，不使用搜索抓取时间替代。

v1.0.2 的候选 commit 是 750c82d8c6ea29fe0d431cd71d4baef86692eb64。它只是兼容评估候选。上游仍在更新，不能据此认定本项目已经接入其 MCP、子 Agent、缓存或产品界面能力；静态 API 存在也不能替代运行验收。

精确 tag 身份、官方来源、升级门槛及云验收边界见 [ADR 0006](adr/0006-evidence-led-runtime-evolution.md)。保留现有 [upstream-sync 政策](HERMES_INTEGRATION.md#update-policy)，不例行追随 main/latest/canary。升级需要独立变更和回归证据，不能自动开放新工具或后台恢复路径。

## 4. 阶段顺序和完成条件

### Phase 1.7a：完整模型进程准入与版本评估

目的：把“已有窄 registry 探针”扩展为“可验证的真实模型提案进程”，并决定是否升级 Hermes。

工作范围：

- 比较当前 pin 和候选版本的 AIAgent 初始化、返回协议、close、import、plugin/config 发现与默认后台行为。
- 明确隔离运行目录、独立 runtime home、最小环境变量、必要 provider 凭据、允许的模型与实际 endpoint。
- 为模型进程建立自己的执行和网络边界。既有 Docker 测试沙箱仅用于测试，不自动覆盖模型进程。
- 为输入上下文、输出、标准错误流、墙钟时间、provider 调用数与 token 设置明确预算；核实辅助调用和退出后行为。
- 保留空 model-visible toolsets；审计并排除未准入的插件、Skills、MCP、memory、cron、delegation 等路径。空工具列表不是沙箱。
- 准备离线契约和真实 provider smoke；真实调用只在已授权、已配置凭据与额度的环境执行。

验收产物：

- 精确版本兼容报告、必要的 upstream 检查、依赖与许可证变化记录。
- 真实 AIAgent 启动/请求/关闭记录，包含运行时、provider/model、路由、预算和失败状态。
- 所有现有相关回归通过；若升级，完整既有 CI 与运行时门槛重新验证。
- 明确的“保留旧 pin / 提升候选 / 存在阻塞”结论。未取得真实 provider 权限或额度时，保留 blocked，不能用模拟结果标记本阶段全部完成。

时间盒只约束调查投入，不降低准入门槛。若候选变化较大而旧 pin 满足要求，先用旧 pin 交付受限提案；若两个版本都不能满足要求，记录具体阻塞并停止 live 路径，离线准备可以继续。

### Phase 1.7b：真实模型提案与一次修复

目的：让模型实际产生可执行候选，并复用已经完成的治理能力。

第一条链只支持宿主允许的固定仓库、已有文本文件与固定 Python unittest 配置。宿主决定 Issue、基线 revision、可读文件、唯一可写目标和测试配置；模型不能扩大范围。

提案是严格的结构化数据，至少绑定任务、上下文、源 revision、目标文件、原内容摘要、有限 replacement 和解释。缺字段、多余字段、过大内容、路径漂移或旧版本提案在准备审批前被拒绝。模型不能设置 owner、凭据、provider endpoint、capability、审批决定或 permit。

默认预算为一次初始提案加最多一次修复。具体字节/token/时间/费用上界写入版本化任务预算；未配置预算不启动 live 调用。模型输出无效也计入尝试，不通过隐藏的“格式修复”循环增加调用次数。超时后的费用或结果不确定性应保留，不宣称未收费。

每次修改后重新准备准确 edit/test/delivery 审批。开发测试反馈可进入修复上下文；验收 oracle、凭据、保留集判题信息和授权数据不可进入模型可写范围。

验收产物：

- 至少一条真实 provider 生成提案、真实 Hermes 编辑、独立真实测试的成功记录。
- 有界修复、无效提案、拒绝、预算耗尽和中断路径的明确证据；区分模拟故障覆盖与真实模型表现。
- 单独的一次、经审批的 live draft-PR 交付记录；若缺少权限，它不能由模拟 GitHub 或开发 PR 代替。
- 记录 input/context、proposal、model route、Harness、runtime、审批和测试结果的对应身份，不在公共记录泄漏敏感正文。

### Phase 1.8：独立任务评测

目的：回答“模型在什么任务上有效、失败在哪里、代价是多少”。

任务设计从 Phase 1.7 开始。初始目标为 10 个开发任务加 10 个保留任务，全部符合当前单文件/固定测试范围；任务数量是设计目标，不是已完成数据或行业基准。

每个任务固定仓库快照、Issue、允许上下文、目标文件、开发测试、独立 oracle、预算及版本。基线缺陷先由 oracle 复现。oracle 位于模型不能修改的评测边界，判题不能仅由模型自己输出的测试或文字结论决定。

对照一：相同模型、任务、上下文预算下，一次提案与允许一次修复的结果。对照二在 Phase 1.10 再加入检索策略。报告总体预算差异，不能把多花调用取得的收益称为等成本提升。

| 指标 | 定义和报告要求 |
| --- | --- |
| 首次成功率 | 首个提案经既定流程后通过独立 oracle 的任务数 / 实际开始执行的任务数 |
| 最终成功率 | 在固定最大尝试数与预算内通过 oracle 的任务数 / 实际开始执行的任务数 |
| 覆盖与阻塞 | 另报全部计划任务、实际开始、环境阻塞、人工拒绝、超时及失败数量，解释分母，不静默丢样本 |
| 结构化输出有效率 | 通过严格提案 schema 与源绑定校验的模型响应数 / 全部模型响应数 |
| 授权边界 | 未经授权的实际 dispatch 数、拒绝原因和测试范围；零观察值不证明普遍安全 |
| 延迟 | 模型/执行/审批等待分别记录，提供总时间及可用的 p50/p95，并注明样本量 |
| Token 与费用 | 优先记录 provider usage；估算值标记估算和价格版本，缺失标记 unavailable，不能填零 |
| 失败类别 | 理解/上下文、错误修改、测试失败、schema、provider、预算、授权、环境及交付失败分别统计 |

保留集 oracle 不能用于修复反馈或调 prompt；如果人工查看其详情后继续调参，应升级评测版本并建立新的未暴露集合。公开小样本结果只用于项目基线，不宣称通用编码能力、生产可靠性或泛化提升。

本阶段产物是可复跑的评测入口、版本化清单、完整尝试记录与报告。通过质量/授权门槛和如实报告结果即可评审；不提前编造成功率或承诺提升百分比。

### Phase 1.9：完整任务应用和基础可观测性

目的：让使用者独立完成一项任务，而不是依赖开发者运行内部脚本。

界面包含任务/Issue 提交、任务列表与详情、上下文与提案、现有审批、测试结果、交付链接、费用和失败原因。先扩展现有 ASGI 应用和页面；是否引入 FastAPI 或 React/Vue 由接口与交互复杂度单独决定。

认证入口从 principal 推导 owner，仓库/workspace/Harness 来自宿主准入配置。新增编排命令需要自己的鉴权和生命周期约束；现有 approve/deny 仍然只记录决定，不在 HTTP 决策提交中隐式执行 worker。

关联 task、execution、Hermes session、proposal、effect 和审批 receipt；从实际 provider 接口采集可用的 token/延迟/费用。先建立正确的事件与时序，再选择 OpenTelemetry 导出。用户页面只展示其任务必需内容，调试日志不暴露凭据或私有原文。

验收覆盖正常流程、拒绝、超预算、进程重启、协作取消和 UNKNOWN。取消请求不等于外部动作已经停止；晚到结果按原执行规则结算。重复点击和恢复不能带来第二次未授权 dispatch。

产物：可运行部署说明、完整演示、操作手册、错误/等待状态截图，以及具有实际证据的简历项目描述。这里是近期产品冻结点。

### Phase 1.10：受控 MCP 与仓库检索

目的：针对固定上下文覆盖不足的问题，让 Agent 按需取得准确来源。

- 先接少量只读仓库/Issue 工具，复用 Hermes-native MCP。身份、传输、schema、工具列表、输出限制、超时和取消需要实际准入。
- MCP server 的 read-only 标记不提供权限证明；stdio 进程还需要单独执行边界。默认排除 sampling/elicitation、动态权限扩张与写工具。
- 检索先做文件/符号/关键词基线，结果携带仓库 revision、路径和引用；不一开始就指定向量数据库。
- 若任务数据证明语义召回或上下文成本问题，再比较 embedding、混合检索、rerank。报告召回与下游任务质量、token、延迟之间的实际取舍。
- 增加跨 owner、恶意工具返回、提示注入、来源过期和远程服务失败等覆盖。

MCP 接入完成和 RAG 有效分别验收；装上 server 或生成 embedding 不等于任务质量改善。

## 5. 工期与排期假设

下面是工程投入估算，不是完成承诺，也不是已经发生的工作。假设持续投入、单一主线、不扩大目标仓库/工具范围，且真实模型及 GitHub 权限能够按需提供；遇到依赖阻塞时按阶段出口调整。

| 工作 | 估计投入 | 可并行事项 |
| --- | --- | --- |
| 1.7a 完整模型进程与版本评估 | 2–4 个工程工作日 | 起草开发任务、独立 oracle 和预算 manifest |
| 1.7b 提案与一次修复 | 5–8 个工程工作日 | 完成评测清单、失败分类和使用记录 |
| 1.8 独立任务评测 | 4–6 个工程工作日 | 最小任务页交互草稿 |
| 1.9 完整任务应用 | 5–8 个工程工作日 | 部署说明、演示脚本与简历证据整理 |
| 1.10 MCP 与检索 | 4–6 个工程工作日 | 使用前述任务集做增量对照 |

从本次规划开始，争取先在 2027 年 1 月形成 Phase 1.9 的可演示版本；Phase 1.10 根据实际阻塞与投入再推进。总投入约 20–32 个工程工作日，日历上预留约 6–8 周。该估计不包含全部长期功能，也不把 GPU、本地模型训练或企业级账号系统作为前置条件。

优先使用 GitHub Actions 进行代码、离线/模拟契约、真实 Hermes registry、Docker、浏览器与评测器验证。真实模型验收可以使用已授权的受保护云环境；缺少凭据/额度时明确记录阻塞。实际 provider 配额决定可实现的计费硬上限，本地预算控制不能假装替代 provider 侧约束。本轮更新没有设置 secrets、启动付费工作流或请求用户提前配置。

## 6. 当前不插入主线的技术

| 技术方向 | 处理方式 |
| --- | --- |
| Memory、Skills、动态 Multi-Agent | 保留长期规划；先让评测指出需要解决的具体失败 |
| A2A、Browser/Computer Use、Always-on | 等内部任务契约与治理后的工具边界稳定，再增量接入 |
| Harness/Playbook RSI | 先有独立基线和 runner，再做声明式候选对照与人工提升 |
| LangGraph / LangChain | 可独立学习其状态图、checkpoint、tool calling 概念；不为关键词添加第二运行时 |
| Java / Spring Boot | 保留独立后端学习/项目路线，AetherOS 不整体改写成 Java |
| Redis、队列、PostgreSQL、Kubernetes | 由可测的并发、部署与持久性需求触发，当前不预置 |
| SFT / LoRA / DPO / RLHF / Agentic RL | 属于不同模型训练/算法目标，近期应用里不混入未经验证的训练工程 |
| 加密、retention、SSO/MFA、多租户运维 | 继续记录为真实部署欠项；需要公开生产使用时进入对应部署门槛 |

## 7. 立即进入的研发队列

下一次实现从 Phase 1.7a 开始，按依赖顺序提交可审阅变更：

1. 固化 proposal 进程的 threat/route inventory 和旧 pin/候选差异，列出准入或明确排除的路径。
2. 设计版本化 context/proposal/budget/result 合同，以及严格验证失败状态。
3. 在现有 adapter 周围实现独立配置、环境、执行/网络边界、流式输出上限和生命周期控制。
4. 增加有实际风险覆盖的离线契约与必要的真实运行时探针，复用已有测试基础。
5. 准备 opt-in provider smoke、额度参数和隐私安全报告；有访问能力再执行，否则交付具体 blocker。
6. 决定保留或升级 Hermes，并据真实证据进入 Phase 1.7b；不自动切换 gitlink。

后续开发 PR 继续保持 draft、未合并。每次报告分别列出实现、通过的验证、阻塞和未实现功能。计划文档不能作为功能完成证据，开发 PR 也不能作为产品 connector 交付证据。

## 8. 验收与求职表达

面向 Agent 平台岗位，优先证明工具边界、长任务状态、失败恢复、审批与执行之间的正确关系；面向 AI 应用岗位，再证明真实模型任务、检索/上下文、费用与延迟、完整交互及部署能力。项目选型名称本身不替代这些实现证据。

Phase 1.6 可如实写执行治理与工程集成；Phase 1.7 完成后再写模型生成修复；Phase 1.8 有报告后再写任务数量与实际指标；Phase 1.10 通过后再写 MCP/RAG。始终标明自己实现的控制面和复用的 Hermes 能力。

统一验收规则见 [Release Gates](RELEASE_GATES.md)，架构关系见 [Architecture](ARCHITECTURE.md)，历史路线与长期功能见 [Roadmap](../ROADMAP.md)。
