# 从一份问题单生成待审补丁

[补丁预览入口](../../../../../scripts/aetheros_causal_propose.py)把模块常量恢复和表达式编辑组合到一条命令里。它只读本地 Git 提交，只执行公开样例。你可以检查建议、带走证据，再重新执行。需要审批、分区验收和回滚时，请使用[工作台](../../workbench/README.md)。工作台和独立评测各自保留当时的策略版本。

[六份普通问题单的独立验证](../../direct/README.md)分别运行纯规则与本地模型路径。每份问题单只有问题描述和示例。可用[逐题对照页](../../direct/report.html)分辨哪一步未能修好，查看已提交的补丁是否在实际包中仍然通过。

## 已运行的真实例子

[boltons 的问题单](ticket.json)描述了单位换算的边界错误。1024 字节应输出 `1K`，1048576 字节应输出 `1M`，1023 和 0 的格式要保持不变。

使用原始父版重新检索，4 次公开探测后定位到 `bytes2human`，恢复模块中的 3 行常量声明。规则将 `abs_bytes <= next_size` 改为 `abs_bytes < next_size`，首轮通过 4 个公开输入。另行执行的上游测试文件为 `tests/test_strutils.py`。父版通过 16/17，规则补丁和上游修复版各通过 17/17。原有 16 个通过项仍然正常，唯一新增通过项是 `test_bytes2human`。

[补丁](rules/proposal.patch) · [定位与执行证据](rules/evidence.json) · [三次上游执行](rules/native.json) · [较早的工作台演练](../../workbench/modules/README.md)

第二次从相同父版独立运行[带模型的流程](adaptive/evidence.json)。本地 Qwen3 8B 使用 660 token，推理用时 44.17 秒。模型把 `if` 语句放进表达式位置，首稿在执行前被拒。第二轮由规则提交[相同的修改](adaptive/proposal.patch)，[重新运行上游测试](adaptive/native.json)仍为 16/17、17/17、17/17。这个例子由规则完成修复，模型没有额外贡献一题。

这是已经披露过的题目。上游执行在单独的临时快照中进行。没有向原仓库写入修改，也没有生成工作台审批记录。

## 生成器为什么要单独观察

[独立组 A 的 F07](../../holdout/README.md)在三轮预算内没有修好。已知位置回归能识别第一次修改使异常从函数内第 43 行移至第 46 行，但普通循环策略拒绝改变后一个比较。为核实这个失败原因，在单独的命令行预览里使用[同一问题和输入](iterator/ticket.json)，重新从父版本检索。语句位置、上游补丁和保留答案没有交给定位器。

1. [第一次运行](iterator/literal.json)的相似度排名首位就是目标函数。运行环境把输入嵌入 Python 源码，字符串常量可能指向同一对象，父版恰好得到正确结果。系统没有复现报告中的异常，因此不生成补丁。
2. [第二次运行](iterator/evidence.json)在调用前用 JSON 重新构造参数，父版重现 3 个 `TypeError`，一个有限计数输入仍正常。两次运行的向量分数一致。前三次修改仍失败。第二轮和第三轮修改没有覆盖最初观察到的异常转移。
3. [有限前缀模式](../../../../../aetheros/workbench/causal_iterator.py)允许额外一次纯规则组合。需要第一处和新抛错位置使用同一个参数、同一个字符串，并在有限次数输入上观察到正常停止。循环必须先产出值再推进计数。系统从父版重新构造[两个运算符的修改](iterator/proposal.patch)，核对函数和完整模块语法树，只接受全部公开输入重跑通过的结果。
4. [专项复核](iterator/checks.json)中，修改通过 4/4 公开输入和原先的 7/7 保留输入。父版、候选和上游修复版分别通过原有的 3 项迭代工具测试。这些测试没有复现原问题，仅提供回归检查。首次复核错误地把提交标识与源码摘要作比较，未接收结果。修正摘要类型后，复用同一份补丁重新执行了检查。

该题已公开并用于调试，专项复核额外使用一次执行，与原先的独立成绩分别记录。这个规则只覆盖有明确模式参数和有限计数对照的部分生成器。输入通过 JSON 重新构造也不能保证所有值都具有不同的对象身份。

## 先复验已有结果

第一条只使用归档。第二条需要已有的 boltons Git 历史，第三条还需要本机已经准备好的执行镜像。最后两条分别核对生成器归档和重新执行公开输入、保留输入及上游测试。这些命令都不会启动向量或生成模型。

