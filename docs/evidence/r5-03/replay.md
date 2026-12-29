# 离线复核 R5-03

以下命令从 AetherOS 源码根目录运行。使用 Python 3.12 或 3.13。所有命令均复用已封存的语言模型回复。只有最后的可选向量重算需要本地 BGE-M3。未准备本地 Git 历史或测试镜像时，可以先做第一组检查。

## 仅用标准库和归档

```bash
(cd docs/evidence/r5-03 && sha256sum -c SHA256SUMS)
python -ISB docs/evidence/r5-03/recount.py
python -ISB docs/evidence/r5-03/retry/recount_retry.py
python -ISB scripts/aetheros_causal.py verify
python -ISB scripts/aetheros_causal_retry.py verify
python -ISB scripts/aetheros_causal_holdout.py verify
python -ISB scripts/aetheros_causal_search.py verify
python -ISB scripts/aetheros_causal_transfer.py verify
python -ISB scripts/aetheros_causal_refine.py verify
python -ISB scripts/aetheros_causal_integrate.py
python -ISB scripts/aetheros_causal_direct.py check
python -ISB scripts/aetheros_causal_direct_score.py verify
python -ISB scripts/aetheros_causal_tag_tests.py
python -ISB scripts/aetheros_causal_tickets.py --check
python -ISB docs/evidence/r5-03/direct/recount_direct.py
python -ISB scripts/aetheros_causal_diagnostics.py
python -ISB scripts/aetheros_causal_regressions.py
python -ISB scripts/aetheros_causal_delivery.py
python -ISB scripts/aetheros_causal_example.py
python -ISB scripts/aetheros_causal_example.py --mode adaptive
python -ISB scripts/aetheros_causal_package.py
python -ISB scripts/aetheros_causal_iterator.py
python -ISB scripts/aetheros_causal_exhibits.py
python -ISB scripts/aetheros_causal_followup.py
python -ISB scripts/aetheros_causal_compat.py
python -ISB scripts/aetheros_causal_link.py
python -ISB scripts/aetheros_causal_siblings.py
python -ISB scripts/aetheros_causal_sequence.py
python -ISB scripts/aetheros_causal_subtests.py
python -ISB scripts/aetheros_causal_alignment.py --check
python -ISB scripts/aetheros_causal_report.py --check
python -ISB scripts/aetheros_causal_smoke.py
python -BS -m unittest discover -s tests -p 'test_r53*.py'
```

- [独立复算](recount.py)不导入 AetherOS，直接检查登记摘要、回复、用量、编辑和诊断顺序、公开轨迹与保留输出。比较包含类型，整数零与布尔假不相等。还会重算新增和失去的通过项，以及上游通过数。它需要旁边的 `r5-02/blind` 与 `r5-02/extension` 中各自的 `public.json`、`controls.json`、`frozen.json` 和 `report.json`。
- [纠错与独立题复算](retry/recount_retry.py)核对候选选项、预测与实测、纠错归因、调用记录与用量。独立任务还会核对检索问题摘要、探测位置、公开和保留输入划分及答案承诺。`primary` 和 `extension` 为已知题，`holdout`、`search` 和 `transfer` 是分开的独立组。前三组核对共享首稿，后两组按轮换顺序重算三条原始路径。`transfer` 另外核对每个追加步骤的前置条件、探测结果、回执归属和新增执行。临时探测只计诊断开销。
- [普通问题单 D 的独立复算](direct/recount_direct.py)检查题面字节、两条路径的调用次数、第一次公开通过、原包中失败的输入位置和全部任务的分母。需要保留同级和上级的评测记录。打开[问题单对照页](direct/report.html)可直接查看两条路径的提案与判定，无需启用脚本。
- [项目计分器](../../../aetheros/history/causal_score.py)还会核对历史策略、源文件摘要、调用与候选选择、停止原因、重复编辑、实际失败和反例，以及两组保留判决。不要在已有发布记录上重跑登记或写入式判分命令。
- [对齐检查](alignment.md)用已存的原语句位置复算两次诊断和每轮通过数。重新计算上游语句差异需要下方的仓库历史。报告检查会重新生成内存中的逐题 Markdown 和独立 HTML，逐字节核对。浏览器测试另需本地 Playwright、Chromium 和 `AETHEROS_TEST_CHROMIUM` 指向的可执行文件。标准库模式会跳过浏览器测试。
- 这些检查能发现记录漂移，不能单凭文件证明一次模型推理真实发生。打开[离线评测页](report.html)只需浏览器启用 JavaScript。页面不访问服务，不执行任何候选代码。

## 检查安装包中的运行组件

