# AetherOS · R3-05 真实模型开发集评测

[批次登记版本 2cd5ae0](https://github.com/volcano-code/AetherOS/tree/2cd5ae0bd704c3419994aeee9c1a5231e1d7ef89) · [恢复驱动 bfbec9f](https://github.com/volcano-code/AetherOS/tree/bfbec9f05f3ac753b8a523980b4261ac82a2e344) · [可复算报告](report.json) · [冻结候选](candidates.json)

**本地 Qwen3 8B 在十道公开开发任务上，首轮独立全过 8/10，最终 8/10。** 主分母保留所有计划槽。独立用例全部匹配才算该题通过。可配对 8 题，不可配对 2 题。可判的 8 题均在首轮通过开发和独立检查，未发现开发漏检。没有触发二次提案，挽回率和退化率均无法估计。

![十题逐项结果和调用耗时](dashboard.png)

## 逐题核对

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

## 如何解释本次运行

- **真实推理与自动审批**。使用本机 Qwen3 8B Q4_K_M 和 Hermes。每轮一次单文件生成，不提供检索工具。浏览器工作台的同一队列、审批服务、断网测试和本地 Git 交付服务处理全部任务。测试程序逐动作模拟同意，人工改动为零。账本记录 24 份批准回执，24 次受审批执行。未调用付费模型、真实远端工单或保留集。原 1.8 的预设回复数据单独保留。
- **计量边界**。共预留 10 笔，9 次模型请求有结算，1 笔未结算。8 次有原生用量，输入 3,074，输出 1,532，已观测小计 4,606 token。完整用量缺失，整批总用量、单位成功任务用量和账单金额均保留为空。不能据此将机器资源成本视为零。
- **恢复与漏测**。#15 的本地提供方没有返回合规响应，只有 provider_failure，无法从该错误进一步断定原因。#18 推理期间批处理进程被终止，退出码 143。观察到断网推理容器和提案容器启动后均以 1 退出。账本只有预留记录，因此不把它算成已结算调用。恢复时核对原清单、模型、任务、审批和候选，不补跑已预留请求。后续在同一批次中继续剩余任务。
- **纠错口径**。开发断言明确不符才可在相同父版本重试一轮。独立结果不回传给模型。最终分数取最后一次尝试，不从两轮择优。挽回分母是首轮独立失败且实际尝试修复的任务，退化分母是首轮独立通过且有可判第二轮的任务。未触发修复时无法估计修复收益。先前[退款案例](../r3-04/README.md)属于另一个工具模式，不混入本批次。
- **时限**。沿用已验证单次生成配置，每轮宿主提案限时 120 秒，隔离进程内 Ollama HTTP 超时 95 秒，最多输出 1,024 token。每次调用单独启动 CPU 容器，不自动下载和回退。公开小样本无法外推到生产任务。

## 时间分解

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
python -IB scripts/aetheros_real_view.py --input docs/evidence/r3-05 --output review.html
python -B -m unittest discover -s tests -p 'test_real*.py' -v
```

如已准备同一测试镜像，以下命令会在新的隔离快照中执行候选并逐项对照两组结果。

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

## 整批复测约定

首批出现一笔未结算预留。首批分数和失败记录已经冻结。为核验整批可靠性，另建一个独立批次复测全部十题，预先约定继续使用相同题序、模型、提示、预算、自动审批和判题规则。分段运行以控制宿主进程中断风险。无论结果如何，都单列十题分母，不替换首批成绩，不逐题取两次最好结果。
