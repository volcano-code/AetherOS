# R4-07 · 从取证到补丁判题

2026-12-22 · [预登记协议与准入回执](plan.json) · [六个位置的原始记录](frozen.json) · [评分与测试](report.json) · [校验清单](SHA256SUMS) · [开发集检索诊断](development.json)

**预登记对照的验证修复率为 A 0/3、B 0/3。** 没有候选通过冻结的编辑检查进入测试，有效判题配对为 0/3。两个方案的差值为 0 个百分点，不能据此判断修复能力相同。

**事后复验确认了一次宿主误拒。** 在 N3 中，B 的首答与上游修改完全一致。只放行已有递归调用中两个变量的调序，原回答通过回归 6/6、独立检查 9/9，新副本复验一致。未重跑模型或手工修补答案，未回填原成绩。[首答绑定记录](swap/candidate.json) · [独立复验回执](swap/receipt.json)

| 策略 | 选中目标函数 | 有计量 / 尝试 | 已确认 Token | 提案总耗时 | MCP 操作 | 纠错 |
|---|---:|---:|---:|---:|---:|---:|
| A 固定检索 | 2/3 | 6/6 | 4,007 | 399.842 秒 | 0 | 0 |
| B 混合检索 Agent | 3/3 | 11/12 | ≥5,482 | 699.506 秒 | 8 | 3 |

共 18 次本地模型尝试，17 次有计量，已知用量合计 **9,489 Token**。截断时可保留已经核验的计量。N1-B 纠错超时，未把缺失的那次用量填零。B 的三次纠错都没有产生可直接通过原规则的补丁。两组都未应用候选，测试次数为 0。

## 怎样读这次对照

每题从 ComfyUI 的同一个本地 Git 父版本抽取五个已审核的 Python 模块。模型只接收工单、候选符号和相应片段。宿主持有可写文件、参考修复和测试。两组使用同一台机器上的 Hermes、Qwen3 8B Q4_K_M、同一套编辑限制及断网测试容器。付费 API 调用为 0。

- **A 固定检索**按函数级 BM25 给出前三段代码，模型选择一个排名并编辑一次。
- **B 混合检索 Agent**先看重排后的前三个函数名，再按排名选择。宿主通过只读 MCP 获取所选代码，模型可以选择编辑、改读第二处或停止。首次编辑如果被拒，只有在获得明确错误且执行已清理时才允许一次纠错。不能根据测试结果再次调整。
- **预算与顺序**固定为 N1-A、N1-B、N2-B、N2-A、N3-A、N3-B。每个位置只试一次。A 最多两次推理，B 最多五次。每次 120 秒、输出最多 256 Token，温度 0、种子 42。两个方案的信息量和调用次数不同，结果只能比较整套策略。
- **判断标准**是补丁可应用、两套测试全过，并在新副本重新应用且观测一致。停止、拒绝、中断都保留在每组 3 题的分母中。有效判题配对要求两组均有候选测试结论。没有提交补丁的题目不记为测试失败。表中提案时长含取证、启动模型和纠错，另计测试时间。用量只纳入已确认计数，缺失保持未知。