[安装检查](../../../tests/test_r53_install.py)确认本地 Agent 可加载两种策略，检索和向量组件的文件摘要可计算，工作台包含相应界面文件。日常测试用声明的安装文件在新目录复核导入。如已有本次构建的 wheel，也可在空目录中验证实际安装内容。

```bash
target=$(mktemp -d)
python -m pip --disable-pip-version-check install --no-index --no-deps --target "$target" dist/*.whl
python -ISB tests/test_r53_install.py --installed "$target"
```

安装包不含模型、测试镜像、上游历史和大批评测记录。工作台中的历史评测页与上文的账目复核从完整源码目录运行。只看结果可直接打开单文件 HTML。

## 从本地 Git 对象还原请求和补丁

指定已经存在的六仓历史目录。下面的 Bash 命令禁止 Git 自动取回对象。缺少对象时检查会停止。

```bash
export GIT_ALLOW_PROTOCOL=file GIT_NO_LAZY_FETCH=1 GIT_TERMINAL_PROMPT=0
roots=("${HISTORY:?请先设置本地历史目录}"/{boltons,click,humanize,more-itertools,packaging,python-dotenv}.git)
python -ISB scripts/aetheros_causal.py replay --roots "${roots[@]}"
python -ISB scripts/aetheros_causal_retry.py replay --roots "${roots[@]}"
python -ISB scripts/aetheros_causal_holdout.py replay --roots "${roots[@]}"
python -ISB scripts/aetheros_causal_search.py replay --roots "${roots[@]}"
python -ISB scripts/aetheros_causal_replay.py replay --roots "${roots[@]}"
python -ISB scripts/aetheros_causal_direct_score.py replay --roots "${roots[@]}"
python -ISB scripts/aetheros_causal_regressions.py --roots "${roots[@]}"
python -ISB scripts/aetheros_causal_alignment.py --check --roots "${roots[@]}"
python -ISB scripts/aetheros_causal_exhibits.py --roots "${roots[@]}"
python -ISB scripts/aetheros_causal_patches.py --check --roots "${roots[@]}"
```

独立组 C 的[只读回放入口](../../../scripts/aetheros_causal_replay.py)在 Python 3.13 下按封存时的格式保留语法树中的空列表。直接运行原版 `aetheros_causal_transfer.py replay` 需要 Python 3.12。原始解释器默认格式的变化会影响 F04、F06 和 F10 的操作数摘要。兼容入口仍要求诊断、语法树、请求、执行和判分记录逐项一致。生成和写入式判分不能使用这个入口。

回放按每题登记的顺序还原提示和响应约束，检查请求摘要，逐一消耗封存的模型回复和执行记录，重新构造修改模块。位置复核从父版和上游修复版的源文件重新提取语句。模型推理时不提供修复版。最后一条命令会重新构造[候选差异](patches.md)，逐份核对补丁和变更文件的摘要。同一题内内容一致的候选只展示一次，来源和判定保留。

## 从代码重新执行

以下命令需要 Docker 与[本地依赖](../r4-26/local.md)。测试执行器只使用已存在的固定镜像，断网运行。沿用上一节的 `roots`。

```bash
python -ISB scripts/aetheros_causal.py replay --execute --roots "${roots[@]}"
python -ISB scripts/aetheros_causal_retry.py replay --execute --roots "${roots[@]}"
python -ISB scripts/aetheros_causal_holdout.py replay --execute --roots "${roots[@]}"
python -ISB tests/test_r53_paths.py --execute
python -ISB scripts/aetheros_causal_smoke.py --execute
```

前三条分别复验两轮回归和独立组 A。重跑候选执行、判题所需的父版、上游修复版、负对照、候选保留输入与上游变更测试。独立组还重新使用归档的向量相似度做检索和公开探测。第四条重新采集六种控制流场景的 Python 行事件。第五条从[库存示例](workbench/README.md)的差异恢复代码，复跑公开及独立仓库测试。

[表达式开发试验](search/pilot/README.md)保留了当时的八份作答和额外反例。[两个真实项目演练](workbench/modules/README.md)与[公开补丁预览](search/preview/README.md)记录的是已知题复核，分别说明了如何从父版重跑。独立组 B 的执行复核见下节。

### 复核揭晓后的追加修复

[十题复核](transfer/review/README.md)单独读取 C 组的封存作答。以下命令重建相同的模型提示、回复、追加候选、测试文件和模块。加上 `--execute` 后，第一条会重新执行新增的候选、原保留输入和相应的上游变更测试，第二条重新执行 24 个包级检查环境。两者均不发起推理。写入用的 `record`、`grade` 和 `--record` 仅用于最初的归档。

```bash
python -ISB scripts/aetheros_causal_refine.py replay --roots "${roots[@]}"
python -ISB scripts/aetheros_causal_integrate.py --roots "${roots[@]}"
```

