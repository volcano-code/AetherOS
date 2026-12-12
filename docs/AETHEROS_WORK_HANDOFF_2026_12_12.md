# AetherOS 开发现状与 Work 研发交接

核查日期：2026-12-12（Asia/Shanghai）。

本文件可独立交给新的 Work 会话，不要求接手者读取旧聊天。所有源码路径均相对仓库根目录。文件描述核查时的事实；Work 开始前仍需读回远端分支和 CI，识别此后新增的提交。

## 0. 先读这十项

1. 项目是 **AetherOS**，仓库为 https://github.com/volcano-code/AetherOS ，不要切换到 PrintForge3D、TVCG、SpecPilot 或 PostTrainLab。
2. 已实现到 **Phase 1.6**：受控编辑、独立测试、GitHub 交付、认证审批和持久 capability admission。
3. 最新规划是 **Phase 1.7a → 1.7b → 1.8 → 1.9 → 1.10**。这些阶段还没有实现；下一次研发从 **1.7a：完整模型进程准入与版本评估** 开始。
4. 精确实现/证据基线为 **99f015db1c4123467de9ba28ce1df65f1f27f0f6**；规划基线为 **5de70aa911ab83a70381541fed13b51e6b20917b**。
5. 规划 [PR #18](https://github.com/volcano-code/AetherOS/pull/18) 为 draft、未合并；本次复核其 [CI 48793816333](https://github.com/volcano-code/AetherOS/actions/runs/48793816333) 已在 attempt 1 **9/9 jobs 成功**。上一轮聊天中的“CI 仍在运行”已过时。
6. 开发成果位于叠加的开发分支，不能假定 main 已含最新代码。本文件发布在 **docs/work-handoff-2026-12-12** 分支；见第 2 节的接手命令。
7. Hermes 仍为唯一 Agent Runtime，固定 **f7e2898aaefc8f967dbf7345e3999a65672fe60e**。v1.0.2 只是兼容候选，未升级、未验收。
8. 697 个确定性契约、真实 registry/Docker 探针和历史真实 PR 发布，不等于已经有真实模型修复成功率。
9. 优先云端开发与 GitHub Actions。常规开发、验证、推送与 draft PR 可以继续；**不自动 merge**，不覆盖用户修改，不重放 UNKNOWN。
10. 本轮仅交接、文档和状态核查，没有实施 Phase 1.7，没有运行真实模型或新的产品发布。

## 1. 项目定位与近期目标

**当前定位：基于 Hermes 的、可审计和可恢复的 Agent 执行控制平台。**

近期第一个完整应用是受控的软件工程 Agent：

用户提交 Issue → 固定版本的代码上下文 → 真实模型生成结构化提案 → 独立审批编辑 → 独立审批测试 → 预算内一次修复 → 独立审批新分支/draft PR 交付 → 查看结果、费用与失败原因。

当前工程基础已经实现了编辑、测试、交付、审批和状态治理。尚未贯通的关键部分是模型提案、独立任务评测与完整用户入口。

长期 Personal Super Agent 愿景仍包括 Memory、Skills、Multi-Agent、Always-on 和受控 Harness/Playbook 优化。近期先交付一个可演示、可评测的应用。不要为了覆盖热门技术而添加第二运行时或扩展到所有长期功能。

用户目标是准备 2027 年实习与求职，关注 Agent 和 AI 应用工程；Java/Spring 属于独立学习路线。AetherOS 的价值应由本人实现的控制面、真实任务结果与可复现证据体现。

## 2. 仓库身份、分支与接手方式

### 2.1 准确基线

| 对象 | 分支或提交 | 状态/用途 |
| --- | --- | --- |
| Phase 1.6 实现提交 | e8ba61301eb7c015c77a0ab58acf0657bcf74b07 | 新能力的程序实现 |
| Phase 1.6 最终代码与证据基线 | 99f015db1c4123467de9ba28ce1df65f1f27f0f6 | 包含原始报告和证据索引；[PR #17](https://github.com/volcano-code/AetherOS/pull/17) |
| 最新规划基线 | 5de70aa911ab83a70381541fed13b51e6b20917b | 9 份文档调整；程序、测试、工作流、依赖和 gitlink 相对 99f015d 未变 |
| Phase 1.6 分支 | feat/phase1-durable-capability-admission | PR #17，基于 Phase 1.5 分支 |
| 规划分支 | docs/roadmap-agent-application-2026-12 | PR #18，基于 Phase 1.6 分支 |
| 本次交接分支 | docs/work-handoff-2026-12-12 | 基于 5de70aa，仅交接文件和 README 导航；读取远端实际 HEAD |
| 下一研发分支建议 | feat/phase1-7a-model-admission | 从已核验的交接分支创建；如同名已存在，先检查其内容 |

主要 PR 的基线关系是：#14（Issue 来源与实际交付）→ #16（认证审批）→ #17（持久 capability）→ #18（新规划）。核查时这些 PR 均为 draft、未合并。产品 PR #15 是另外一次真实 connector 验收，不能与开发 PR 混同。

不要把聊天临时目录当作用户的持久本地路径。此次聊天曾恢复到旧 d19a134 checkout；它落后于 Phase 1.5/1.6。接手必须通过 Git 身份确认代码，不能依赖目录名称或旧聊天里的“当前分支”。

### 2.2 新工作目录的推荐命令

下面命令在 Work 选定的父目录执行。AetherOS-work 应为尚不存在的新目录；若已存在，先检查，不覆盖或删除。第一步不下载整个 Hermes 子模块。

```bash
git clone --branch docs/work-handoff-2026-12-12 --single-branch --no-recurse-submodules https://github.com/volcano-code/AetherOS.git AetherOS-work
cd AetherOS-work
git status --short --branch
git rev-parse HEAD
git merge-base --is-ancestor 5de70aa911ab83a70381541fed13b51e6b20917b HEAD
git diff --exit-code 5de70aa911ab83a70381541fed13b51e6b20917b HEAD -- aetheros tests scripts .github pyproject.toml vendor/hermes
git switch -c feat/phase1-7a-model-admission
```

逐步检查退出码。若祖先检查或程序差异检查不符合预期，先审阅新增提交，不继续假定本交接仍是最新事实。git switch 若因已有同名分支失败，应读取该分支而不是使用强制覆盖选项。

### 2.3 Work 已有 checkout 时

先执行 git status、git branch --show-current、git log -1 和 git remote -v，阅读适用的 AGENTS.md。保留所有用户未提交修改。可以只获取交接分支，再创建独立工作树：

```bash
git fetch --no-recurse-submodules origin refs/heads/docs/work-handoff-2026-12-12:refs/remotes/origin/docs/work-handoff-2026-12-12
git worktree add -b feat/phase1-7a-model-admission ../AetherOS-phase17a origin/docs/work-handoff-2026-12-12
```

新工作树内再次执行 2.2 的身份与差异检查。不要执行 reset --hard、clean、force push 或默认将旧分支直接覆盖。后续 draft PR 的 base 使用实际接手分支；若前序 PR 后来合并，再按远端事实调整。

## 3. 实际技术栈

| 层次 | 已实现/采用 |
| --- | --- |
| 控制面 | Python >=3.12；CI 验证 3.12/3.13；包名 aetheros-control-plane，版本 0.1.0 |
| 依赖 | 核心 dependencies=[]，标准库实现 |
| Agent Runtime | Hermes Git submodule；独立 Python 3.14 环境；AIAgent subprocess adapter 与窄 registry worker |
| 状态与事务 | SQLite、WAL、synchronous=FULL、BEGIN IMMEDIATE、append-only hash chain、多流原子 CAS |
| Web | 原生 ASGI 应用；可选 uvicorn==0.55.0 |
| 页面 | HTML/CSS/JavaScript 中文审批工作台 |
| 认证 | 短期 opaque Bearer 凭据、私有 verifier artifact、撤销与 owner 绑定 |
| 执行 | 有界既有文件修改；Linux Docker 固定 unittest profile、资源/时间/输出边界 |
| 交付 | GitHub HTTPS/REST、准确 Git 对象身份、create-only 新分支与 draft PR |
| 质量与交付 | unittest、Ruff、compileall、wheel/sdist、pip-audit、许可证清单、CycloneDX SBOM、GitHub Actions |
| 浏览器验收 | Playwright 1.65.3/Chromium，仅用于审批界面 CI 验证 |

当前没有直接接入 FastAPI、LangChain、LangGraph、LlamaIndex、React/Vue、Redis、Celery、PostgreSQL、向量数据库或模型训练框架。pyproject 中存在 pytest 配置不代表基础测试需要 pytest；实际契约入口使用 unittest。

## 4. 已实现功能与真实边界

| 模块 | 已实现 | 仍有限制 |
| --- | --- | --- |
| Event Ledger | 可验证事件链、重放投影、多流原子追加 | 本地 hash chain 不是防完整数据库重写的密码学保护 |
| Effect Kernel | intent、准确审批、一次性 permit、consume、settlement、UNKNOWN、显式 reconciliation | 不承诺任意第三方 API exactly-once |
| Workspace 编辑 | 对允许的既有文本文件做有界替换、准确 diff、源版本/工作区身份校验 | 宿主准备提案；模型生成尚未贯通 |
| 审批恢复 | 私有 artifact、准确请求与决定持久化、新进程恢复待审批状态 | 加密、自动 retention/GC 未实现 |
| 执行中恢复 | worker lease、heartbeat、epoch、协作 fence、显式恢复 | 不是分布式 failover，不自动重放已 dispatch 或 UNKNOWN |
| 独立测试 | 允许文件快照、独立审批、真实 Docker、固定 unittest 配置、证据绑定 | 无任意 shell；不是所有 Hermes 工具的沙箱 |
| GitHub Issue | 只读快照、仓库/Issue 身份、不可变来源绑定、写前 freshness | Issue 内容是非可信输入，不能授予权限 |
| GitHub 交付 | 准确 tree/commit/branch/PR 文本的独立审批，五步创建 journal | 仅 create-only draft PR；不更新已有分支、不 merge、不盲重试、不自动删除回滚 |
| 用户审批 | owner 隔离、完整 review、approve/deny、原服务决定与认证 receipt 原子提交 | HTTP 决策不会执行 worker；没有完整任务 intake/执行 UI |
| Durable capability | 准确 manifest grant、session pin、revoke、显式 migration、generation guards | 仅 workspace/narrow registry 消费；管理 API trusted-host-only |
| Harness/RSI | 不可变候选、评估绑定和人工 promotion 合同 | 没有完整评测 runner、自优化实验或训练收益 |

原始范围依据：[Architecture](ARCHITECTURE.md)、[Technology Coverage](TECHNOLOGY_COVERAGE.md)、[Phase 1.6](PHASE_1_6_DURABLE_CAPABILITY_ADMISSION.md)。

## 5. 已验证证据：不要混淆不同层次

### 5.1 最新规划基线 CI 已完成

- 提交：5de70aa911ab83a70381541fed13b51e6b20917b。
- [PR CI 48793816333](https://github.com/volcano-code/AetherOS/actions/runs/48793816333)：attempt 1，9/9 jobs success；本次于 12 月 12 日重新读取 run 与全部 job 状态。
- Python 3.12 job 日志再次确认 Ran 697 tests / OK。这是契约数量，不是 Agent 任务数。
- 此次交接文档不会把这条 CI 归到自身新提交；它验证的是上面的准确规划基线。

| CI job | 状态 | 验证范围 |
| --- | --- | --- |
| Contracts / Python 3.12 | success | 契约、编译、pin 元数据 |
| Contracts / Python 3.13 | success | 契约、编译、pin 元数据 |
| Pinned Hermes registry / Python 3.14 | success | 5 组真实窄 runtime/worker/recovery/admission 探针 |
| Isolated test execution / Docker | success | 真实测试隔离与编辑到测试链；GitHub delivery peer 明确模拟 |
| GitHub Issue/connector / read-only HTTPS | success | 实际 HTTPS GET，不执行写入 |
| Approval console / Chromium | success | 浏览器、HTTP、审批和重启读回，不执行 worker |
| Static quality | success | Ruff |
| Build/install package | success | wheel/sdist、独立安装、导出与静态文件 |
| Dependency/license/SBOM | success | 依赖审计、许可证与 SBOM |

docs/ 开头的分支不匹配现有 push CI 分支白名单；这是分支名规则，不是文档文件的 paths 过滤。所以 PR #18 没有对应 push run 不属于漏验；PR 触发了正常 Cloud CI。

### 5.2 Phase 1.6 已归档的原始报告

[证据索引](evidence/phase1-6-ci-evidence-2026-12-08.json)绑定实现 e8ba613、准确 workflow/job/artifact 和报告 hash。原始 push 48006968830 与 PR 48007043679 均 attempt 1、9/9 成功。

| 报告/探针 | 归档结果 | 不能扩大解释的边界 |
| --- | --- | --- |
| 契约 | Python 3.12/3.13 各 697；新增 68 | 确定性程序合同 |
| Hermes 既有探针 | registry 12、workspace 11、recovery 9、leases 12 checks | 真实窄 registry/worker，未调用模型 |
| 新 capability admission | 17 checks；1 次真实 worker；0 次 consumer 授权修改 | 准确已有授权恢复；不包含 HTTP 浏览器验收 |
| Chromium | 13 checks、20 次 HTTP、1 次独立重启 | synthetic reviews；0 worker 执行 |
| Docker | 24 checks、5 个场景 | 实际固定 unittest 隔离、失败与限制 |
| 认证编辑→测试→交付 | 23 checks | 真实 Hermes/Docker；GitHub provider 模拟，0 真实 GitHub 写入 |
| 只读 HTTPS | 5 checks、9 GET、0 writes | 真实 transport 与 Issue 读取 |

原始文件在 docs/evidence/phase1-6-*.json。保留原始报告及其失败/unknown 字段，不覆盖或“修正”为更漂亮的结果。新运行生成新的报告和身份。

### 5.3 真实产品交付历史

2026-12-07 的新尝试实际创建了 [产品 draft PR #15](https://github.com/volcano-code/AetherOS/pull/15)，delivery=published、effect=succeeded；原验收随后因观察器问题保留 overall=failed、observation=unknown。

单独修正的只读观察运行匹配到准确 PR，23 GET、0 writes；没有再次发布，也没有改写原 settlement。2026-12-05 的部分发布尝试仍为 UNKNOWN，不能自动重试或清理。

这些尝试使用宿主准备的编辑和审批 receipt，未调用模型。开发 PR #17/#18 也不是产品 connector 的调用证据。详见 [历史原始结果](PHASE_1_4_1_ISSUE_LINKED_DELIVERY.md#actual-run-evidence)。

## 6. 还没有完成的功能

下一位开发者不能把以下事项写成已实现：

- 真实模型读取上下文、产生修改提案、根据测试反馈有限修复。
- Agent 任务成功率、独立 benchmark、完整 usage/cost/latency 报告。
- 用户任务/Issue 入口、完整执行进度、任务历史与 UNKNOWN 产品视图。
- 治理后的 MCP、仓库检索/RAG、embedding、reranking。
- 长期语义记忆、受治理的 Skills、动态 Multi-Agent、A2A、Always-on、产品 Browser Agent。
- 全部 Hermes dispatch 路径准入、完整内部 API 身份认证。
- capability 管理 UI，以及 Docker/GitHub 政策统一进入 DurableCapabilityRegistry。
- 加密 artifact、密钥管理、retention/GC、SSO/MFA、多租户生产部署、分布式恢复。
- SFT/LoRA/DPO/RLHF/Agentic RL，或已经测得的 RSI 改善。

## 7. Work 必须先读的文档和代码

### 7.1 文档阅读顺序

1. [近期中文交付计划](DELIVERY_PLAN_2026_12.md)。
2. [ADR 0006：运行时更新与云 provider 验收](adr/0006-evidence-led-runtime-evolution.md)。
3. [架构](ARCHITECTURE.md)和[验收门槛](RELEASE_GATES.md)。
4. [Hermes 集成](HERMES_INTEGRATION.md)和[已知 dispatch 路径](HERMES_DISPATCH_UPSTREAM_NOTES.md)。
5. [Phase 1.6](PHASE_1_6_DURABLE_CAPABILITY_ADMISSION.md)、[Phase 1.5 审批](PHASE_1_5_AUTHENTICATED_APPROVALS.md)。
6. 按实际改动阅读 [ROADMAP](../ROADMAP.md)、测试/交付阶段说明及原始证据，不重新执行全部历史验收。

### 7.2 源码导航

| 责任 | 入口 |
| --- | --- |
| 模型进程合同与生命周期 | [adapter.py](../aetheros/integrations/hermes/adapter.py) |
| 真实 AIAgent child | [worker.py](../aetheros/integrations/hermes/worker.py) |
| 任务执行入口 | [orchestrator.py](../aetheros/tasks/orchestrator.py) |
| 受控 registry | [registry_gateway.py](../aetheros/integrations/hermes/registry_gateway.py) |
| 编辑服务与 worker | [workspace.py](../aetheros/tasks/workspace.py)、[workspace_worker.py](../aetheros/integrations/hermes/workspace_worker.py) |
| 待审与执行恢复 | [workspace_recovery.py](../aetheros/tasks/workspace_recovery.py)、[workspace_execution_recovery.py](../aetheros/tasks/workspace_execution_recovery.py) |
| 所有权与 fence | [workspace_lease.py](../aetheros/tasks/workspace_lease.py)、[fencing.py](../aetheros/workspaces/fencing.py) |
| 原子状态 | [store.py](../aetheros/ledger/store.py) |
| effect/permit | [gateway.py](../aetheros/effects/gateway.py)、[coordinator.py](../aetheros/effects/coordinator.py) |
| 持久能力授权 | [durable.py](../aetheros/capabilities/durable.py) |
| 认证决定 | [service.py](../aetheros/approvals/service.py)、[adapters.py](../aetheros/approvals/adapters.py)、[web.py](../aetheros/approvals/web.py) |
| 独立测试 | [test_execution.py](../aetheros/tasks/test_execution.py)、[testing](../aetheros/testing/) |
| Issue 与 draft PR | [github_issue.py](../aetheros/tasks/github_issue.py)、[github_delivery.py](../aetheros/tasks/github_delivery.py)、[GitHub connector](../aetheros/integrations/github/) |
| Harness/RSI 合同 | [harness](../aetheros/harness/)、[rsi](../aetheros/rsi/) |
| 实际 CI 与命令 | [ci.yml](../.github/workflows/ci.yml)、[run_contracts.sh](../scripts/ci/run_contracts.sh) |

### 7.3 改代码时必须保留的语义

- Ledger 是任务/effect 事实的唯一权威；多流条件必须在原子 CAS 内守卫，不能先检查后无条件写。
- review、决定、执行 claim、permit 和消费绑定准确 action、revision、owner、Harness 及所需 capability generation。
- DurableCapabilityRegistry 公开 review、pin、admission_snapshot、revoke、migration_digest、migrate_pin 等 API。恢复读取原授权，不能启动时自动重新授予。
- 单个 host 内 registry 与消费服务需要同一个 SQLiteEventStore 对象；跨进程各自重开同一数据库与 artifact store。
- WorkspaceTaskService.owner_id 是 worker lease owner；业务授权 owner 来自 task.user_id，不要混用。
- registry binding 使用其绑定的 issue_permit；无 admission 的 generic gateway 不能替代。
- revoke 在消费前阻止新 dispatch；消费后的 settlement/UNKNOWN 必须仍能按所有权记录。撤权不证明实际文件写入已停止，写边界由 fence 控制。
- HTTP approve/deny 只提交原服务决定与认证 receipt，不能顺手启动 worker。新增任务/编排 API 必须另建自己的鉴权边界。
- 原始 v1/v2/v3 review/action 及 legacy in-memory 路径兼容性保留；不得静默把旧 action 升格为新授权。
- Manifest 64 KiB、每权限集合 128 条、每流 256 events、重建 read set 4096 events 是已有上限；没有自动 GC。
- 私有 artifact 位于编辑工作区之外，完整正文和凭据不写入 Ledger、公开日志或 CI artifacts。

## 8. 本次交接审计发现的具体未完成项

以下来自准确 5de70aa 源码，只做定位，本轮没有修复。它们应进入 Phase 1.7a，不能用现有 CI 绿灯证明不存在。

| 位置 | 当前事实 | 下一阶段应解决 |
| --- | --- | --- |
| adapter.py / run_task | env = os.environ.copy() | 最小环境、必要凭据和显式配置边界 |
| HermesRuntimeConfig | hermes_home 可选 | 独立、受控的 runtime home |
| ModelRoute | 只有 provider/model，默认可为 None | 绑定并验证实际 provider endpoint、模型与配置，不依赖隐式默认 |
| HermesRuntimeConfig | max_iterations 默认 12 | 区分 Hermes 内部迭代与全任务提案次数、重试、辅助请求及费用预算 |
| adapter.py / _read_stderr | stream.read() 全部读取后才截末尾 4000 字符 | 真正流式 stdout/stderr/结果大小与内存上限 |
| adapter.py / _terminate | kill 直接 child，等待最多 5 秒 | 验证后代进程、后台活动、关闭与取消语义；不把请求取消当完整终止 |
| HermesRunResult | session、response、model、digest | 可核验的 usage、调用次数、路由和成本合同；缺失值不能填零 |
| 历史 smoke | 解释器路径用 resolve()，adapter 用 absolute() | 核实并修复虚拟环境 symlink 可能指向 base Python 的不一致 |
| 历史 smoke | 默认输出完整 final_response | 新的提案 schema、预算、脱敏与验收报告，不能直接照搬旧脚本作准入 |

worker 当前仍关闭 model-visible toolsets、context files、soul identity、memory 和 background review。空工具列表及子进程不构成 import/plugin/OS sandbox。模型进程需要自己的执行与出网约束；现有 Docker unittest 边界不能自动覆盖它。

相关测试入口：[test_hermes_adapter.py](../tests/test_hermes_adapter.py)、[test_phase1_orchestrator.py](../tests/test_phase1_orchestrator.py)、[capability dispatch](../tests/test_capability_dispatch.py)、[capability workspace](../tests/test_capability_workspace.py)、[capability Hermes](../tests/test_capability_hermes.py)。

## 9. 下一阶段任务、依赖和出口

### 9.1 Phase 1.7a：首先执行

1. 固化准确 pin 与候选的启动/路由清单：AIAgent import/init、plugin/config、provider/辅助请求、返回协议与 close；逐条标明准入或排除。
2. 设计版本化 context/proposal/budget/result 合同。宿主决定源 Issue、revision、上下文与允许范围，模型仅提供候选数据。
3. 围绕现有 adapter 实现独立配置、最小环境、执行/出网边界、流式输出上限与完整生命周期约束；处理第 8 节的具体缺口。
4. 对实际风险编写必要的合同与故障验证；真实 AIAgent 初始化/关闭另行验收，不以 fake facade 或 registry probe 替代。
5. 准备受保护、opt-in 的真实 provider smoke：准确提交、runtime、provider/model、预算、usage、延迟和失败分类；凭据不暴露给非可信 PR 代码。
6. 具备已有授权、配置与额度时执行；否则交付可运行脚本、必要配置说明和明确 blocked 项，不能 skip-to-pass 或 mock 成功。
7. 基于证据决定保留旧 pin 或以独立变更升级候选。升级需重跑既有 runtime、控制面、Docker、浏览器、GitHub、包和合规门槛。

出口：模型提案进程的完整可达路径、预算与退出行为有证据；真实 provider smoke 成功，或明确写出尚未通过的 live gate。存在 required blocked 时不能宣布 1.7a 全部完成。未受该阻塞影响的离线实现与评测准备继续推进。

### 9.2 后续阶段

| 阶段 | 范围 | 完成证据 |
| --- | --- | --- |
| 1.7b | 固定仓库、单个既有文本文件；初始提案加最多一次修复；每个改变的动作重新审批 | 真实模型→真实 edit/test；单独审批的产品 draft PR；完整失败与预算记录 |
| 1.8 | 目标 10 开发任务＋10 保留任务；独立 oracle；同模型/任务预算对照 | 初次/最终成功率、分母与阻塞、schema、越权 dispatch、延迟、token/成本、失败分类 |
| 1.9 | 认证 task/Issue intake、完整任务页、进度、测试/PR/UNKNOWN 视图、基础 trace | 用户独立完成任务；拒绝、超预算、重启与取消验证；可运行说明和演示 |
| 1.10 | 受控只读 MCP、仓库检索、来源/版本引用；按需 embedding/hybrid/rerank | 真正受治理的调用；相对文件/符号/关键词基线的任务质量与成本对照 |

评测设计从 1.7 开始，不能等完整产品做完。Oracle 不可由模型修改；保留集判题不能喂入修复或用于调 prompt。10＋10 是目标，尚无数据集和结果。先建立小范围真实基线，不编造提升百分比。

既有排期估算为 20–32 个工程工作日、日历 6–8 周，争取 2027 年 1 月形成 1.9 的演示。该估算有持续投入、范围与权限假设，Work 应按实际结果更新，不视为已承诺期限。

## 10. Hermes 版本决策

12 月 12 日只读复核官方 [releases/latest](https://api.github.com/repos/NousResearch/hermes-agent/releases/latest) 仍返回 [v1.0.2](https://github.com/NousResearch/hermes-agent/releases/tag/v1.0.2)，非预发行版。

| 身份 | 值 |
| --- | --- |
| 正在使用的 pin | f7e2898aaefc8f967dbf7345e3999a65672fe60e |
| 当前 pin committer date | 2026-11-18T04:41:30Z |
| 候选 tag object | 1b2bfa83bc7b66bfeafaacacaf711e560df19ee6 |
| 候选 v1.0.2 commit | 750c82d8c6ea29fe0d431cd71d4baef86692eb64 |
| GitHub published_at | 2026-12-11T08:05:57Z |
| 发行说明中的日期 | 2026-12-10 |

上游仍活跃；静态接口观察不等于兼容验收。保持当前 gitlink，候选另行比较。不能自动执行 submodule update --remote、自动启用新版工具或依赖私有 safe-worker 接口来宣称完成隔离。

若旧 pin 足以满足准入，可以先交付；若候选必要，准确记录新旧身份和真实回归结果。只有出现具体产品/维护/安全边界阻塞或可复现质量/成本优势，才另立替换 ADR，不并行塞入第二运行时。

## 11. 环境与验证命令

### 11.1 控制面基础检查

在正确工作树根目录使用独立 Python 3.12 环境；3.13 也是现有 CI 已验证版本。基础检查不需要 GPU、模型密钥或完整 Hermes 安装。

```bash
python3.12 -m venv .venv-control
source .venv-control/bin/activate
python -m pip install -e .
bash scripts/verify_upstream_pin.sh
bash scripts/ci/run_contracts.sh
```

run_contracts.sh 实际执行 compileall aetheros scripts 和 unittest discover -s tests -v。基线为 697 tests；后续增减应解释覆盖变化，不为数量写镜像测试。

verify_upstream_pin.sh 验证 .gitmodules 与 gitlink 元数据，不代表真实 Hermes 运行验收。

如本阶段触及需验证的代码，静态与打包命令是：

```bash
python -m pip install ruff build
ruff check --select E4,E7,E9,F aetheros tests scripts
python -m build
```

这些入口已对照精确基线源码；本次交接没有在聊天工作区重跑程序测试。最新基线通过的是第 5 节的实际云 CI。

### 11.2 真实窄 Hermes 探针

优先复用 GitHub Actions 中的 Python 3.14 job。需要在 Work 单独重现时，使用独立 3.14 环境，不把完整 Hermes 依赖混进控制面环境：

```bash
python3.14 -m venv .venv-hermes-probe
source .venv-hermes-probe/bin/activate
bash scripts/verify_upstream_pin.sh
git submodule update --init --depth 1 vendor/hermes
python -m pip install ruamel.yaml==0.18.16
python scripts/aetheros_hermes_dispatch_probe.py --output artifacts/compatibility/hermes-registry.json
python scripts/aetheros_capability_admission_probe.py --output artifacts/compatibility/capability-admission.json
```

这是窄探针环境，不是完整 AIAgent/provider 环境。其余实际脚本包括 workspace_probe、workspace_recovery_probe、workspace_lease_probe，准确参数见 ci.yml。Docker/Chromium/HTTPS 环境步骤也以同一 CI 文件为准，不能将缺失环境静默跳过后声称通过。

### 11.3 审批演示

现有入口是 scripts/aetheros_approval_demo.py 的 init/serve，依赖可选 .[web]。它是禁止执行 worker 的 synthetic demo；可用于检查审批界面，不作为真实模型应用交付。

### 11.4 不要误触发历史 live acceptance

[github-live-acceptance.yml](../.github/workflows/github-live-acceptance.yml) 由新建 acceptance/phase141-live-* 分支的首次 push 触发，要求特定 repo/actor/manifest/attempt，job 具有 contents:write 与 pull-requests:write。它不是普通 workflow_dispatch。

[github-observation.yml](../.github/workflows/github-observation.yml) 通过 acceptance/phase141-observe-* 分支触发只读观察。

Work 日常研发使用 feat/*。不要为了测试创建、重建这两类历史验收分支，不 rerun 旧 live 尝试，不删除历史 partial 分支。普通 ci.yml 的 delivery peer 是模拟的，默认权限 contents:read。

## 12. 尚未具备或必须在 Work 当场核实的信息

| 未知项 | 处理 |
| --- | --- |
| Work 的实际工作目录、Python、Docker、网络和 GitHub 权限 | 先检查，不套用聊天临时路径；能在云端做的工作继续做 |
| 首个 provider/model/endpoint、凭据与明确额度 | 复用已经授权的配置；缺少时列出具体所需信息，不假定有可消费余额 |
| 模型进程的执行与出网方案 | 1.7a 选择并实际验证，不借用测试沙箱的验收结论 |
| 旧 pin/候选完整依赖兼容性 | 尚无完整实跑结论，分别构建与观察 |
| provider usage/计费信息可得性 | 记录原始可核验数据；估算注明价格版本；缺失标记 unavailable |
| 首批任务集与独立 oracle | 仍需构建，固定版本和数据拆分后再调参 |
| 下一次真实产品发布的动作与授权 | 按准确新计划独立审批；历史 PR #15 不自动授权新写入 |

严禁在交接、源码、PR 或 artifacts 中填入真实 token。付费或外部写动作需要已有具体授权和预算；常规实现、离线验证、读取、推送开发分支及 draft PR 继续执行，无须重复询问同一授权。

## 13. 后续每次交付的报告格式

Work 每轮应说明：修改解决了什么问题；准确 commit/branch/draft PR；实际通过的验证与其范围；未通过/blocked 项；原始报告位置；下一步。把模拟 provider、真实 provider、只读 GitHub、真实产品写入分别标记。

PR 保持 draft、未合并。GitHub 是代码和项目文档的持久来源。必要的新证据绑定实际 commit、runtime、任务/预算与环境身份，不覆盖历史失败。无需重新创建整个项目，不重写已有控制面。

## 14. 可直接粘贴给 Work 的启动指令

```text
继续开发 AetherOS，仓库是 https://github.com/volcano-code/AetherOS。
请先完整阅读附件 AETHEROS_WORK_HANDOFF_2026_12_12.md，并核对远端当前状态。

实现基线：99f015db1c4123467de9ba28ce1df65f1f27f0f6（Phase 1.6）。
规划基线：5de70aa911ab83a70381541fed13b51e6b20917b（PR #18，CI 已 9/9 成功）。
接手分支：docs/work-handoff-2026-12-12。先检查实际 HEAD 和现有未提交修改，
确认 5de70aa 是祖先，再创建独立 feat/phase1-7a-model-admission 分支/工作树。
如果远端已有后续实现，先审阅并接续，不覆盖或重复开发。

本次开始 Phase 1.7a：完整 AIAgent 提案进程准入、预算和生命周期控制。
先读近期交付计划、ADR 0006、Hermes 集成、Release Gates、adapter/worker，
再落实交接第 8、9 节的具体待办。优先云端和 GitHub Actions，不先启用本地 GPU。

保留 Hermes 唯一 runtime，当前 pin f7e2898...；v1.0.2 只是比较候选，
不要先改 gitlink或开放全部工具。模型输出仅是待验证的提案数据。
复用现有 Ledger、精确审批、one-shot permit、capability/owner guard 与 UNKNOWN 规则。
不要重放不确定效果，不修改历史失败报告，不触发历史 acceptance 分支。

先完成所有可执行的实现与离线/真实运行时验证，再运行已授权、已配置额度的
opt-in provider smoke。缺凭据或预算时交付脚本和具体 blocker，
不能用 mock 或 skip 声称 live gate 通过，也不要因此停止其他可推进工作。

完成后推送 GitHub，创建 draft PR，保持未合并；给出准确提交、
测试证据、剩余限制和下一步。不要只给计划或反复询问已授权的常规开发操作。
```
