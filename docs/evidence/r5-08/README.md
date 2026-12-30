# R5-08　从执行证据生成补丁

## 评测结论

Qwen3 8B 在 10 次请求中执行 7 次，达到本轮 70% 执行率目标。DeepSeek-R1 32B 执行 5 次。两款均为通用模型。[本机清单](inventory.json)缺少可用编程专用权重，未下载权重，未运行专用模型。使用本地 CPU 隔离推理，无付费 API 调用。

| 组别 | 实际执行 | 公开通过 | 保留通过 | 初次双验 | 补充双验 | tokens | 模型累计秒数 |
|---|---:|---:|---:|---:|---:|---:|---:|
| 纯规则 | 3/10 题 | 1 | 1 | 1 | 1 | — | — |
| Qwen3 8B | 7/10 请求 | 2 | 2 | 0 | 1 | 8,803 | 196.3 |
| DeepSeek-R1 32B | 5/10 请求 | 1 | 1 | 0 | 1 | 8,699 | 786.0 |

初次使用冻结的原生验收器。humanize 缺少包元数据，测试收集失败。more-itertools 的 windowed 使用 unittest 子测试，重复的父节点 ID 使回执校验失败。两类均计为未通过，原分数未修改。

[补充复核](supplement.json)没有追加推理。对原四份提交的父版、参考版和候选重新核对源文件摘要、镜像、后端与测试选择器。统一启用已有的子测试标识适配器，为 humanize 补齐离线 dist-info 元数据。每组各有 1/10 题同时通过保留和上游验收，三道题互不相同。Qwen3 修复 H12 的零值格式化（28 项），DeepSeek 修复 H13 的零位小数舍入（25 项），规则修复 M5 的假值校验器（1 项）。三者各自的父版均失败 1 项，修复版和候选全部通过。M15 的 20 项上游检查在父版也通过，不能证明修复。补充口径下两款模型相对规则均为 1 胜 1 负，未发现稳定净增益。

[逐题结果和配对检验](cases.md) · [指标](report.json) · [冻结协议与模型指纹](plan.json) · [原始回执](batch.json) · [独立判题](checks.json)

## 盲测覆盖什么

* 本地 Git 历史中选取 3 个 Python 项目的 10 个历史修复。筛选了改动较小、同时变更测试、可由隔离函数片段复现的问题。依据提交主题和父版函数人工编写适配器与输入，程序分别从父版、修复版获取实际值与期望值，要求公开和保留两部分各自都能区分两个版本。题目选择偏向可在函数粒度验证的缺陷。
* 在 R5-07 提交的已跟踪文本中核对 40 位 Git 对象号。另对同仓历史提交和本轮样本的 Python 变更计算稳定 patch-id，见[重叠复核](history.json)。去重不能排除同类错误、历史版本知识或模型预训练中见过上游源码。
* 盲测对象为修复策略。各组共享[父版本、提交主题、指定文件和函数、公开输入及输出](tickets.json)。这不是匿名真人工单，也不测自主定位。模型可以看到函数实现及公开证据。保留输入、修复版、上游测试与判题结果不进入推理。题目准备阶段用到了参考版本，冻结后才开始生成；判题材料摘要随协议预先登记。三组封存后才解封[独立输入](answers.json)，不据此重试或调参。
* 先对同一个父版本采集失败及正常样例的局部变量快照，检查插桩前后输出一致。可用时再对一个实际执行过的 if 分别强制真假，记录修复、回归及异常。干预代码不交付。模型根据失败和正常路径、变量来源及分支试验生成表达式或保护条件。没有正常路径时不虚构对照。静态校验后只运行第一个合格候选。工作台另支持调用方与辅助函数的原子编辑。
* 各组共享初始执行证据与一次候选执行上限。纯规则从原有静态候选库取首项，规则库不读模型回答，也不利用新增快照生成规则。无候选记失败。模型每题最多一次调用，输出最多 384 tokens，备选表达式只做静态筛选，无规则回退。编辑执行率以真实模型请求为分母，含失败和静态拒绝；执行完整也可能输出错误。修复率始终以全部 10 题为分母。
* 独立保留要求候选通过所有公开检查且在不同输入上逐项匹配修复版。双验还要求上游变更测试在父版复现、参考版本通过、候选通过。缺依赖、参考失败或无有效回执不计双验。适配器包含局部依赖替身和迭代器观察，保留通过不能代替真实包兼容性验证。单次运行、小样本和规则覆盖率限制了模型增益结论，不能与 R5-07 的 40 题直接比较。

## 工作台接入

沿用 [R5-06 配置](../r5-06/README.md)，同时启用 diagnose、semantic、contrast。禁用 intervention、refine、selection 和 branch_diagnosis，分支实验已包含在 contrast 中。默认本地 Qwen3 8B。另加 rules 为 true 可只运行规则组。每次新提案使用新的输出目录。

```bash
python -IB scripts/aetheros_workbench.py repair job.json
python -IB scripts/aetheros_deploy_local.py
```

可选 local_model 对象包含 name、pin、root。name 使用 q8、r32 或本地 Qwen2.5-Coder / Qwen3-Coder 的具体 Ollama 标签，如 qwen2.5-coder:14b。pin 是上条清单命令给出的完整 manifest SHA-256，root 是本地 models 目录绝对路径。加载前核对清单、层文件、运行时和只读挂载，容器禁网。缺少权重时停止，不自动下载或替换。工作台绑定的 [packaging 案例](workbench.json) 是已知案例，使用一次本地 Qwen3 8B 请求，4 条公开和 8 条独立检查通过，浏览器完成审批、导出和回滚，未并入盲测。

## 复核

```bash
python -ISB scripts/aetheros_contrast_score.py verify
python -ISB scripts/aetheros_contrast_native.py
python -ISB scripts/aetheros_contrast_report.py --check
python -BS -m unittest discover -s tests -p 'test_r58*.py'
# 需要 R5-07 Git 历史和缓存的上游裸仓库
python -IB scripts/aetheros_contrast_history.py "$ROOTS"
# 复跑补充验收需要本地镜像
python -IB scripts/aetheros_contrast_native.py --roots "$ROOTS"
python -IB scripts/aetheros_contrast_score.py replay --roots "$ROOTS"
```

verify 复算统计和校验摘要，不发起推理。replay 重建提示、模型回执和补丁，加 --execute 需离线测试镜像，会复跑执行和判题。今后用专用权重另开复验需要保留 tickets.json，在独立副本中使用全新输出路径和未占用的 plan、batch、checks、answers、report 文件名。模型目录需同时包含各参评模型。现有题目已揭晓，复验只能标为回归。

```bash
python -IB scripts/aetheros_contrast_study.py register --models "$MODELS" --answers "$ANSWERS" --coder "$TAG" "$PIN"
python -IB scripts/aetheros_contrast_study.py run --models "$MODELS" --roots "$ROOTS" --out "$OUT"
python -IB scripts/aetheros_contrast_score.py seal --out "$OUT"
python -IB scripts/aetheros_contrast_score.py grade --answers "$ANSWERS" --roots "$ROOTS" --execute
```
