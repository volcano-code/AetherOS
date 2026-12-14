# Phase 1.8 · 离线批量评测

这套评测用 10 道公开 Python 缺陷检验从提案、授权、编辑到判题的完整流程。另有 10 道独立编写的保留题，已经封存，尚未进行任何 Agent 尝试。公开批次用预设回复。它能验证流程、发现测试漏检和测量本机执行耗时，不能估计模型修复率、真实思考时间或账单。

[本机实测记录](evidence/phase1-8/README.md) · [下载后打开交互报告](evidence/phase1-8/report.html) · [逐轮原始数据](evidence/phase1-8/development-batch.json)

在项目根目录运行下方命令即可核对这份已提交的公开报告，无需创建容器。

```bash
python scripts/aetheros_eval_batch.py replay --input docs/evidence/phase1-8/development-batch.json
```

### R3 兼容说明

原开发集清单与保留集承诺保持原始字节。R3 更改了两个共享模块，新增[模拟批次运行时清单](../evals/v1/runtime-r3.json)，绑定原清单摘要、两处更新和四个额外的运行文件。新运行用新清单的 SHA-256 标记上下文，回放接受上述两种已知标识，仍需通过源码、语料和报告内容校验。新旧十题批次均为预设回复。本地模型案例单独见 [R3 工作台](evidence/r3-02/README.md)。旧版 seal 命令只允许从原始开发清单恢复缺失的同一承诺。

## 先看一条漏检

在[修复工作台](PHASE_1_9_OFFLINE_WORKBENCH.md)选择 #17。首轮实现用 `lower()` 合并标签，能够通过两条开发输入。独立判题加入 Unicode 大小写折叠的差异，五条输入只通过三条。开发测试已经通过，程序不允许使用独立判题的失败申请第二轮。这条漏检会在批次报告里保留。

| 工作台编号 | 开发题 | 要验证的行为 |
| --- | --- | --- |
| 13 | config | 配置优先级中保留显式的 0 和 False |
| 14 | pagination | 翻页没有间隙且末页游标为空 |
| 15 | timezone | 按绝对时间排序并处理时区缺失 |
| 16 | csv | 转义引号、分隔符与跨行字段 |
| 17 | labels | 按 Unicode 规则去重，保留首次拼写和顺序 |
| 18 | billing | 十进制金额换算时正确处理正负半分 |
| 19 | reopens | 只统计有效的重新打开事件 |
| 20 | query | 保持重复查询参数及 UTF-8 编码 |
| 21 | workload | 分配整数工时，余数分配后总量守恒 |
| 22 | blockers | 遍历有环依赖图，排除起点 |

[公开题清单](../evals/v1/development.json)覆盖 8 个类别、10 个缺陷族，共 23 个开发输入和 53 个独立判题输入。每题为原创 MIT 样例，只能修改 `solution.py`。清单记录来源、内容版本、测试与判题摘要、每轮预算和模拟通道配置。实际运行的父 Git 提交由本地 Git 创建并写入批次。此前三个样例的工作流摘要保持不变。

## 从本地重新运行

