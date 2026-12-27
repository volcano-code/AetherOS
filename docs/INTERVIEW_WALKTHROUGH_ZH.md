# AetherOS 面试演示与技术复盘

**R4 面试入口**　[90 秒演示](evidence/r4-26/DEMO.mp4) · [应用开发简历](evidence/r4-26/APPLICATION.md) · [Agent 开发简历](evidence/r4-26/AGENT.md) · [10 分钟讲稿与四场模拟](evidence/r4-26/INTERVIEW.md)

先问“通过了公开测试，能交付吗？”人造反例会清空单元素列表，独立验收把它拦下。切换到成功样板，展示新副本里的复跑和撤回。讲模型效果时分开列开发集 10/12、新题 0/24、工作台新任务 0/6。演示与试用不混算。面试官追问中断恢复时可用下面的早期演示。

## 历史演练 · 进程故障与授权恢复

**审批后进程崩溃，重启时还能再改一次文件吗？** 这条演示从一个配置缺陷出发，追踪谁批准了哪一次修改、哪些证据能让任务继续，以及证据不足时为何停下。

[逐题记录](evidence/phase1-8/README.md) · [下载交互报告后离线打开](evidence/phase1-8/report.html) · [第二轮审批截图](evidence/phase1-9-round-2.png)

## 一分钟讲清项目

> AetherOS 把代码修复拆成提案、修改、测试和交付。Hermes 负责运行 Agent 和调度已接入的编辑工具。AetherOS 把提案绑定到一个文件和一个 Git 版本，让用户分别批准修改、测试和交付。执行前先在 SQLite 里消耗一次性许可。如果进程崩溃后无法确认执行结果，系统会停下来等待核实。
>
> 演示用预设回复和本地模拟的 GitHub 服务。文件修改和断网 Docker 测试实际运行。十道公开题里有一道标签去重题，两条开发测试都通过，独立判题却只过了五条中的三条。这个例子说明为什么要把修复反馈和最终评分分开。真实模型的修复效果仍待测量。

```mermaid
flowchart TD
    UI["浏览器 · 提交 Issue 与逐项审批"] --> API["AetherOS · 认证与命令校验"]
    API --> DB[("SQLite · 任务、决定与执行记录")]
    DB <-->|领取与结算| W["独立执行器"]
    W --> H["Hermes AIAgent · 预设回复"]
    H --> V["校验版本、路径与提案格式"]
    V -->|待审差异| DB
    W -->|核对决定与一次性许可| G["动作执行入口"]
    G --> E["Hermes 注册表 · 修改副本"]
    G --> T["断网 Docker · 开发测试"]
    G --> P["本地 Git · 模拟草稿 PR"]
    T -->|首轮断言失败才可再提一次| W
    B["独立批量评测 · 无交付"] --> F["冻结所有轮次的候选"]
    F --> J["新容器执行 · 宿主独立评分"]
    J --> R["逐题报告"]
```

工作台和批量评测共用修复逻辑。图中的批量评测单独运行，评分结果没有回到提案进程的通道。

## 三分钟操作一条配置修复

