# 从一份问题单生成待审补丁

[补丁预览入口](../../../../../scripts/aetheros_causal_propose.py)把模块常量恢复和表达式编辑组合到一条命令里。它只读本地 Git 提交，只执行公开样例。你可以检查建议、带走证据，再重新执行。需要审批、分区验收和回滚时，请使用[工作台](../../workbench/README.md)。工作台和独立评测各自保留当时的策略版本。

## 已运行的真实例子

[boltons 的问题单](ticket.json)描述了单位换算的边界错误。1024 字节应输出 `1K`，1048576 字节应输出 `1M`，1023 和 0 的格式要保持不变。

使用原始父版重新检索，4 次公开探测后定位到 `bytes2human`，恢复模块中的 3 行常量声明。规则将 `abs_bytes <= next_size` 改为 `abs_bytes < next_size`，首轮通过 4 个公开输入。另行执行的上游测试文件为 `tests/test_strutils.py`。父版通过 16/17，规则补丁和上游修复版各通过 17/17。原有 16 个通过项仍然正常，唯一新增通过项是 `test_bytes2human`。

[补丁](rules/proposal.patch) · [定位与执行证据](rules/evidence.json) · [三次上游执行](rules/native.json) · [较早的工作台演练](../../workbench/modules/README.md)

这是已经披露过的题目。上游执行在单独的临时快照中进行。没有向原仓库写入修改，也没有生成工作台审批记录。

## 先复验已有结果

第一条只使用归档。第二条需要已有的 boltons Git 历史，第三条还需要本机已经准备好的执行镜像。三条命令都不会启动向量或生成模型。

```bash
python -ISB scripts/aetheros_causal_example.py
python -ISB scripts/aetheros_causal_example.py --root "${BOLTONS:?本地 boltons.git 目录}"
python -ISB scripts/aetheros_causal_example.py --root "$BOLTONS" --execute
```

## 用自己的项目试一次

仅对有权使用的 Python 项目运行。使用包含已提交代码的本地 Git 目录、完整的 40 位提交号和预先准备好的本地 BGE-M3 及隔离执行环境。默认的模型模式还需要固定版本的 Qwen3 8B。缺少依赖时停止。脚本没有云端后备服务。

问题单只接受 `issue` 和 `examples`。每个例子传入位置参数、父版的实际值或异常类名，以及预期返回值。最多八个例子，至少一个会失败。建议保留一个应继续通过的正常输入。入口不接受任意测试代码、命令或仓库地址。下例使用已有的公开样例。

```bash
preview=docs/evidence/r5-03/search/preview
src="$BOLTONS::8a2a93d8213e1fa4da30c8167ab1a18caad17a17"
out=$(mktemp -d)/result
args=(--source "$src" --ticket "$preview/ticket.json" --output "$out")
python -ISB scripts/aetheros_causal_propose.py propose "${args[@]}" --rules-only
```

去掉 `--rules-only` 可以让模型先写表达式，再结合公开反例或静态拒绝原因纠错。每次需要新的输出目录。将终端中的 `digest` 单独保管。证据包含源码相关信息、执行路径、样例输出和模型回复，放在项目目录外，检查后再决定是否可以分享。

- `review` 表示已生成 `proposal.patch`，通过本次公开检查，仍需审阅。
- `not_reproduced` 表示公开探测没有重现父版行为。
- `no_candidate` 或 `no_patch` 表示没有可用候选或全部尝试均未通过公开检查。目录中只保留证据。
- `origin` 区分规则和模型编写。令牌与耗时描述原始推理。复算时不会重复计费。

```bash
python -ISB scripts/aetheros_causal_propose.py verify "${args[@]}" --digest "${DIGEST:?先填写原始摘要}"
python -ISB scripts/aetheros_causal_propose.py verify "${args[@]}" --digest "$DIGEST" --execute
```

不带 `--execute` 会重建排序、定位、模型请求和补丁，核对记录。加上后还会重新执行父版与候选的公开样例。两种方式都复用原始向量分数和模型回复。摘要用于检查内容一致性，不能代替独立验收。
