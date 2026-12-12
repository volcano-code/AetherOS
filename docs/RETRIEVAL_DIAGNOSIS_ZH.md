# 90 秒复盘两次漏检

[打开交互演示](evidence/r2-01/walkthrough.html) · [含演示与复算命令的固定版本 5d5f94f](https://github.com/volcano-code/AetherOS/tree/5d5f94fdd4d54829211076b8abbdb05a955a9ab5)

在源码目录中直接用浏览器打开 `docs/evidence/r2-01/walkthrough.html`。也可以从 GitHub 下载源码并完整解压，保留两份历史回放的相对位置。页面不发起外部请求。下文提供同样的逐步解读。

**只留两条引用，精确率升到 50%，却算不出商务舱的行李费。** 另一个例子更棘手，三种方法的候选里都没有答案。一个需要改善排序，另一个需要让更多相关片段进入候选集。

[审批与拒绝回放](evidence/phase1-9/replay.html) · [逐题检索报告](evidence/phase1-10/report.html) · [公开快照](../evals/retrieval/v1.json) · [原始记录](evidence/phase1-10/comparison.json)

## 0–35 秒　为什么第三条不能删

在逐题报告中选择「符号」与「行李计费」。`baggage` 需要计算商务舱托运三件行李时的费用。

| 排名 | 位置 | 读到的内容 | 与问题的关系 |
| ---: | --- | --- | --- |
| 1 | `src/fees.py:2` | `EXCESS_BAG_FEE_CENTS = 3200` | 每件超额费 |
| 2 | `src/fees.py:1` | `PET_FEE_CENTS = 7500` | 宠物收费，与本题无关 |
| 3 | `src/allowance.py:1` | `FREE_BAGS` 中商务舱为 2 | 免费件数 |

第三条给出了关键的减数。三件减去两件免费额度，预期收费 3,200 美分。下面的统计只截短上轮实际放入上下文的排名，保留顺序，不重新检索。

| 每题最多保留 | 命中标注 / 返回引用 | 引用精确率 | 宏平均召回率 | 找全依据的快照 |
| --- | ---: | ---: | ---: | ---: |
| 1 条 | 5/10 | 50.0% | 40% | 3/10 |
| 2 条 | 10/20 | 50.0% | 85% | 8/10 |
| 3 条 | 11/27 | 40.7% | 90% | 9/10 |

从三条减到两条，少了七条引用，其中一条命中标注。精确率提高约 9.3 个百分点，同时有一份双证据快照只剩一半依据，宏平均召回率降低 5 个百分点。原评测在 1,200 字节上限内未发生截断，本例演示的是主动减少条数的代价。

## 35–65 秒　重新排序能找到车位容量吗

切换到「卸货车位」。`yard` 的问题里写着 `unloading slot`，源码把上限写成 `src/freight.py:1` 的 `DOCK_BAY_COUNT = 18`。17 辆车等待时仍有一个空位。查看路径、符号和 BM25 三组排名，合起来只有到车、司机和队列展示三个片段，都没有容量常量。

按每个快照的版本、路径和起止行去重，汇总三路各自的原始前三条，共 41 个候选，只覆盖 12 处标注中的 11 处，唯一未找全的快照为 `yard`。在同一批候选中换顺序无法补回缺失的片段。这个并集没有执行最终字节和条数限制，因此单独标为 `union_budget_applied=false`，不参与正式方案的精确率比较。

## 65–90 秒　如何复核这些数字

在干净的 Linux Git 检出根目录用 Python 3.12 或 3.13 运行。只用标准库和本地 Git，不需要初始化子模块、密钥、Docker、模型或私有保留题。把输出重定向到仓库外，避免新文件使工作区变脏。

```bash
python -IB scripts/aetheros_release_checks.py --include-retrieval
python -IB scripts/aetheros_retrieval_diagnosis.py
```

第一条命令在本机运行 22 个恢复与隐私检查，复算 [1.8 公开批次](evidence/phase1-8/README.md)，再核对 [1.10 清单](evidence/phase1-10/verification.json)、JSON、HTML 和 PNG 并重建检索计划。第二条命令复用同一组校验，重算表格与候选并集。若只有解压后的源码，第二条仍可运行。第一条需要 Git 工作区来确认来源。

| 核对位置 | 预期结果 |
| --- | --- |
| `version`、`status`、`source_stable` | 扩展报告为 2、passed、true。无参数时保留原版 1 及字段，不加载检索校验器 |
| `batch` | 预设回复驱动的 10 道公开题中，最终通过独立输入的为 8 道 |
| `retrieval` | 原实验的 30 次搜索、76 次读取共 106 次配对结果一致 |
| `results.symbol@2.missing` | `baggage` 和 `yard` |
| `results.union_of_three_top3.missing` | 仅 `yard` |

检查到清单或产物漂移、来源变脏或版本改变时，统一命令以非零状态退出。检索校验失败只输出失败状态，不打印文件内容。完整性以可信的代码检出及其中固定的清单摘要为前提。

**三个版本各有含义。** `source.commit` 是当前运行检查的提交，`batch.commit` 来自批量实验，`retrieval.commit` 指向[检索实测代码 ca91164](https://github.com/volcano-code/AetherOS/tree/ca91164e61106fdb2b3991e6a3146d23bba6c24d)。`retrieval.sha256` 对应原始 comparison.json 文件字节。复算不会重新发出 MCP 调用，也不能单靠公开文件验证原始计时或本地账本。

**样本局限。** 10 份合成快照包含 8 种题面与目标文件组合，已有两组配置变体。宏平均召回率按快照先算比例再平均，引用精确率按命中总数除以保留总数。这里没有真实模型修复率数据。下一步应在独立的题族上分别检验候选覆盖、排序位置和预算内证据。