### 复核交互页面中的七道真实题

运行 `python -ISB scripts/aetheros_causal_exhibits.py --roots "${roots[@]}" --execute`，从历史提交恢复代码片段，重建早期模型请求和额外规则，逐一重跑 B 组的 40 条和 C 组的 28 条公开执行轨迹。只重放已有模型回复。程序检查观察值、行事件和已记录的异常帧。

需要另外两份多轮回放时，指定一个尚不存在的输出目录。命令会从已揭晓的 packaging 与 boltons 任务恢复公开问题单、父版本、编辑、诊断和差异，核对后各生成一个独立页面。默认使用已有记录，加上 `--execute` 会重新执行公开样例。两种方式都不重新推理。

```bash
python -ISB scripts/aetheros_causal_exhibits.py --roots "${roots[@]}" \
  --previews "$(mktemp -d)/examples"
```

对于自有项目，请按[预览教程](search/preview/README.md)在原始回执的 `verify` 命令中加上 `--path-report`，将源码和轨迹保存在本机。

### 复核真实包调用

从独立组 B 唯一通过的封存补丁恢复文件，单独导入真实类，复跑 13 个输入和原有测试。详细范围见[独立组 B](search/README.md)。微软 Windows 相关题目使用模拟调用环境，此处的真实包复核仅针对 boltons 分位数计算。

```bash
python -ISB scripts/aetheros_causal_package.py --root "$HISTORY/boltons.git" --execute
python -ISB scripts/aetheros_causal_example.py --mode adaptive --root "$HISTORY/boltons.git" --execute
```

第二条命令复核已披露的单位换算示例，包括模型首稿的静态拒绝和后续的规则候选。

### 执行失败后的补充复核

[已知失败诊断](search/followup.md)中的七题、测试环境调整、入口与内部函数的差异，以及第二份归档名问题单分别存档。以下命令都会复用旧模型回复和向量分数。去掉 `--execute` 可以只比较代码、请求与归档记录。

```bash
python -ISB scripts/aetheros_causal_followup.py --roots "${roots[@]}" --execute
python -ISB scripts/aetheros_causal_compat.py --roots "${roots[@]}" --execute
python -ISB scripts/aetheros_causal_link.py --root "$HISTORY/packaging.git" --execute
python -ISB scripts/aetheros_causal_siblings.py --root "$HISTORY/packaging.git" --execute
python -ISB scripts/aetheros_causal_sequence.py --root "$HISTORY/more-itertools.git" --execute
```

前两条复算公开候选与兼容性复核。第三、四条各用五个版本，先构造候选，再打开相应的上游测试。两种合并修改都仅用于事后检查。最后一条在真实包中复核去掉集合转换后的排列行为。

### 单独复核子测试

补充组 F16 的测试框架会产生额外的子测试事件。用 `python -ISB scripts/aetheros_causal_subtests.py --roots "${roots[@]}"` 从封存提交恢复五个版本，分别复跑同一测试方法。对照[补充记录](retry/extension/subtests.json)核对父版本失败、测试项摘要和源文件摘要。此步骤保留原判题结果。

### 核对普通问题单和包内行为

