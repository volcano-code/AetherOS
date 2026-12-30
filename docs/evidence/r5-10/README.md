# R5-10 · 根据执行结果修正 Python 补丁

[真人试用与 30 天采纳跟踪](adoption.md)　当前没有真人记录。

[逐题结果和跨仓库差异](cases.md) · [冻结协议](plan.json) · [模型与执行回执](batch.json) · [独立检查](checks.json) · [复算明细](report.json) · [普通工单回归](intake.json)

## 结论

**17 题中准确复现和定位 16 题。纯规则与协同策略在冻结环境各严格通过 1 题，兼容补验后各通过 2 题。** 本轮没有达到 50% 或证明稳定增益。主要损失发生在模型编辑环节。14 题调用模型，5 题执行过模型补丁，13 次第二轮生成中 11 次重复原编辑，没有一份新补丁进入第二轮执行。

| 主批次判据 | 纯规则 | 协同 |
|---|---:|---:|
| 执行候选数 | 23 | 28 |
| 公开样例全部通过 | 2 | 3 |
| 位置正确且保留输入通过 | 2 | 3 |
| 冻结环境严格通过 | 1 | 1 |
| 保持原候选，补齐测试环境后通过 | 2 | 2 |

- T11 的规则补丁在两个环境都通过。T06 的规则补丁通过保留输入，旧 boltons 的 pytest 收集钩子在当前镜像不能启动。仅在隔离副本把旧路径参数和 basename 改为 collection_path 和 name 后，父版一例失败，参考版及两组候选均通过。两组严格净差仍为零。
- T13 的模型补丁可以处理纯空白，但未覆盖上游用例在分隔符处截断后为空的情况。上游父版及候选各失败一例，参考版通过。模型在保留输入上的一题优势没有转化为严格优势。
- [表达式纠错探索](recovery.json)选取两轮编辑相同且没有提交的 11 题，按拒绝原因提示替代操作，每题追加一次表达式生成。消耗 4,896 token，两个新补丁实际执行。T14 引入回归，T15 增加空语言参数判断，公开和保留输入通过。[原环境](recovery-checks.json)因缺依赖未能验收。补齐依赖和上游法语翻译后，T15 的父版两例一败，参考版及补丁两例全部通过。该探索使用额外预算，在观察公开失败后设计，**不能加到主批次或作为工作台默认能力**。
- [兼容补验](compat.json)只重放原候选，核对源码、测试选择器、镜像和后端。humanize 在三方使用同样的本地 coverage 7.16.2、freezegun 1.5.5、python-dateutil 2.9.0.post0、six 1.17.0，以 Babel 2.16.0 编译两版内容一致的 fr_FR 翻译。所有补验都保留了上游断言。
- 另用工作台处理六份已公布的普通工单，正确定位 6/6，恢复 24/24 个实际输出。[脚本化浏览器走查](workbench.json)在 390 像素宽视口回归 F01。一次模型调用后通过 4/4 个公开和 8/8 个独立输入，已导出并在新副本复验及回滚。该记录去除了本地任务绑定和运行标识。真人试用仍未完成。

## 从问题描述开始

对支持直接调用的 Python 函数，可以只给自然语言描述和带预期值的示例。以下片段可作为工单文件。第二个例子是已知正常行为，用于区分候选。

```json
{"issue":"步长应当加到原值上。\n[4,2] -> 6\n[7,0] -> 7"}
```

也可以写 `update(4, step=2) -> 6` 或 `update(4, step=2) 应抛出 ValueError`。参数按字面量解析，只支持数据。实际执行的是指定仓库快照中的候选函数。用户不能提交调用适配器。未指明函数时，要求至少一个非空正常对照、一个失败和能区分的输出。若不能唯一定位或重复执行不一致，工作台暂停提案，要求补充证据。

沿用[统一工作台](../r5-04/README.md)的本地任务配置。在 `source`、`ticket`、`output` 和独立 `contract` 之外，设 `diagnose`、`semantic`、`portfolio`、`feedback_repair` 为 true。删除 portfolio_retry、contrast、refine、intervention、selection、branch_diagnosis 等其他策略开关。只做定位可将 diagnose 设为 "only"。纯规则路径加 rules=true。默认模型为已有本地 Qwen3 8B。