[Agent 与编辑器](https://github.com/volcano-code/AetherOS/commit/895d09878f41bd214e80450d135d37a58507da49)先行冻结，[三题实验及测试契约](https://github.com/volcano-code/AetherOS/commit/ea1d0661845a50039111e3bb0d81075c24b8c995)在推理前冻结。所有位置结束后再[封存候选](https://github.com/volcano-code/AetherOS/commit/57a3cee571befc86cffd0a460c83b1893fb5a832)。脚本批准的作用域仅为临时 Git 索引和隔离测试。没有改写上游检出、推送上游或让模型批准自己的补丁。

## 独立题与准入

| 历史缺陷 | 第一套检查 | 父版本 → 上游修复 | 独立检查，父版本 → 修复 |
|---|---|---:|---:|
| N1 [#12595 节点替换](https://github.com/Comfy-Org/ComfyUI/pull/12595) | 自建回归 | 2/5 → 5/5 | 2/8 → 8/8 |
| N2 [#13147 大整数转换](https://github.com/Comfy-Org/ComfyUI/pull/13147) | 上游数字转换测试文件 | 26/31 → 31/31 | 11/16 → 16/16 |
| N3 [#10362 嵌套配置合并](https://github.com/Comfy-Org/ComfyUI/pull/10362) | 自建回归 | 4/6 → 6/6 | 3/9 → 9/9 |

三题都未参与 R4-06 五题的检索调权。N1、N2 的故障类别和上游修改形式在开发补丁约束时已知，不能当作双盲评测。N3 由另一名 AI 子代理在核心代码冻结后独立选出，未用于调整修复策略。本轮没有真人参与选题或试用。测试在完整目标模块上运行，N1、N2 以轻量替身隔离应用依赖，N3 使用无外部依赖的原模块。上表只验证缺陷可复现，不能算作 Agent 成绩。样本来自同一仓库，公开历史修复也可能已被模型见过。

## 逐题复盘

| 位置 | 实际选择 | 终点 | 已知 Token | 提案秒 |
|---|---|---|---:|---:|
| N1-A | `NodeReplaceManager.apply_replacements` | 编辑输出截断 | 1,486 | 145.059 |
| N1-B | 同上 | 编辑截断，纠错超时 | ≥1,429 | 280.188 |
| N2-B | `NumberConvertNode.execute` | 两次被拒 | 2,277 | 270.841 |
| N2-A | 同上 | 编辑被拒 | 1,475 | 142.905 |
| N3-A | `copy_nested_dicts` | 修改了错误的函数，编辑被拒 | 1,046 | 111.878 |
| N3-B | `merge_nested_dicts` | 两次误拒同一交换 | 1,776 | 148.477 |

- **N1**　两组选择正确，B 也辨认出缺少字段的情况。两次首次编辑均达到 256 Token，B 追加一次纠错后超时，容器清理已确认。用较短的表示避免复制整个片段值得继续验证。不能从未完成的回答判断修复正确性。
- **N2**　B 将目标排第一，A 排第二。两组编辑仍然对已经失去精度的浮点值求整数。A 只引入临时变量，B 引入额外的异常处理与返回路径，收到 `protected_effect` 后又给出了相同建议。下一步应在纠错前区分违反的具体条件，并检测重复提案。
- **N3**　两组都把目标排在第二位。A 修改同一文件的复制逻辑。B 在读取后把递归调用从 `merge_nested_dicts(value, curr_value)` 改成 `merge_nested_dicts(curr_value, value)`。原策略禁止这种调用改动。首答及纠错的实际替换相同。原规则下的失败来自宿主限制。

[事后检查](scope.json)使用每组原先检索到的目标片段，尝试用一段连续替换表达上游原修复。N1 可表达，N2 原修复超出字段行数限制，N3 触发对受限调用的保护。只验证该写法的可表达性，不能据此认定其他符合限制的解法不存在。此检查不参与排名、提案或计分。

## 开发验证与实现边界

**回执。** [本地回执模块](../../../aetheros/history/receipt_v2.py)核对模型身份、完成原因、计数、响应结构及容器清理。截断即拒绝，即使残片能够解析也不能生成补丁。[2 Token 探针](smoke-2.json)触发了截断，保留输入 54、输出 2 的可信计数。[64 Token 探针](smoke-64.json)正常回答合成加法，输入 54、输出 6。旧版 R4-06 的中断未留下足以反推具体原因的原始回执。

**检索。** [函数检索器](../../../aetheros/history/function_search.py)以 AST 提取函数和限定方法名，融合 BM25、字符三元组 TF-IDF 余弦和符号结构排名，再考虑模块、同名委托与本地继承关系。支持显式注入稠密编码器，本轮未启用 BGE-M3。R4-06 五道已调权开发题的首位及前三命中均从 3/5 到 5/5，按实际目标函数核算。此处衡量召回，不计作成功修复。

**执行。** [决策流程](../../../aetheros/history/repair_v2.py)在推理前写启动标记，按步保存回执，重放时重新生成提示与引用。[只读通道](../../../aetheros/history/evidence_read.py)在本机完成排名后，仅把选中片段投影到 MCP，校验每块字节和批准记录。[补丁校验](../../../aetheros/history/patch_v2.py)要求锚点唯一、可编译、存在实质变更，且函数外语法树保持不变。允许有边界的缩进校正、复用只读属性、循环内纯条件跳过和已有返回构造器的受限参数编辑。结构检查不能代替沙箱。多文件、改导入和任意副作用编辑仍受限。

## 与正式成绩隔离的两项验证

1. **N3 原始回答复验。** [新增规则](../../../aetheros/history/recursive_edit.py)只接受原函数直接调用自身时，交换恰好两个既有位置参数名。校验作用域、调用、引用和候选全部字节，其他改动均拒绝。[专用复验入口](../../../scripts/aetheros_swap_review.py)锁定该位置第一次编辑回答及原评分摘要，未经再次推理。只用测试通过和新副本复验判定表现，另核对候选与修复版模块逐字节相同。规则是在看过结果后加入的，不替换冻结入口。
2. **humanize #318 开发探针。** 重用 [R4-06 已选的函数](../r4-06/partial/fixed.json)，独立使用[入口判断编辑器](../../../aetheros/history/entry_guard.py)。模型给出 `if len(items) == 0: return ''`，宿主仅在文档字符串之后插入该分支，核对其余语法树不变。一次调用输入 358、输出 15，共 373 Token。[上游检查 8/8、独立检查 6/6，新副本复验一致](guard/report.json)。这是定向开发验证，没有重新评测旧实验或改写旧统计。

这两项均通过专用入口运行。要衡量放宽规则或短格式对成功率的提升，需在新题中事前冻结新策略再对照。

## 离线复算与复验

在仓库根目录用 Python 3.12 或 3.13 运行。前两条命令仅依赖本目录与标准库，会校验三件套、复算得分和用量、生成可直接打开的 HTML 与带表头的 CSV。使用未占用的输出文件名。

```bash
e=docs/evidence/r4-07
index=44945155512ced883c018034e45c344a668af92c41307fb130d995bd28bc83da
python -IB "$e/recount.py" --index-sha256 "$index"
python -IB "$e/render.py" --index-sha256 "$index" --html traces.html --csv positions.csv
```

若已有包含三个父提交及修复提交的本地 ComfyUI Git 仓库，将 `COMFY` 指向该目录。下面的回放会重新生成检索结果、MCP 投影、提示、受限补丁和临时 Git 树，校验每份批准与判题观测。将 `replay` 改为 `verify` 可用预装的断网测试镜像重新执行收到候选的两套检查，不会重新推理。固定摘要保证文件一致性，不能独立证明原始运行环境。

```bash
cli=scripts/aetheros_repair_study.py
python -IB "$cli" replay --repo "$COMFY" \
  --plan "$e/plan.json" --plan-sha256 5a4be36a3932ab57711ee9d1d0c66a27313185b51f4fe068542e936a85eede31 \
  --batch "$e" --batch-sha256 be972c04b24d43a419e60c3cf09c240ad2ab0ef7636f607f9e57d8a945490e71 \
  --report "$e/report.json" --report-sha256 60b9570587832cfdfc31d59c77909804101b053ed289ac059cbbdca7260e614f
```

离线准入可用 `python -IB "$cli" admit --repo "$COMFY" --controls new-controls` 重测父版与上游修复版。重新采集的运行 ID 和耗时会变化。开发集的 `REPOS` 是含三个裸仓库的[缓存目录](../r4-04/README.md#离线复验)。

```bash
python -IB scripts/aetheros_function_recall.py --repos "$REPOS" | cmp - "$e/development.json"
python -IB scripts/aetheros_reference_scope.py --repo "$COMFY" --index-sha256 "$index" | cmp - "$e/scope.json"
python -IB scripts/aetheros_guard_demo.py replay --repos "$REPOS" --dir "$e/guard" \
  --sha256 fa3f2100d5a6864bbb8a9086f30ee93aeb3985b332f616faf57ded44a3ef5e36 \
  --report-sha256 2a9345ddf3e68876b4e671c975ed118a3f6e67da719bffb111b3e851bec29695
python -IB scripts/aetheros_swap_review.py replay --repo "$COMFY" --dir "$e/swap" \
  --candidate-sha256 07e820e3af5603b6261cd7abde460c9e327506dc820b1e4ffb79059dd45da27d \
  --receipt-sha256 3be4f9b954363da2b9d36678bd40fcf00a8537f46be0024988e6f2886865c203
```

在新目录中使用 [CLI](../../../scripts/aetheros_repair_study.py) 的 `generate` 会启动本地推理，`judge` 会执行临时应用和隔离判题。两者均不属于只读复算。模型、镜像和私有读日志不在公开材料内。
