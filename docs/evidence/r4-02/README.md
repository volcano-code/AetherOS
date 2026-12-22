# R4-02 · 真实 OpenAI 多步调用与首轮试用

2026-12-22 · [生成版本](https://github.com/volcano-code/AetherOS/tree/9cdf0f2061b0c1f1ccc3fe5d26067d10cfcd7e72) · [验收版本](https://github.com/volcano-code/AetherOS/tree/773fb071efec26c375d52f132932e1085445f089)

## 东区退款工单

本次在一条公开合成任务上实测 [OpenAI Agent](../../../aetheros/tasks/openai_agent.py)。旧实现只判断 168 小时内是否可退。商户使用 UTC+8，以付款当地日期为第 0 天，第 7 天仍可退，付款前申请不可退。模型必须先查看仓库政策。

[脱敏回执](refund.json)记录了 3 次真实请求。模型自主选择搜索、读取第 1 条命中、提交补丁。宿主核对了两条 MCP 执行回执、政策版本、候选摘要和待审差异文件。没有向模型发送独立用例或答案。

| 动作 | 输入 token | 输出 token | 接口耗时 | 估算微美元 |
| --- | ---: | ---: | ---: | ---: |
| search | 384 | 12 | 2,569 ms | 92 |
| read | 420 | 16 | 2,772 ms | 104 |
| propose | 534 | 253 | 3,325 ms | 424 |
| 合计 | 1,338 | 281 | 8,666 ms | 620 |

提案全程 16.923 秒，含运行时与工具。授权上限 4 次、13,120 微美元，实际估算 0.000620 美元，逐次向上取整。第 4 次未使用。实付以供应商账单为准，这里没有账单数据。

### 人工审核与断网验收

**东区退款工单通过验收。** 项目负责人批准候选 `60d3f45d…3096d` 后，宿主从私有账本恢复原始候选，逐字节核对补丁，再通过 Hermes 在一次性工作区应用一次。修复先排除付款前的申请，再比较 UTC+8 当地的日历日，包含第 7 天。没有人工改写候选，也没有再次请求模型。

| 同一任务的检查 | 原版 | 已批准候选 |
| --- | ---: | ---: |
| 开发检查 | 2/4 | **4/4** |
| 新快照独立检查 | 4/6 | **6/6** |

两组检查各自的用例摘要在修复前后保持一致。开发测试调度一次，独立判题在另一个干净快照运行一次，测试容器均禁用网络。结果回读确认了清理状态。新进程执行 `inspect` 的输出与批准时的回执逐字节一致，账本中只有一次提案预留和一次结算。未修改外部仓库或提交 PR。

这是一个公开合成工单的实测。项目负责人的审批不计入外部用户人数。使用下列命令可以离线核对公开报告的用量、费用估算、测试后端与用例摘要，无需密钥或私有候选。复核原始执行仍需下节的本地账本。

```bash
python -B -m unittest discover -s tests -p 'test_openai_evidence.py'
```

### 私有回执与审批

[审核命令](../../../scripts/aetheros_openai_review.py) 不调用模型。操作者需拥有原始私有状态目录，目录包含账本、候选制品及 `unreviewed.patch`。公开仓库只提供汇总与摘要。先核对差异及摘要，再由审核人独立作出决定。不存在自动批准或重复发送。这里的审核来自可信本地主机，不提供独立身份签名。

```bash
python -IB scripts/aetheros_openai_review.py inspect --case refund_east --state "$STATE"
```

本次审批已经消耗，复查只使用 `inspect`。对其他待审任务，批准时将 `inspect` 改为 `approve`，增加 `--candidate-digest "$REVIEWED_DIGEST" --test-image-id "$TEST_IMAGE_ID" --hermes-python "$HERMES_PYTHON"`。拒绝时使用 `deny --candidate-digest "$REVIEWED_DIGEST"` 并保留相同的 case 和 state。审批绑定候选、账本和测试后端。若已启动后中断，检查回执并人工排查，禁止重新执行同一决定。

## 首轮试用

**真人待验证，0/3。** 没有可参与的外部使用者，未代发邀请。未测真人误批率、独立正确判断率和耗时。下列走查使用浏览器脚本。每场从空白历史开始，完成后撤销凭证并清理临时目录。

| 记录 | 观察结果 |
| --- | --- |
| [预设候选 AB、BA](controls.json) | A 卡配置候选检查 4/5，两次拒绝后均为 0 次受审批执行。B 卡分页候选 6/6，两次各审批 3 次，交付到本地模拟仓库 |
| [本地 Qwen3 浏览器走查](local.json) | 配置工单 1 次推理、559 token。脚本批准编辑、测试和本地交付，下载件在新副本完成开发 3/3、独立 5/5 检查 |
| [首轮匿名统计](round1.json) | 目标 3 人，每人 2 张卡。目前无可纳入记录。没有分母时比率为 null |

### 现场使用

沿用[参与说明](../r4-01/consent.md)、[任务卡](../r4-01/participant.md)、[主持流程](../r4-01/observer.md)及[本机环境](../r4-01/README.md)。按到场顺序切换 AB、BA、AB。仅在获得本人同意后，给每人分配随机编号。回访、现场生成和回放另记。脚本演练不能计入真人数据。

[汇总工具](../../../scripts/aetheros_trial_summary.py) 读取本地 CSV。每人每张已开始的卡一行。只保留已获准的首轮首次体验，排除撤回和到期记录。相同记录去重，决定冲突时停止汇总。公开版还要求明确同意公开汇总。不要上传填写后的表。

```bash
python -IB scripts/aetheros_trial_summary.py --input "$LOCAL_CSV"
python -IB scripts/aetheros_trial_summary.py --input "$LOCAL_CSV" --public
python -B -m unittest discover -s tests -p 'test_openai*.py'
python -B -m unittest discover -s tests -p 'test_trial_summary.py'
```

独立正确判断率按独立完成且判断正确的次数除以该卡已开始次数计算。误批率分母只计实际展示的错误候选。可操作秒数为总秒数扣除等待区间并集，只统计完成且时间齐备的记录。两个顺序的脚本操作均成功，仍需真人确认能否看懂修改依据并独立判断。
