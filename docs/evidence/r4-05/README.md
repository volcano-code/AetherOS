# R4-05 · 自主取证是否能让更多补丁通过验收

**五题十个运行位置已冻结，正式模型评测尚未启动。** 本轮只在独立的调试题 humanize #320 上运行了两组本地 Agent，验证从检索到新副本复验的全过程。五题的结果仍为空。试点使用脚本审批，没有新增真人试用或外部提交。

[冻结协议](protocol.json) · [本机预检](preflight.json) · [准入依据](../r4-04/README.md) · [初版轨迹](pilot/initial.json) · [最终候选](pilot/frozen.json) · [判题回执](pilot/report.json) · [校验清单](SHA256SUMS)

## 先复算试点

在项目根目录用 Python 3.12 或 3.13 运行。第一条仅需本目录中的公开记录和标准库。第二条同时验证当前实现、模型配置、判题契约和冻结清单。两条都不需要密钥、上游 Git 对象、模型服务或 Docker。

```bash
e=docs/evidence/r4-05
cli=scripts/aetheros_oss_pairs.py
plan=ca8ff619b45a3a895800c638dbc41487e302403736fab8ce22c316506d76c146
python -IB "$e/replay.py"
python -IB "$cli" check --plan "$e/protocol.json" --sha256 "$plan"
```

| humanize #320 | 定位 | 本地调用 | Token | 提案耗时 | 上游测试 | 独立检查 | 新副本 |
|---|---|---:|---:|---:|---:|---:|---|
| 初版 A 固定检索 | 命中 | 2 | 1,279 | 72.922 秒 | 未执行 | 未执行 | 原样替换被拒绝 |
| 初版 B 自主取证 | 命中 | 4 | 1,238 | 110.128 秒 | 未执行 | 未执行 | 原样替换被拒绝 |
| 最终 A 固定检索 | 命中 | 2 | 1,333 | 78.310 秒 | 20/20 | 12/12 | 两套全过 |
| 最终 B 自主取证 | 命中 | 4 | 1,292 | 115.210 秒 | 20/20 | 12/12 | 两套全过 |

