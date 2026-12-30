# R5-04　统一提案、验收和交付

三个入口都经过 [Session](../../../scripts/aetheros_unified.py) 和 R5-03.6 的 `propose --refine` 或同一引擎的 `verify`。普通问题单支持本地 Qwen3 8B 加规则或纯规则、表达式编辑、分支探测和候选复核。保留原工作台历史模式。新工作台从原启动程序的 `repair` 子命令进入，是独立本机会话，与旧版登录和队列分开。关闭会话即丢弃未完成的批准。

## 先用已知样例复验

使用 Python 3.12 或 3.13，从仓库根目录运行。需要本地已有的 packaging.git、boltons.git 和 click.git 历史，以及已准备的原包测试镜像。生成示例目录不会运行模型。请保护配置、交付包和本机控制台链接，勿将私有样例加入版本库。

```bash
d=$(mktemp -d)/review
python -IB scripts/aetheros_unified_examples.py "$HISTORY" "$d"
python -IB scripts/aetheros_unified.py propose "$d/F01.json"
python -IB scripts/aetheros_unified.py batch "$d/batch.json"
python -IB scripts/aetheros_unified.py grade "$d/batch.json"
python -IB scripts/aetheros_workbench.py repair "$d/F01.json"
```

浏览器打开终端打印的本机地址。授权回放后核对差异，分别批准公开与独立测试，再导出。保存页面提供的 SHA-256。点击复验与回滚会从交付包重建补丁，在临时副本执行正向与反向应用，逐字节核对恢复结果，再用修改后的源码快照执行两套原包检查。原 Git 仓库始终只读。终端交互可改用下列第一条命令，同一目录不允许覆盖已有交付包。第二条用于验证已导出的包。

```bash
python -IB scripts/aetheros_unified.py review "$d/F01.json"
python -IB scripts/aetheros_unified.py verify "$d/F01.json" --checksum "$CHECKSUM"
```

`batch` 只生成或回放。显式运行 `grade` 表示授权批量执行两类检查，先完成所有提案，再测试公开通过的候选。两种模式均禁止自动交付。失败位置保留在分母。正式盲测仍需另外冻结名单、隔离判题和封存提交。

## 换成自己的仓库

复制生成的 `live.json`，填写本机 Git 目录加 `::完整提交号`、普通问题单文件及仓库外尚不存在的输出目录。按 [格式示例](../r5-03/direct/tickets/F01.json)填写公开问题。另由验收方配置 `contract.path`、模块级函数 `symbol`、独立位置参数数组 `rows` 和对应的 `after`。期望格式为 `["value",结果]` 或 `["error","异常类名"]`。验收配置不传给定位或生成器。独立参数不得与公开样例重复。

无 `digest` 时执行新推理，需本机已准备好的 BGE-M3 和 Qwen3 8B。设置 `"rules":true` 只跳过生成模型。已有提案可在配置中补上首次返回的 `digest` 后进入复核。输入、策略证据、仓库提交、补丁或验收约定变化均须重新开始。单机可信操作员负责配置，交付摘要应在本地另存，不能代替身份签名。

## 验证结果

[执行与交付摘要](results.json) · [回归测试](../../../tests/test_r54_unified.py)

| 已公开的历史缺陷 | 本轮重新生成 | 原包公开 | 独立 | 浏览器脚本审批、交付和新副本恢复 |
|---|---|---:|---:|---|
| packaging 空格规范化 | 本地 Qwen3 8B 首稿，1 次请求、407 token | 4/4 | 8/8 | 通过 |
| boltons 单位边界 | 混合检索加规则，0 次生成请求 | 4/4 | 3/3 | 通过 |

浏览器审批复用本轮生成的两份提案。额外将 packaging 一个保留预期故意写错，公开通过，独立失败，未产生交付包。另用旧 D 组 6 份封存提案分别从浏览器、单题命令和批量入口回放，摘要、候选来源、计数和状态逐题相同。1 份通过原包独立检查、3 份无补丁、2 份未复现。旧成绩不变。

这两例是已知题的工程演练。没有真人试用、未知缺陷新成绩或完整上游 CI 结论。新流程目前只验收可用 JSON 参数调用的 Python 包模块级函数和单文件补丁。原有复杂编辑与迭代器模式仍保留原入口。本轮验证全程离线，未调用付费 API。
