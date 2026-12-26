# R4-19 · 从工作台到评测的同一条修复路径

本轮解决两个复现问题。过去工作台会解释跨文件导入别名，R4-18 的评测没有这一步。统计上，模型请求、提出编辑、运行补丁和修复任务也容易混在一起。现在工作台和新评测调用同一个策略，事件记录可以逐题复算。

**R4-18 的独立通过数仍为 2/12。** 这 12 题已转为开发集。新登记的 41 项仅通过静态筛选，正式准入 0 题。没有新盲测成绩、真人试用或专用 Coder 对照结果。

## 19A · 复核原始分母

[基线 334c721](https://github.com/volcano-code/AetherOS/tree/334c721c42c5122c4eeeb4117cf9bfdd00c33ce5) 的 [原始批次](../r4-18/frozen.json)、[独立判定](../r4-18/report.json) 和源码指纹保持不变。[复算器](../../../aetheros/history/nineteen_audit.py) 校验已发布的摘要，再重新核对位置、公开结果与所有保留观察，包含没有执行的题。每题每组一行，详见 [36 行及全部轮次](recount.json)。

| 同一批 12 题 | 正确定位 | 补丁逻辑执行 | 公开通过 | 独立通过 |
| --- | ---: | ---: | ---: | ---: |
| 词项检索 + 规则 | 9 | 44 | 2 | 1 |
| 混合检索 + 规则 | 10 | 50 | 2 | 1 |
| 混合检索 + Qwen3 8B + 规则 | 10 | 45 | 3 | 2 |

- 模型组 42 次请求包含 11 次诊断和 31 次编辑。26 次编辑没有进入执行，含编译失败 7 次、重叠编辑 4 次、受限查找 4 次、重复语法树 3 次、未知名称 3 次、输出截断 2 次，另有 3 次其他拒绝。
- 模型补丁执行 5 次，涉及 E04、E05、E06、E11。前 3 题共执行失败 4 次，后续模型编辑独立挽回 0/3。另有 40 次规则执行。首次模型编辑修好 E11，规则回退修好 E09。E07 公开通过但保留检查失败。模型组独立通过 16.7%，比同检索的规则组多 1 题，即 8.33 个百分点。小样本不能证明稳定增益。
- 模型输入 31,925 token，输出 5,528 token，合计 37,453 token。回执内模型耗时相加为 1,457,817 ms，未计入检索和测试。三组独立计逻辑执行，共享同题相同探测或执行请求的缓存。诊断、静态拒绝与未验证提案均不算执行。中断执行消耗预算并单列错误。
- 原版完整离线复验重做父版与修复版差分、BGE-M3 检索、MCP 取证和独立判定，复用已封存的模型回复。新版 [开发集回放](replay.json) 消费全部 42 条原回执，原有 12 题均无需额外别名提示。对于新增别名行为，用下面的合成仓库单独验证。

## 19B · 统一决策、分离授权

[共用入口](../../../aetheros/workbench/grounded_revision.py) 在公开输入上完成定位，定位后解释调用方导入别名，再调用既有的完整语句编辑、执行反馈、替代方案和规则回退。每组最多探测 8 个函数，执行 6 个不同候选。模型最多 1 次诊断、3 次编辑，每次最多 384 个输出 token。首次通过公开样例就停止。定位失败不启动模型。无样例时只允许静态提案。

工作台「本地仓库修复」默认使用「完整语句」模式。工作台保存审批、回执与差异，测试仍需单独批准。重启可恢复提案。版本变化、决策或事件被替换、重复请求以及过期审批都会被拒绝。历史任务保留原记录，旧版待审提案需重新生成。[三组评测](../../../aetheros/history/nineteen.py) 使用相同的策略和预算，公开命令只接收问题与样例，不接收评分器、目标文件或保留样例。R4-18 的原版复验入口继续服务历史记录。

**[7 组固定回复](parity.json)** 覆盖别名协同、无样例、重复编辑、静态拒绝后纠错、截断后规则回退、无定位、实际值矛盾。逐组比对输入、定位、工具证据、逐轮提示、补丁、拒绝原因和计数。位置与工具证据分别计算摘要。时间和会话随机值不影响决策匹配。[入口与审批测试](../../../tests/test_nineteen_policy.py) 同时比对实际提示和补丁文本。

**[工作台回执](workbench.json) 与 [评测回执](evaluation.json)** 来自同一个合成订单仓库的两次独立本地推理。Qwen3 8B 识别 `fee as cost`，同时修改 `orders.py` 和 `fees.py`。两边各 1 次诊断、1 次编辑、504 token，补丁一致。工作台经脚本批准，隔离测试从 0/2 到 2/2。评测只检查公开样例。联调用例和调试重跑均不计入盲测。

## 19C · 开发集冻结与盲测储备

[开发清单](development.json) 固定四仓 12 题的顺序、两版提交、问题、适配器、33 个公开样例及 102 个保留样例的指纹。E01–E12 今后仅作开发和回归。此前各轮已揭晓的任务也纳入排除范围。

先提交 [预登记 2331095](protocol.md)。首轮单文件筛选只有 19 项，随后提交 [静态筛选补充 424a12b](reserve-addendum.md) 再扩大到已合并的提交与多文件修复。[筛选器](../../../aetheros/history/nineteen_pool.py) 仅读本地公开 Git 历史，核对两版文件、可索引函数和语法树变化。历史查重检查两版提交前缀、目标名、可取得的改动指纹、同仓事项编号和相似题面。题面过滤使用去停用词后词集的 Jaccard 相似度，阈值 0.70。仍需人工排查语义近似及多处改动，无法排除模型预训练接触。

| [静态储备](pool.json) | 受控候选 | 每仓最多 8 项后 | 原生测试线索 |
| --- | ---: | ---: | ---: |
| ComfyUI | 24 | 8 | 4 |
| AutoResearchClaw | 5 | 5 | 1 |
| academic-research-skills | 4 | 4 | 1 |
| colmap | 1 | 1 | 0 |
| CLIP | 1 | 1 | 0 |
| **合计** | **35** | **19** | **6** |

- 总量达成 36 项静态储备目标。受控题还需至少 5 项来自 ComfyUI 以外的合格候选，正式复现后缺口可能扩大。7 项涉及多文件或多目标，需要单独复核。Hermes 缓存为部分克隆，本轮跳过。alembic 和 RoboGrammar 未产生合格候选，另一个预选来源 lietorch 未通过本地 Git 读取检查。
- 6 项原生线索只确认两版共有符合工作台路径要求的测试文件，目标为顶层函数。能确认同次修改此类测试的有 0 项，父版测试直接引用目标名的有 0 项。全部需要核对真实依赖和测试覆盖。
- **正式准入 0 项。** 静态筛选没有执行候选代码，也未让待评模型或检索器接触新题。正式盲测前需另批补齐缺口，核对业务契约，在断网隔离环境复现父版失败、修复版通过，独立判题器应拒绝近似错误补丁。受控题至少 3 个输入区分两版，另留至少 5 个独立样例。原生题需要仓库测试。未满足条件前不启动正式盲测。
- [资源盘点](resources.json) 已核验本地 Qwen3 8B、BGE-M3 及推理、检索、测试、MCP 所需镜像。未发现可用 Qwen Coder 权重。本轮没有外部下载和付费调用。

## 离线复核

从项目根目录运行。第一组使用 Python 3.12 或 3.13 标准库和已提交文件。单元测试还需要本机 Git。

```bash
python -IB scripts/aetheros_nineteen.py check
python -B -m unittest discover -s tests -p 'test_nineteen*.py'
```

有四个历史仓库时可重新构造全部决策。路径末段与仓库名一致，可带 `.git` 后缀。`verify` 还需要预装的本地镜像、BGE-M3 和隔离执行环境。以下复核均不重新生成模型回复。

```bash
roots=(/path/to/ComfyUI /path/to/CLIP /path/to/AutoResearchClaw /path/to/academic-research-skills)
python -IB scripts/aetheros_nineteen.py replay "${roots[@]}"
python -IB scripts/aetheros_eighteen.py verify "${roots[@]}"
python -IB scripts/aetheros_nineteen.py inventory
```

下列两条命令会实际使用本地 Qwen3 8B、BGE-M3 和断网容器。请使用可信 Git 提交、无敏感信息的公开样例和全新的输出路径。`smoke` 自建合成仓库并模拟明确的测试批准。`evaluate` 不执行仓库测试，不写回仓库。样例文件只允许 `issue` 和 `examples`，如 `{"issue":"add_units should add extra to current","examples":[{"args":[3,2],"actual":1,"expected":5}]}`。

```bash
python -IB scripts/aetheros_nineteen.py smoke --output /tmp/r419-new-smoke
python -IB scripts/aetheros_nineteen.py evaluate /path/to/repo /path/to/public-ticket.json --output /tmp/r419-new-decision.json
```

私有登记与参考记录分文件保存，位于仓库外。`roster.json` 仅含编号、用途、上游、父版和加盐的参考摘要。`references.json` 单独保存来源版本和参考记录。Git 仅发布两份清单的摘要和分布。保管者可以用未改变的来源和原始文件重新验证。`sources.json` 是 `SOURCES` 中各上游名称到本地仓库目录的映射。`reserve` 仅用于另建批次，要求新的私有目录和汇总文件，每批独立生成随机盐。

```bash
python -IB scripts/aetheros_nineteen.py verify-reserve \
  --sources "$PRIVATE/sources.json" --private "$PRIVATE" \
  --summary docs/evidence/r4-19/pool.json
```
