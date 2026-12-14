# AetherOS · R3-05 真实模型开发集评测

[批次登记版本 2cd5ae0](https://github.com/volcano-code/AetherOS/tree/2cd5ae0bd704c3419994aeee9c1a5231e1d7ef89) · [恢复驱动 bfbec9f](https://github.com/volcano-code/AetherOS/tree/bfbec9f05f3ac753b8a523980b4261ac82a2e344) · [可复算报告](report.json) · [冻结候选](candidates.json)

**本地 Qwen3 8B 完整复测的独立通过数从首轮 8/10 提高到最终 9/10。** 两题触发二次修复，标签去重通过，金额换算仍失败。复测共 12 次推理，使用 7,247 token。两轮的候选都保留原样。每题必须通过所有独立用例才算通过。

首次运行从首轮到最终均为 8/10。八份有效候选首轮全部通过，另外两题没有可判候选，仍留在十题分母中。首次运行没有触发修复，无法估计挽回率。为核验整批可靠性，在记录首批结果后另行登记了完整复测。

![十题逐项结果和调用耗时](dashboard.png)

## 独立整批复测

[复测登记代码 54334db](https://github.com/volcano-code/AetherOS/tree/54334db6177f1eb1b74e147bc54ad797aab4b251) · [完整记录](repeat/report.json) · [候选代码](repeat/candidates.json)

首次运行中断后，使用独立目录重新登记全部十题。除代码提交号外，两批的计划字段完全一致。复测分段执行，每段继续原账本。两个分母分开报告，每题取当前批次最后一次尝试。两次使用同一公开开发集，不能合并当成 20 道独立题。

复测首轮 **8/10**，最终 **9/10**。有效配对 10 题。触发修复 2 次，增加模型请求 2 次，挽回 1 题，退化 0 题，开发漏检 0 次。12 次调用均有原生用量记录，输入 4,890、输出 2,357，共 7,247 token。单次宿主调用中位数 75.05 秒，最大值 79.96 秒。

| 任务 | 首批终判 | 复测终判 | 最终源码 | 首批 token | 复测 token | 首批秒 | 复测秒 |
| --- | --- | --- | --- | ---: | ---: | ---: | ---: |
| config | passed | passed | 不同 | 550 | 549 | 69.93 | 77.60 |
| pagination | passed | passed | 不同 | 559 | 577 | 66.67 | 65.85 |
| timezone | provider_failure | passed | — | — | 634 | 103.17 | 79.66 |
| csv | passed | passed | 不同 | 545 | 554 | 70.91 | 75.41 |
| labels | passed | passed | 不同 | 550 | 1208 | 81.44 | 151.99 |
| billing | unconfirmed | failed | — | — | 1352 | — | 147.68 |
| reopens | passed | passed | 相同 | 602 | 602 | 78.85 | 79.77 |
| query | passed | passed | 不同 | 605 | 605 | 85.70 | 43.11 |
| workload | passed | passed | 不同 | 590 | 572 | 75.69 | 37.09 |
| blockers | passed | passed | 不同 | 605 | 594 | 93.26 | 42.64 |

源码比较使用原始文件字节的 SHA-256。相同的判题结果不保证输出逐字相同。表内秒数为同一任务全部模型请求的宿主耗时之和，缺失量以横线显示。

### 纠错实际改变了什么

复测共有 2 组可判的两轮候选。首轮独立失败且实际进入修复的任务有 2 个，挽回 1 个，样本内挽回比例为 50%。首轮独立通过的任务均未进入修复，不能估计退化率。小样本只用于解释本次行为。

额外开销为 2 次调用、1,411 token、154.65 秒宿主模型耗时。包含失败候选的全部调用用量除以最终独立通过题数，得到每成功任务 805.2 token。任何一笔用量缺失时，该比值留空。

| 任务 | 轮次 | 开发匹配 | 独立匹配 | 该轮 token | 模型秒数 |
| --- | ---: | ---: | ---: | ---: | ---: |
| labels | 1 | 1/2 | 1/5 | 554 | 77.3 |
| labels | 2 | 2/2 | 5/5 | 654 | 74.69 |
| billing | 1 | 1/3 | 1/6 | 595 | 67.72 |
| billing | 2 | 1/3 | 1/6 | 757 | 79.96 |

**标签去重**。第一轮直接赋值，后出现的同名标签会覆盖第一次的拼写。开发测试返回 `labels_preserve_first` 后，模型为写入加上了条件。下列差异来自复测的两轮候选。

```diff
-            result[stripped.casefold()] = stripped
+            key = stripped.casefold()
+            if key not in result:
+                result[key] = stripped
```

**金额换算**。第二轮将字符串拆分从条件表达式改为分支，仍把所有小数位作为整数分，并按奇偶数进位。以开发输入 `2.005` 为例，错误逻辑将小数位读成 5，最后给出 206 分。正确结果应为 201 分。两轮均触发 `billing_tie` 和 `billing_round_up`，预算用尽后不再交付。错误候选完整保存在[复测记录](repeat/candidates.json)中。

两轮都使用独立审批、独立快照和相同父版本。每轮生成都绑定自己的上下文摘要，重复运行的请求字节可能不同。观察到的输出变化不能单独归因于提示词或采样。复测和首次使用的是相同开发题，不构成新的保留集。

## 首批逐题核对

表中开发与独立检查均为通过样例数 / 总数。耗时为宿主发起本地模型调用至返回或失败的秒数，包含冷启动。横线表示没有可核验的对应数据。

| 工单 | 轮次 | 开发检查 | 独立检查 | 输入 token | 输出 token | 模型调用秒数 | 任务终态 |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | --- |
| #13 config | 1 | 3/3 | 5/5 | 372 | 178 | 69.93 | published |
| #14 pagination | 1 | 2/2 | 6/6 | 395 | 164 | 66.67 | published |
| #15 timezone | 1 | — | — | — | — | 103.17 | provider_failure |
| #16 csv | 1 | 3/3 | 6/6 | 377 | 168 | 70.91 | published |
| #17 labels | 1 | 2/2 | 5/5 | 368 | 182 | 81.44 | published |
| #18 billing | 1 | — | — | — | — | — | unconfirmed |
| #19 reopens | 1 | 3/3 | 5/5 | 382 | 220 | 78.85 | published |
| #20 query | 1 | 2/2 | 5/5 | 397 | 208 | 85.70 | published |
| #21 workload | 1 | 2/2 | 5/5 | 397 | 193 | 75.69 | published |
| #22 blockers | 1 | 2/2 | 5/5 | 386 | 219 | 93.26 | published |

## 如何解释首次运行

- **真实推理与自动审批**。使用本机 Qwen3 8B Q4_K_M 和 Hermes。每轮一次单文件生成，不提供检索工具。浏览器工作台的同一队列、审批服务、断网测试和本地 Git 交付服务处理全部任务。测试程序逐动作模拟同意，人工改动为零。账本记录 24 份批准回执，24 次受审批执行。未调用付费模型、真实远端工单或保留集。原 1.8 的预设回复数据单独保留。
- **计量边界**。共预留 10 笔，9 次模型请求有结算，1 笔未结算。8 次有原生用量，输入 3,074，输出 1,532，已观测小计 4,606 token。完整用量缺失，整批总用量、单位成功任务用量和账单金额均保留为空。不能据此将机器资源成本视为零。
- **恢复与漏测**。#15 的本地提供方没有返回合规响应，只有 provider_failure，无法从该错误进一步断定原因。#18 推理期间批处理进程被终止，退出码 143。观察到断网推理容器和提案容器启动后均以 1 退出。账本只有预留记录，因此不把它算成已结算调用。恢复时核对原清单、模型、任务、审批和候选，不补跑已预留请求。后续在同一批次中继续剩余任务。
- **纠错口径**。开发断言明确不符才可在相同父版本重试一轮。独立结果不回传给模型。最终分数取最后一次尝试，不从两轮择优。挽回分母是首轮独立失败且实际尝试修复的任务，退化分母是首轮独立通过且有可判第二轮的任务。未触发修复时无法估计修复收益。先前[退款案例](../r3-04/README.md)属于另一个工具模式，不混入本批次。
- **时限**。沿用已验证单次生成配置，每轮宿主提案限时 120 秒，隔离进程内 Ollama HTTP 超时 95 秒，最多输出 1,024 token。每次调用单独启动 CPU 容器，不自动下载和回退。公开小样本无法外推到生产任务。

## 首批时间分解

| 指标 | 有效观测 | 中位数（秒） | 最大值（秒） |
| --- | ---: | ---: | ---: |
| 宿主模型调用 | 9 | 78.85 | 103.17 |
| Ollama 加载 | 8 | 1.36 | 1.75 |
| 输入处理 | 8 | 12.38 | 12.75 |
| 生成 | 8 | 55.39 | 72.08 |
| 整轮提案 | 9 | 88.03 | 110.95 |
| 开发测试容器 | 8 | 1.11 | 1.35 |
| 独立判题容器 | 8 | 1.31 | 1.57 |
| 自动审批等待 | 24 | 0.05 | 0.16 |
| 本地交付执行 | 8 | 0.21 | 0.34 |
| 排队 | 10 | 395.64 | 854.99 |
| 领取至终态 | 10 | 91.37 | 126.37 |

这些时长存在包含关系。加载、输入处理和生成在宿主调用内部，模型加载时间不等于容器启动时间。十题同时登记、按题号串行领取，排队时间随前序任务累计。领取至终态包含模拟审批等待和进程恢复等待。当前批次无 MCP 读取，不能由此估计工具延迟。

## 统一轨迹与复验

![工作台的模型请求、审批与执行回执](trace.png)

本地模型工作台的 v2 轨迹把工作流、轮次、Hermes 会话、模型请求、已验证的 MCP 读取和编辑、测试、交付回执关联到任务内代号。每个调用有顺序、请求和响应摘要、原生计数与耗时。普通工作台导出省略原始编号、路径、源码和调用参数。候选文件单独发布，仅含本次公开合成任务的模型输出。摘要用于检查一致性，不构成第三方签名。

从仓库根目录执行。以下命令只验证公开报告并生成可离线打开的看板，无需 Docker，也不运行模型或候选。

```bash
python -IB scripts/aetheros_real_score.py replay --input docs/evidence/r3-05
python -IB scripts/aetheros_real_score.py replay --input docs/evidence/r3-05/repeat
python -IB scripts/aetheros_real_view.py --input docs/evidence/r3-05 --comparison docs/evidence/r3-05/repeat --output review.html
python -B -m unittest discover -s tests -p 'test_real*.py' -v
```

如已准备同一测试镜像，以下命令会在新的隔离快照中执行候选并逐项对照两组结果。将输入路径改为 docs/evidence/r3-05/repeat 即可检查复测批次。

```bash
python -IB scripts/aetheros_real_score.py regrade --input docs/evidence/r3-05 \
  --test-image-id "$(cat "$run/test.id")"
```

实际重新生成需要[本机运行环境](../r3-02/README.md)。请在干净检出中使用新的外部目录。下列流程先登记全部十题，再分段推进原批次。中断后用同一目录和 --resume 继续，已经冻结的批次拒绝追加调用。推理结果与延迟可能随机器状态变化。

```bash
out=$(mktemp -d)
python -IB scripts/aetheros_real_batch.py --output "$out/run" --limit 5 \
  --image-id "$(cat "$run/model.id")" --test-image-id "$(cat "$run/test.id")" \
  --hermes-python "$run/registry/bin/python"
python -IB scripts/aetheros_real_batch.py --output "$out/run" --resume \
  --image-id "$(cat "$run/model.id")" --test-image-id "$(cat "$run/test.id")" \
  --hermes-python "$run/registry/bin/python"
python -IB scripts/aetheros_real_score.py score --run "$out/run" --output "$out/grades"
python -IB scripts/aetheros_real_score.py replay --input "$out/grades"
```

不要上传运行目录。它包含审批记录和本地工作区。公开材料仅使用单独核验后的 JSON 和截图。

[复测前登记的规则](https://github.com/volcano-code/AetherOS/blob/54334db6177f1eb1b74e147bc54ad797aab4b251/docs/evidence/r3-05/README.md#整批复测约定)保留在首次运行的提交中。