```bash
python -IB scripts/aetheros_workbench.py repair job.json
```

修复端对照成功与失败样例、分支实验、局部变量和行号。模型一次可以替换最多四个完整语句，支持保留分支体的条件编辑和已定位双函数的组合编辑。修改来自原快照，校验目标、锚点、重叠、函数签名和受保护的副作用。语法树重复时跳过执行。第二轮接收失败位置、输出、回归输入或校验拒绝原因。首次公开通过即停止，未确认执行完成则停止且不交付。工作台继续要求审批、独立检查和导出授权。

## 两种验证分别回答什么问题

**普通工单回归**使用已公布的 [F01 至 F06](../r5-03/direct/README.md)。移除实际输出，将描述和公开示例转为文本，以工作台的 BGE 检索及隔离执行路径尝试复现。只有命中正确函数并且四条输出与原记录全部一致，才计入复现成功。此组没有生成补丁，不计入新盲测。

**新历史缺陷配对评测**覆盖 packaging、humanize、boltons、click、more-itertools 和 python-dotenv。依据本地 Git 提交说明和父版代码整理问题单，先用父版和参考版校准公开及保留输入。按 R5-09 提交中的完整对象标识和 Python 补丁 ID 查重。构题者接触过历史信息，未排除模型训练数据重合。样本不是随机抽样。三项预检未入池，分别为参考版缺少依赖名、参考调用仍出现类型错误、保留输入未区分父版与参考版。

- [生成端](../../../scripts/aetheros_response_study.py)只读公开描述、父版、输入、预期和经过审查的调用适配器。适配器为类方法和依赖提供环境，也会提供检索线索。没有给定实际输出、目标路径、符号、参考差异或上游测试。按词项和适配器依赖排序，最多检查八个候选，选第一个同时有失败和正确对照的位置。与工作台共享编辑策略，定位入口不同。
- 同一复现位置上每组最多执行六个补丁。纯规则最多六个，协同先用同序前四个规则，再给模型最多两轮。实际执行次数和计算成本可不同。评测的是用模型替换部分规则预算的收益，无法单独估计每种提示的因果效果。
- 封存后重建提示和回执，重跑公开执行。独立判题核对父版实际输出和目标位置、复核参考版和额外保留输入，在原包执行随修复变更的上游测试。父版应失败、参考版及候选应通过。环境阻塞保留在分母。沿用 subtest 记录和 humanize 版本元数据，预先固定 packaging 的离线 tomli_w 源码摘要。
- 目标为严格通过率至少 50%，17 题中至少需要 9 题。按题配对统计独胜独负，另做按仓库聚合和逐仓排除检查。已公布的任务重跑只能作为回归。

## 离线复核

仓库根目录执行以下命令，核对摘要、指标、逐题表格和回归结果。无需模型或 Docker。

```bash
python -ISB scripts/aetheros_response_score.py verify
python -ISB scripts/aetheros_response_report.py --check
python -ISB scripts/aetheros_response_intake.py
python -ISB scripts/aetheros_response_recovery.py verify
python -ISB scripts/aetheros_response_compat.py
(cd docs/evidence/r5-10 && sha256sum -c SHA256SUMS)
python -BS -m unittest discover -s tests -p 'test_r510*.py'
```

有同版本六仓裸库、离线依赖、预置镜像时，可重放历史模型回执。ROOTS 指向裸库的父目录，DEPS 下有 tomli_w 源码。第二条命令会执行隔离检查。第三条还需要本地 BGE 权重。

```bash
python -IB scripts/aetheros_response_score.py replay --roots "$ROOTS"
python -IB scripts/aetheros_response_score.py replay --roots "$ROOTS" --execute --deps "$DEPS"
python -IB scripts/aetheros_response_intake.py --roots "$ROOTS"
```

复跑兼容补验时，在能导入 Babel 的隔离 Python 环境中提供上述依赖的本地源码。COVERAGE 和 FREEZEGUN 指向对应 Python 包目录，DEPS 还需包含 dateutil 和 six.py。

```bash
python -IB scripts/aetheros_response_compat.py --roots "$ROOTS" --coverage "$COVERAGE" --freezegun "$FREEZEGUN" --deps "$DEPS"
```