```bash
python -ISB scripts/aetheros_causal_example.py
python -ISB scripts/aetheros_causal_example.py --root "${BOLTONS:?本地 boltons.git 目录}"
python -ISB scripts/aetheros_causal_example.py --root "$BOLTONS" --execute
python -ISB scripts/aetheros_causal_iterator.py
python -ISB scripts/aetheros_causal_iterator.py --root "$BOLTONS" --execute
```

## 用自己的项目试一次

仅对有权使用的 Python 项目运行。使用包含已提交代码的本地 Git 目录、完整的 40 位提交号和预先准备好的本地 BGE-M3 及隔离执行环境。默认的模型模式还需要固定版本的 Qwen3 8B。缺少依赖时停止。脚本没有云端后备服务。

对于返回迭代器的函数，每个例子都填写整数 `take`，范围为 1 到 16，表示最多取多少个元素。实际值与预期值都写成列表，发生异常时用 `actual_error` 代替实际值。首次执行会在调用前重新解析 JSON。该模式最多三次常规尝试，满足上一节的条件时另有一次组合规则。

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

## 复核被拒或部分有效的候选

在普通问题单的 `propose` 命令上加 `--refine`，即可启用 `--investigate` 和[执行证据复核](../../transfer/review/README.md)。仍然每次使用新的输出目录。和迭代器的 `take` 不能同时使用。

- 在原三次编辑与最多一次追加诊断编辑之后，最多再执行一份修改。复核本身不会产生模型请求。加上 `--rules-only` 时整个过程都不请求语言模型。
- 已有公开通过项、定位未确认、上次执行没有完整返回或没有适用证据时不会再改。终端的 `refinement` 记录实际尝试的复核类型，空值表示没有执行。先前被误拦但原样保留的模型表达式仍标为模型编写。
- 加上 `--explain` 可以看到修复依据。复核时用原始摘要执行 `verify`，程序自动使用保存在记录里的策略版本。

## 查看自己任务的执行路径

在原来的复核命令上加 `--path-report`，复核通过后会在原输出目录新建 `paths.html`。无需模型，也不会把本地任务加入评测记录。只有加上 `--execute` 才会重新运行公开样例。页面含有原始函数、执行过的编辑和公开输入值，请只在获准的本机查看。脚本拒绝覆盖已有页面。保存报告时请同时保留终端给出的摘要。

```bash
python -ISB scripts/aetheros_causal_propose.py verify "${args[@]}" \
  --digest "${DIGEST:?先填写原始摘要}" --path-report
```

- 选择一个输入，再切换版本。父版与最后一份取得完整执行记录的编辑比较，每份编辑分别与父版比较。临时探测会单独显示。不能复现时，页面只报告停止原因。
- 选择上一步、下一步或回看按钮。回看会定位到同一条路径中一个具体步骤，便于区别循环中同一行的多次执行。条件头和取值语句之间可能有其他操作。回看只能提供线索，无法读取未记录的变量值。
- 未执行的编辑只在下方决策列表中出现。审阅修改时，留意候选是否新增了失败、是否只是让异常转移到下一行。公开输入全部通过后仍需独立验收。

## 跟踪一次失败后的补救

普通函数的问题单还接受 `expected_error` 作为预期异常类名，与 `expected` 二选一。若要查看每轮编辑来源、相对行号、修好的输入数量和新增失败，添加 `--explain`。额外的分支诊断需在 `propose` 时指定 `--investigate`，不与迭代器的 `take` 混用。诊断的输入、结论与正式补丁分开记录。复核时按原记录的策略版本执行。

以下示例重跑[缺省数字的内部函数问题](../followup.md)，从父版生成候选，不写回该仓库。需要将 `PACKAGING` 设为本地 packaging 仓库目录。

```bash
src="$PACKAGING::edb18dd900f78c8c97bd0d792ef8e98088b6d20e"
task=docs/evidence/r5-03/search/preview/number/ticket.json
args=(--source "$src" --ticket "$task" --output "$(mktemp -d)/result" --explain)
python -ISB scripts/aetheros_causal_propose.py propose "${args[@]}" --investigate --rules-only
```

这个例子中两个普通候选都失败，诊断后生成的补丁通过了内部函数公开输入。真实类的入口还要另行检查。删去 `--rules-only` 时会调用本地 Qwen3 8B。启用诊断后最多多做两次临时探测，以及一次额外编辑。没有可用的取证结果就停止。