初版两组都找到 [父版本中的 fractional](https://github.com/python-humanize/humanize/blob/976484a655df046aa6849f440a4f0cd44fc4918c/src/humanize/number.py#L353-L370)，返回的修改前后代码相同。[宿主拒绝了两次空改动](pilot/initial-report.json)。随后把编辑字段由 `before/after` 调整为 `before/replacement`，明确要求先复制定位片段，再提供会改变行为的替换。没有写入该题的参考解法。一次[单独探针](pilot/probe.json)得到可应用改动，随后两组各自从空目录完整重跑。

最终两组从同一工单独立选定相同片段，生成相同补丁。模型在负带分数分支中单独输出一次负号，再格式化整数部分与分子的绝对值。两份候选分别绑定批次摘要与运行编号，均在临时 Git 索引应用，分别用原副本和新副本完成两套检查，合计八次断网容器测试。最终 B 多用两次推理、少用 41 个 token、提案多花 36.9 秒。单个已知调试题无法说明两种方案在其他仓库上的优劣。

总资源账包含初版、一次 505 token 的探针和最终两组，共 **13 次本地推理、5,647 个 token、0 次付费调用**。计时从开始组装提案到得到最终决策或编辑结果，含取证与模型启动，另记容器测试时长。

## 五题与预登记规则

| 顺序 | 历史缺陷 | 首个位置 | 第二个位置 |
|---|---|---|---|
| 1 | humanize #318 · 空列表 | H1-A | H1-B |
| 2 | humanize #329 · 舍入进位 | H2-B | H2-A |
| 3 | python-dotenv #700 · 空字符串 | D1-B | D1-A |
| 4 | python-dotenv #698 · 变量展开 | D2-A | D2-B |
| 5 | Click #3239 · 布尔默认值 | C1-A | C1-B |

每个有两道题的仓库各安排一次 AB、一次 BA。Click 仅有一题，固定为 AB，因此总体先后顺序为 3 比 2。Click #3328 留作多文件对照，P0 只用于调试。公开历史题可能存在模型记忆，不能外推到陌生仓库或真实用户。

- **共同输入**为脱离答案的工单和只读父版本。两组先用原工单确定相同的索引投影，再在各自的新状态中检索。工单不提供目标文件、函数或行号。检索命中会显示文件和符号。允许编辑范围、参考修复和测试只在宿主侧使用。
- **A 组**由宿主用工单原文作 BM25 查询，给模型排名前三的片段。模型选择一项或停止，再由同一编辑器提案。
- **B 组**由模型决定是否搜索、生成检索词、按排名决定是否读取、判断证据是否足够，再进入编辑器。宿主经只读 MCP 允许一次搜索和一次读取。无命中、缺证或越界都不能进入编辑。
- **预算**沿用本地 Hermes 和 Qwen3 8B Q4_K_M，温度 0、种子 42。每位置最多 4 次推理，每次最多 192 个输出 token、上下文 8,192 个 token。每次上限 120 秒，整个提案上限 480 秒，B 的定位阶段另限 300 秒。较早期预算草案收紧了输出长度，提案总时限按四次冷启动预留。每组向模型展示的源码最多 4,096 字节，重复展示也计入，路径、提示与工具说明计入 token。A 正常最多 2 次，B 正常最多 4 次，十位置总预算上限 40 次。每题每组只有一轮。
- **范围**为三仓已审核的单层 Python 模块。仅允许在一个指定可写文件的已读函数体内替换一处唯一锚点。每段最多 16 行和 2,048 字节。长函数截断、Click 候选筛选、语法树限制和单处替换可能排除可行修复。语法检查后仍须在断网容器运行。模型无权选择测试命令、批准编辑或向上游写入。
- **主指标**固定分母为 5。补丁需可应用、通过所选原生测试与独立检查，并在新副本重新应用、两套结果一致。按两组都过、仅 A、仅 B、均未过列四格。提升百分点为 `100 × (仅 B − 仅 A) / 5`。停止、错误、超时和中断都留在分母中。另报两组都有测试结论的配对数、按仓库成绩、定位、应用、调用、token 和提案时长。未知资源记为 null，报告已观察值与缺失位置。
- **判断**预期 B 在同一预算上限内多修好任务。B 多通过时先作为可选策略。打平时对照实际成本和稳定性。B 少通过时保留 A，复盘定位或编辑失败。该比较覆盖整套策略，无法将差异单独归因于 MCP。

## 复核与运行边界

要从本机 Git 对象重建试点的提示、命中、读取、模型选择和补丁摘要，提供含试点父版本的 `HUMANIZE_REPO`。这条命令只回放记录。公开摘要用于一致性校验，不能单独证明本机运行过程。

```bash
python -IB "$cli" replay --pilot --repos "$HUMANIZE_REPO" --batch "$e/pilot" \
  --batch-sha256 0b47d82c2a4f4269b7af826b98b60c4443e5fc873202a788d61ee05e17ca7a89 \
  --report "$e/pilot/report.json" \
  --report-sha256 5f94465f175e60896ef80673bf3a99c30cb8acc623377d24cc49b402d0797883
```

依照[上阶段的离线复验准备](../r4-04/README.md#离线复验)提供 `REPOS`。重查本机对象、许可证、依赖、测试契约、镜像和模型文件时只用中性查询检查容量，不运行正式问题的检索或模型。

```bash
python -IB "$cli" check --repos "$REPOS" --plan "$e/protocol.json" --sha256 "$plan"
```

### 下一阶段的正式执行命令

以下步骤会启动本地推理或容器，本轮没有执行五题批次。请保留原始输出目录和两次返回的 SHA-256。主实验不补跑、不换题、不手工改候选。脚本审批只适用于临时 Git 索引与断网测试。

```bash
set -euo pipefail
umask 077
run="$(mktemp -d)"
common=(--repos "$REPOS" --plan "$e/protocol.json" --sha256 "$plan" --batch "$run/batch")
python -IB "$cli" generate "${common[@]}" > "$run/freeze.json"
batch=$(python -IB -c 'import json,sys; print(json.load(open(sys.argv[1]))["batch_sha256"])' "$run/freeze.json")
python -IB "$cli" judge "${common[@]}" --batch-sha256 "$batch" --output "$run/results" > "$run/grade.json"
report=$(python -IB -c 'import json,sys; print(json.load(open(sys.argv[1]))["report_sha256"])' "$run/grade.json")
python -IB "$cli" replay "${common[@]}" --batch-sha256 "$batch" \
  --report "$run/results/report.json" --report-sha256 "$report"
```

如生成意外中断，保留原目录，待进程退出后使用 `seal` 替代 `generate`，只封存完整记录、未确认操作与后续缺位。对尚未开始的空批次拒绝出分。判题中断时用 `close` 替代 `judge` 并沿用原参数，按已有回执结案，不补发测试。只有所有候选位置都已封存且摘要一致，宿主才会按冻结结果逐条判题。目录和本机账本需妥善保留，公开报告不含原始 SQLite 文件。

[对照入口](../../../scripts/aetheros_oss_pairs.py) · [取证和编辑](../../../aetheros/history/pair_agent.py) · [批次与审批](../../../aetheros/history/pair_batch.py) · [隔离判题](../../../aetheros/history/pair_judge.py) · [配对统计](../../../aetheros/history/pair_score.py)
