# R5-09 · 从 Issue 定位到多候选修复

**六仓十题，复现并定位 9 题。冻结环境中协同与规则均修复 2 题。** 补齐离线依赖后，模型额外解决 packaging 的一题。只有一次独有胜利，无法证明稳定增益。

| 策略 | 实际执行候选 | 执行过编辑的题数 | 多候选题数 | 公开通过 | 保留输入通过 | 冻结严格通过 | 补验后合计 |
|---|---:|---:|---:|---:|---:|---:|---:|
| 纯规则 | 12 | 5 | 4 | 2 | 2 | 2 | 2 |
| Qwen3 8B | 15 | 8 | 5 | 1 | 1 | 0 | 1 |
| 协同 | 20 | 8 | 7 | 3 | 3 | 2 | 3 |

[逐题结果](cases.md) · [主批次](report.json) · [补验回执](pylock.json) · [纠错实验](retry-report.json) · [工作台记录](workbench.json)

## 如何理解结果

- 从本地 Git 历史选取六个 Python 仓库的十个新修复，按提交与 Python 补丁标识查重。按提交描述和父版代码整理 Issue，预先编写复现适配器。修复端拿到描述、公开输入与实际和期望值，未指定目标路径或函数。隐藏位置、保留输入和上游测试用于封存后验收。样本构造者接触过历史信息，未验证模型预训练污染。此处只检验有复现适配器的历史缺陷，真实用户自由提交仍待验证。
- 先对函数排序，再对前八个候选逐个复现。T01 未复现仍计入分母。其余九题共享九次本地模型响应，合计 8,336 token，模型用时约 192 秒。纯模型执行率按全部任务为 8/10，按发起请求为 8/9。T07 未产生可执行补丁。本机没有编程专用权重，本轮未部署或评价专用模型。
- 每组每题最多执行三个候选。规则从源码派生边界等变体，模型生成主方案、备选或协同修改。协同组交替使用两个来源，经语法树去重，每次从原快照执行。只在公开通过者中按改动文件数、行数、字符数和顺序择优。执行不完整时拒绝提交。候选上限相同，实际执行量和计算成本不同。
- 严格通过要求位置匹配、保留输入通过和上游变更测试通过。T09 和 T10 均由规则解决。T06 的模型补丁通过保留输入，但原镜像缺少 tomli_w。另用本机 tomli_w 1.2.0 对四方等量补依赖，核对镜像和源码摘要。父版五例一败，参考版和两份模型来源补丁均五例全过。补验后协同相对规则一胜零负，双侧精确符号检验 p=1。补验保留独立记录，不回填冻结结果。
- 观察公开结果后，在开启保留答案前另做反馈纠错。仅对未通过且可继续的任务追加最多三个候选，排除重复假设。规则和协同累计执行 18 和 29 个候选，新增六次本地模型调用，均未新增通过。优先排查 T02–T05、T08 的语义错误，并单独处理 T01 复现和 T07 编辑失败。
- 工作台另用已有 packaging 示例验证审批、导出与回滚。三个候选中模型胜出，公开 4/4、独立 8/8。该示例不计入盲测。

## 本地使用和复核

在 R5-06 工作台任务中启用 `diagnose`、`semantic` 和 `portfolio`，按需启用 `portfolio_retry`。关闭旧策略开关 contrast、intervention、selection、refine、branch_diagnosis。用 rules 切换纯规则组。仓库根目录执行以下命令。

```bash
python -IB scripts/aetheros_workbench.py repair job.json
python -ISB scripts/aetheros_portfolio_score.py verify
python -ISB scripts/aetheros_portfolio_followup.py verify
python -ISB scripts/aetheros_portfolio_report.py --check
(cd docs/evidence/r5-09 && sha256sum -c SHA256SUMS)
python -BS -m unittest discover -s tests -p 'test_r59*.py'
```

有六仓裸库、本地隔离镜像及离线依赖目录时可重新执行。ROOTS 指向裸库父目录，DEPS 下须有 tomli_w 源码。以下命令重放已有模型回执。答案现已发布，重复运行只算回归。

```bash
python -IB scripts/aetheros_portfolio_score.py replay --roots "$ROOTS" --execute
python -IB scripts/aetheros_portfolio_pylock.py "$ROOTS" "$DEPS"
```