演示前按[启动说明](PHASE_1_9_OFFLINE_WORKBENCH.md#一条命令启动)准备运行目录 `run`，启动工作台并登录。另开终端，在仓库根目录使用同一控制面 Python 环境和 `run`。先对[原始实现](../aetheros/evaluation/catalog.py#L203-L218)运行一次开发测试。

```bash
python - "$(cat "$run/test.id")" <<'PY'
import sys
from aetheros.evaluation import TASKS, grade
from aetheros.testing.backend import DockerTestBackend

task = TASKS["config"]
result = grade(task, task.before, DockerTestBackend(sys.argv[1]), suite="development")
print(result.status, result.matched, result.total, result.feedback_codes)
PY
```

| 时间 | 现场操作 | 讲给对方听的观察 |
| --- | --- | --- |
| 0–25 秒 | 执行上面的命令，提交工作台样例 #13 | 原始版本只过 1/3。`explicit or env or default` 会把显式的 `False` 和环境中的 `0` 当成缺省值 |
| 25–65 秒 | 核对 `solution.py` 差异，批准修改，再批准开发测试 | 首轮修好了 `False`，仍保留 `env or default`。输入 `resolve(9, 0, None)` 返回 9，预期为 0。页面显示「配置中的 0 被覆盖」 |
| 65–110 秒 | 对照两轮差异，再次批准修改和测试 | 第二轮按优先级查找第一个非 `None` 的值。核对两轮各自的测试快照和审批回执 |
| 110–145 秒 | 查看交付计划，批准模拟交付 | 两次修改、两次测试、一次交付共五份决定。点「核对执行记录」，对照五份回执和五次启动。下载脱敏 JSON |
| 145–180 秒 | 另建样例 #14，在修改审批时拒绝 | 任务停止，后续没有测试或交付。切回 #13，先前的审批记录仍可查看 |

没有 Docker 时可对照[原始、首轮与等价实现的开发测试记录](evidence/phase1-8/development-oracle.json#L559-L621)，依次为 1/3、2/3、3/3。用下方命令复算公开批次。复算只校验报告内部一致性，不会重新执行候选。

```bash
python scripts/aetheros_eval_batch.py replay --input docs/evidence/phase1-8/development-batch.json
```

## 十分钟技术追问

### 1. 双击提交和两个执行器竞争，分别在哪一层处理？

[任务入口](../aetheros/workbench/queue.py#L268-L304)用所有者和请求编号识别重复提交。同一键、同一内容返回原任务，换成另一个 Issue 则拒绝。[账本事务](../aetheros/ledger/store.py#L146-L169)拿到写锁后核对多个事件流的最新摘要和截止时间，再原子追加记录。这样能把凭据状态和任务写入放在同一次检查中。单机目录锁会限制吞吐量，换成多主机执行还需要另行设计并发控制。

### 2. 提案已经预留，为什么还需要动作许可？

[预留](../aetheros/tasks/proposal_run.py#L58-L89)限制每个子任务请求提案的次数。回复无效也会消耗机会。[提案解析](../aetheros/tasks/model_proposal.py#L156-L189)核对上下文摘要和路径，保留候选供人审阅。[动作入口](../aetheros/effects/gateway.py#L316-L363)再将决定绑定到具体动作，先持久消耗许可，再调用处理程序。另一进程消费同一许可会失败。若消耗后恰好崩溃，可能一次都没执行，恢复时也不能仅凭缺少成功记录重试。

### 3. 第二轮为何还要从原始版本开始？

[开启第二轮](../aetheros/tasks/repair.py#L136-L195)时重新核对 Issue、首轮证据和快照，并要求独立工作区。两轮都相对同一父版本生成完整候选，便于比较最终修改，也避免继承首轮残留。代价是需要重建副本并重新审批。[结算](../aetheros/tasks/repair.py#L263-L294)仅对已确认的开发断言失败开放剩余机会。测试超时或清理状态不明时，不能推断代码有错。

### 4. 为什么不把独立判题失败也发回去修？

[标签题](../aetheros/evaluation/catalog.py#L293-L325)的首轮解法用 `lower()` 去重。开发输入只覆盖了简单的大小写和空白。遇到 `Straße` 与 `STRASSE`，按题意做 Unicode 大小写折叠才能合并这两个标签。[该轮记录](evidence/phase1-8/development-batch.json#L395-L438)保留了开发通过、独立判题 3/5 的结果。用这次评分追加修复会改变被比较的策略。[批量执行器](../aetheros/evaluation/batch.py#L396-L405)先冻结全批候选，再逐轮独立评分。公开题可以被记住，另外十道[封存题](evidence/phase1-8/holdout-qa.json)只做题目校验，Agent 尝试为零。

### 5. 如何解释效果、耗时和成本？

[公开批次](evidence/phase1-8/development-batch.json#L1-L82)复用同一首轮，追加八次预设请求后，完全通过独立输入的任务从 1/10 变为 8/10。两种策略的总预算不同。十八轮提案耗时中位数为 5,753 毫秒，包含容器开销。[计量接口](../aetheros/integrations/hermes/completion.py#L151-L161)分开记录调用、用量来源、估价和实付。没有账单证据就保留 `null`。这些数字只能说明离线流程的行为。

### 6. 真实交付出过什么问题？

[历史验收](PHASE_1_4_1_ISSUE_LINKED_DELIVERY.md#actual-run-evidence)里，2026 年 12 月 7 日的写入已创建草稿 PR #15，后续观察却无法确认。原先假定列表响应包含 `maintainer_can_modify`，实际列表缺少该字段。修复后先验证候选编号和地址，再查详情并核对完整属性。[独立复核](evidence/phase1-4-1-observation-2026-12-07.json)用了 23 次只读请求，确认匹配。原验收仍保留失败结果，12 月 5 日另一次尝试仍为 `UNKNOWN`。这次历史交付与本地配置题演示分属两条记录。

### 7. 审批通过但没有执行，如何排查？

[撤权回归](../tests/test_workbench_worker.py)复现了一个误报。修改获得批准后，执行器已经领取任务，工作区权限却在领取修改许可前被撤销。之前页面会显示「结果待核实」。核对账本发现只有动作意图，文件也没改。[修正后的执行器](../aetheros/workbench/worker.py)将这条路径标为阻断。若进程已消耗许可且结果丢失，仍保留待核实状态。[脱敏轨迹](PHASE_1_9_OFFLINE_WORKBENCH.md#核对一次任务的审批与执行)让两种情况可以按回执、启动和结算逐项对照。

### 8. 检索召回率达到 90%，为什么仍保留原来的无工具流程？

[跨文件实验](evidence/phase1-10/README.md)只测了找证据。符号检索在 10 份合成快照上有 9 份找全，但 27 条引用中只有 11 条命中标注。卸货车位的题面和代码用词不同，三种检索策略都漏掉同一常量。另一组对照中，直接调用和 Hermes MCP 的 106 次结果一致，已连接 MCP 的中位耗时约 0.93 毫秒，另有每个会话约 1.32 秒的启动中位耗时。保留显式实验入口，等独立数据能验证修复率和上下文代价后再决定是否让模型调用。

## 简历可选表述

- **Agent 平台方向**　基于 Hermes 与 SQLite 构建代码修复工作流，将编辑、测试和草稿交付拆分为独立审批动作，结合一次性许可、版本校验和崩溃恢复防止重复调度。
- **AI 应用方向**　构建十道公开任务的离线配对评测，冻结候选后独立判题，记录 18 轮真实编辑与断网测试，定位 Unicode 标签去重的开发测试漏检。提案采用预设回复。
- **检索与工具方向**　为 10 份跨文件快照标注 12 处证据，在相同字节预算下对比路径、符号与 BM25 检索。符号检索的宏平均 Recall@3 为 90%，引用精确率为 40.7%。通过 Hermes MCP 逐项核对了 106 次只读调用。

投递时按实际分工取舍，明确自己实现、借助 AI 完成和复用上游的部分。可挑一条能现场修改并跑回归的路径，例如[许可过期与重放测试](../tests/test_dispatch_gateway.py#L151-L170)。
