# R5-06　面向 Python 函数的语义编辑与验收

## 使用

沿用 [R5-05 的工单格式](../r5-05/README.md)。需要本地 Git 历史、本地 BGE-M3、Qwen3 8B 和已安装的隔离执行镜像。把下列路径替换为本机路径。输出目录必须尚未创建。公开输入来自 [packaging 示例](../r5-03/direct/tickets/F01.json)。这里给出两条独立检查示例，完整演练使用了八条。

```json
{
  "source": "/path/to/packaging.git::28c1a05d571d15a3c54c1dedc2ce0e503d486697",
  "ticket": "/path/to/F01.json",
  "output": "/path/to/new-run",
  "diagnose": true,
  "semantic": true,
  "contract": {
    "path": "src/packaging/tags.py",
    "symbol": "_normalize_string",
    "rows": [["a  b"], ["x.y-z"]],
    "after": [["value", "a__b"], ["value", "x_y_z"]]
  }
}
```

```bash
python -IB scripts/aetheros_workbench.py repair job.json
# 或在终端逐步审批
python -IB scripts/aetheros_unified.py review job.json
# 另存导出时显示的摘要，在新副本复验
python -IB scripts/aetheros_unified.py verify job.json --checksum "$SHA256"
```

每次新提案选用新目录。批量提案沿用 [R5-04](../r5-04/README.md) 的配置数组与审批流程。省略 semantic 保持旧行为。附加 selection 为 true 时改为一次模型选项决策，只有至少两个不同的静态合格候选才请求模型。附加 rules 为 true 时只使用规则，两者互斥。

## 证据链

1. 公开复现命中后，重建调用边与函数片段，核对实际输出。将变量读取、写入、定义、使用、分支约束、执行边以及失败和正常样例的覆盖记录放入证据。向模型提供有长度上限的源码、定义来源、控制依赖、实际与预期输出。模型给出的原因是待验假设。
2. [自由编辑](../../../scripts/aetheros_semantic.py)最多两轮。每轮最多执行一个候选，按顺序尝试主表达式、备选表达式和提前返回。协同模式把前两项合为一份补丁，任一部分失败就丢弃整个组合。独立 guard 仍可单独尝试。仅覆盖一个入口和一个可解析的辅助函数，可跨同包两个文件。没有任意多文件重构能力。
3. 分层检查语法、作用域、调用和副作用、回调保留、重复 AST、组合结果和执行完整性。根据反例或拒绝结果从原始快照重新生成。执行不完整直接停止。工作台在模型无公开通过项时可回退规则，来源分别标记 written、selected 和 rule。
4. 公开通过只允许进入人工审批。授权后分别跑原包公开检查、独立验收。用摘要绑定输入、模型回执、差异和交付包。临时副本中正向应用、反向应用并逐文件核对字节。原仓库不写入。

## 两项工作台演练

| 工单 | 模型来源 | 公开 | 独立 | 回滚 |
|---|---|---:|---:|---|
| [packaging 空格规范化](packaging.json)，已披露历史缺陷 | 自由生成，1 次，520 tokens | 4/4 | 8/8 | 通过 |
| [显式提示的双文件算术样例](cross.json)，合成 | 自由生成，1 次 | 3/3 | 3/3 | 通过 |

首项保留已有点号和连字符替换，新增空格替换。第二项同时修正别名调用与算术表达式。第二项另在 390px 宽的本地浏览器重走全部审批。归档只保留去除本地绑定的复核材料，不能代替带摘要的原始交付包。两项均未计入下列 40 题。

## 真实仓库开发集

复用已披露的 24 + 16 道历史任务和原有定位结果，36 题有位置。生成过程只用公开信息，按批封存后再运行保留输入与上游变更测试。历史任务已经用于调试，无法证明未见工单上的成功率。首次[试运行](pilot.json)在第 64 次请求达到单会话上限，执行 9 次，未完成。修订版按两个任务集分别启动会话，单独计分。

[自由生成逐题记录](report.json)显示，69 次请求有 38 次完整执行（55.1%，目标 70%），覆盖 25/40 题。每个请求最多记一次，格式错误、重复及被拒请求均保留在分母中。共 66,139 tokens，模型耗时合计 1,611 秒。31 次静态拒绝。执行后 20 次输出不变、7 次归类为回归、6 次结果错误、2 次运行异常、3 次公开通过。计入同时出现异常的尝试，共 9 次破坏原有正常样例。

primary F14、F21 同时通过保留检查和上游测试，修复率 2/40（5%）。primary F24 通过上游测试却未通过保留检查，不能交付。三份公开通过的补丁均为首轮生成，第二轮未带来新增修复。两道成功项也能由历史规则解决。旧 R5-03.2 自由编辑执行 23/65（35.4%），两轮提示和预算有变化，不能从执行率变化推断修复增益。下一步应优先限制反复尝试无效表达式，并在生成前比对分支条件在失败输入上的实际取值。

[选择组](choice/report.json)仅在 14/40 题有至少两个选项。14 次请求全部执行，5 题公开通过，4 题保留通过。仅 primary F19 同时通过上游测试。primary F08 和 F16 上游失败，extension F05 缺依赖，extension F16 回执无效。后两项不能视为通过。[同菜单单次对照](choice/comparison.json)固定取首项保留通过 6/14，模型 4/14，模型独有 1 题、首项独有 3 题。选择模式没有显示净增益。

历史规则组保留通过 13/40。报告中的 projected_with_old_rules 仅在本次没有公开提交且无执行中断时接入旧规则判定，属于推算。独立验收失败不允许借用规则答案。模型和旧规则的预算不同，不能据此断言稳定提升。

## 离线复核

```bash
python -ISB scripts/aetheros_semantic_score.py verify
python -ISB scripts/aetheros_semantic_score.py verify --choice
python -ISB scripts/aetheros_semantic_compare.py
python -BS -m unittest discover -s tests -p 'test_r56*.py'
```

verify 只核对归档和重算指标。具备已缓存的上游裸仓库和隔离执行环境时，用 replay 重建提示、模型回执、选项及补丁。加 --execute 复跑公开、保留和上游测试，仍不请求模型。

```bash
python -IB scripts/aetheros_semantic_score.py replay --roots "$ROOTS" --execute
python -IB scripts/aetheros_semantic_score.py replay --roots "$ROOTS" --execute --choice
```

重新生成需要隔离副本和全新输出目录。运行 scripts/aetheros_semantic_study.py "$ROOTS" "$OUT"，再用评分脚本 seal --folder "$OUT" 与 score --roots "$ROOTS"。选择组各步追加 --choice。归档排他写入，已有证据不能原地覆盖。