[独立验证 D](direct/README.md)在[冻结本地预览](https://github.com/volcano-code/AetherOS/commit/c0ff5140c5c57c432573c77ec5736023dcd9e2cc)后选取新的六道历史变更。[登记提交](https://github.com/volcano-code/AetherOS/commit/3c947bf19bda73a5d94dbda5dfe32b699aa79a1c)为本组新增了公开问题单、版本号、执行程序与登记信息。生成时从该提交解出代码与公开文件，未带入历史判题材料和 Git 元数据。两条路径各自调用同一个预览入口，每个位置单独写入启动标记和完成记录。先封存全部记录再判题。

普通回放只需本地历史。完整执行还要准备下节列出的旧项目和隔离环境。两个旧版 packaging 任务需要已安装的 setuptools 68.1.2 里的 `_distutils`。本机从系统包读取，也可设置 `AETHEROS_DISTUTILS` 指向同一组源码。执行前会核对[依赖摘要](../../../scripts/aetheros_causal_contract.py)，不会下载替代文件。没有这些依赖时仍可使用本页第一组命令复算结果。

D 组 F01 另有一次补充检查。运行 `python -ISB scripts/aetheros_causal_tag_tests.py --root "$HISTORY/packaging.git" --execute`，在测试副本中移除四个变更方法都未使用的一行导入。父版和两份修改共执行十二次。原始测试缺少依赖的判定继续保留。

### 额外重算向量并核对历史任务排除

本机有完整历史时，沿用[上一阶段](../r5-02/replay.md)的八个旧项目工作副本与本项目历史。需要本地向量镜像和已安装的 BGE-M3 权重。将 `LEGACY` 设为八个副本的上级目录，`PRIVATE` 设为仓库外的私有工作目录，使用全新缓存路径。

```bash
older=("${LEGACY:?请先设置旧项目目录}"/{ComfyUI,academic-research-skills,hermes-agent,AutoResearchClaw,alembic,RoboGrammar,colmap,CLIP})
cache="${PRIVATE:?请先设置工作目录}/r5-03-check.sqlite"
test ! -e "$cache" && python -ISB scripts/aetheros_causal_holdout.py replay --execute \
  --roots "${roots[@]}" --legacy "${older[@]}" --vectors "$cache"
second="$PRIVATE/r5-03-search-check.sqlite"
test ! -e "$second" && python -ISB scripts/aetheros_causal_search.py replay --execute \
  --roots "${roots[@]}" --legacy "${older[@]}" --vectors "$second"
third="$PRIVATE/r5-03-transfer-check.sqlite"
test ! -e "$third" && python -ISB scripts/aetheros_causal_replay.py replay --execute \
  --roots "${roots[@]}" --legacy "${older[@]}" --vectors "$third"
fourth="$PRIVATE/r5-03-direct-check.sqlite"
test ! -e "$fourth" && python -ISB scripts/aetheros_causal_direct_score.py replay --execute \
  --roots "${roots[@]}" --legacy "${older[@]}" --vectors "$fourth"
```

## 生成阶段如何分离答案

首轮使用[生成前的冻结提交](https://github.com/volcano-code/AetherOS/commit/7e4545f93078c77775a4e55a482465c0932dd2b8)的 `aetheros`、`scripts` 与下列登记文件创建单独目录，不带工作仓库的 Git 元数据。

- `docs/evidence/r4-22/{development,protocol}.md`
- `docs/evidence/r5-02/{policy.json,protocol.md,native-protocol.md}`
- `docs/evidence/r5-02/blind/public.json`
- `docs/evidence/r5-02/extension/{public.json,policy.json,protocol.md}`
- `docs/evidence/r5-03/{policy.json,protocol.md}`
- `docs/evidence/r5-03/{primary,extension}/{locations,plan}.json`

使用本机父版本、已有模型权重和测试镜像。生成目录里没有保留答案、历史模型作答、判题文件或上游变更测试。该目录与判题代码的输入分开，模型只能看到经过筛选的公开内容。题目以前已经揭晓，因此仍按开发回归解读。两组全部封存后才读取各自对照，未按保留结果重选候选。

第二轮使用[反例纠错登记提交](https://github.com/volcano-code/AetherOS/commit/0d0c3ccd9b1ebdcafcaeb316f54fc1332ac0ed3c)的代码和协议，在上述文件基础上添加 `retry/{policy.json,protocol.md}` 与 `retry/{primary,extension}/plan.json`。独立组在[任务登记提交](https://github.com/volcano-code/AetherOS/commit/efe46289ac3a8b7126e9254f687e2626c589bea6)单独建立生成目录，沿用首轮公开登记材料和第二轮策略，增加 `holdout/{policy.json,protocol.md,public.json,plan.json}`。运行时不读旧轮答案，也不复用旧定位。模型与执行器接收父版的受限视图，生成端只按题目登记的版本读取本地 Git 对象。所有生成结束后才将该组的保留材料交给判题程序。

独立组 B 在[冻结三种策略](https://github.com/volcano-code/AetherOS/commit/13edded51ea7ac9f5b55731cadb14859d0175626)后选题。[登记提交](https://github.com/volcano-code/AetherOS/commit/718e3f1ea13212f166a5b56ff77e92333ce04b2d)提供 `search/{protocol.md,policy.json,public.json,plan.json}`，保留独立组 A 的公开问题来检查重复。生成目录只有运行代码、公开输入、协议和计划，不包含答案、此前的作答或判分结果。新一轮不复用模型回复。

独立组 C 在[冻结追加诊断](https://github.com/volcano-code/AetherOS/commit/0deedb1de1590d3e224838c8008bb37f2c508772)后选题。[登记提交](https://github.com/volcano-code/AetherOS/commit/f2566bd19764cf5e68f7c82cb8f90f0d03838660)提供 `transfer/{protocol.md,policy.json,public.json,plan.json}`。生成目录额外包含前两组的协议、策略与公开问题单。两条追加路径只复用本题各自前三轮的结果。完整核对需要将这五条路径分别展开，不能把临时探测计为提交或把复用请求再次计入实际用量。

生成与计分目录分离用于防止误读，不能代替独立第三方保管答案。公开后请用上述只读命令复核。