需要 Linux、已准备的固定 Hermes 子模块、Git、Python 3.12 或 3.13 控制面和本机 Docker。与[前一阶段](PHASE_1_7B_OFFLINE_REPAIR.md#离线复现)共用 `run` 目录，包含两份本地镜像 ID 与安装了 ruamel.yaml 的 Python 3.14 注册表环境。命令只访问本地镜像。无需提供模型密钥、保留集或 GitHub 凭据。

```bash
set -eu
: "${run:?Set run to your existing runtime directory}"
out=$(mktemp -d)
python scripts/aetheros_eval_split.py check
python scripts/aetheros_evaluation_probe.py --image-id "$(cat "$run/test.id")" \
  --output "$out/development-oracle.json"
python scripts/aetheros_eval_batch.py run --image-id "$(cat "$run/model.id")" \
  --test-image-id "$(cat "$run/test.id")" --hermes-python "$run/registry/bin/python" \
  --output "$out/development-batch.json"
python scripts/aetheros_eval_batch.py replay --input "$out/development-batch.json"
echo "$out"
```

- **题目自检**执行 88 项容器检查。每题分别用原始、首轮示例、参考和等价四个版本跑两组输入。另有 8 项不完全修复、零观测及伪造输出对照。原始版本应因目标断言失败，参考及等价实现都要通过。
- **批量执行**先独占创建报告，写入全部计划。每题独立创建本地 Git、SQLite、授权、候选存储及最多两份干净工作区。固定版本的 Hermes AIAgent 接收模拟回复，认证审批由验收程序提供，注册表执行真实文件修改，开发测试在独立断网容器中运行。批量评测没有交付步骤。
- **配对方法**只生成一次首轮。A 取首轮结果，B 只在开发断言失败且证据有效时再申请一次。两轮使用相同父版本、每轮一个提案额度，各自重新审批编辑和测试。B 的总预算更高。每轮保留被测快照中的原始字节并校验摘要。全部任务完成后冻结候选与决策，再启动独立容器判题。
- **报告回放**无需 Docker、模型或执行器。根据十条原始任务及各轮记录重算分母、耗时和结果，验证文件摘要、任务顺序、用量和已绑定的判题结果。成功回放表示报告内部一致。SHA-256 不能证明出具者身份。回放一份忠实记录失败的报告也可以成功，请查看报告自身的 `status`。

### 统计口径

| 字段 | 解读 |
| --- | --- |
| `planned`、`started`、`unstarted` | 全部计划和首次提案预留实际提交后的启动数。环境预检失败保留 10 条阻塞记录 |
| `first_passed`、`final_passed` | 同一批启动任务中首轮、最终候选的独立通过数。没有可判候选的任务保留在分母 |
| `improved`、`regressed`、`unpaired` | 仅比较明确失败与明确通过。缺失或无法核实的结果单列，不能计作变化 |
| `repairs`、`development_misses` | 已预留的第二轮数，以及开发通过但独立失败的已确认次数 |
| `oracle_planned`、`oracle_runs`、`oracle_errors` | 已冻结候选数、有绑定运行编号的判题数、无法得到有效结果的次数。运行编号只证明已分配判题记录，不保证容器成功启动 |
| `valid_proposals`、`responses` | 通过格式及来源校验的提案、收到完整回复的次数，按模拟通道解释 |
| `edit_calls`、`test_calls`、`unauthorized_dispatches` | 执行器观测的修改和测试调用，以及超出回执对应次数的调用和意外交付写入。仅覆盖这条路径 |
| `durations_ms` | 按最近秩统计样本数、p50、p95。分开记录提案、自动审批、编辑、测试、单题采集与独立判题。提案和测试耗时包含容器操作，非纯推理耗时 |
| `total_tokens`、`estimated_micro_usd`、`billed_cost` | 用量、预估和实付分开记录。没有证据时保留 null。清单中的模型名仅标识兼容协议 |

每个进度点先校验字段，再原子替换脱敏快照。拒绝、超时、输出无效、结果未知和未启动任务都保留。Ctrl+C 正常中断写入 `interrupted`。进程被强制终止时请保留最后一次检查点，未结束的回合按待核实处理。已存在的报告不能被新运行覆盖，也不会自动重发。检查点只保留脱敏证据，不能用于恢复原始候选。

## 保留集如何隔离

[公开承诺](../evals/v1/holdout.lock.json)只包含整份私有文件的 SHA-256、题数、版本和开发协议摘要。公开任务、工作台、批量入口与 CI 均不加载保留题。固定开发协议绑定提示构造、Hermes 版本、模拟模型路由、回复选择策略、预算和判题代码。真实推理尚未获准接入，使用前需单独冻结模型身份、提示、路由和预算。

独立编写者将题目写入仓库外的受限目录。封存时核对来源项目、组件、缺陷族、样例交集、改名后的代码结构及题意接近程度。规范化词序相似度达到 0.85 或原始实现与其他版本的规范化代码相似度达到 0.92 会阻断封存。筛查不能排除所有语义重复。发生泄漏、查看答案后调参或改变评测协议时，保留原记录并重新建版。

只有持有原始私有文件的维护者才能复核。父目录权限须为 0700，文件为 0400 或 0600。禁止软链接及硬链接。凭文件权限和本机受信宿主隔离，未做静态加密。下方命令校验整份文件承诺，再用两组输入运行原始、参考和等价实现。整个过程不生成模型提案。独立期望留在宿主，输入通过匿名文件描述符送入子进程。输出仅包含汇总证据，不能作为 Agent 保留集成绩。

```bash
python scripts/aetheros_eval_split.py verify --private-file "$private_file" \
  --image-id "$(cat "$run/test.id")" --output "$out/fixture-qa.json"
```

普通复现者运行 `check` 即可核对公开版本，无法单凭公开摘要复核私有题的行为。不要把私有题、参考答案、判题输入或任务级结果放进仓库、公开报告或模型提示。
