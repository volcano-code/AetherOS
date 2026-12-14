# AetherOS · 从退款政策到可复验的本地补丁

[交付运行 0071b94](https://github.com/volcano-code/AetherOS/tree/0071b9419158fc291a53b8e92dd735c69ca38082) · [其余三条路径 54087c0](https://github.com/volcano-code/AetherOS/tree/54087c0bcb5f2615f0636cdd69705a62be5c1d7e) · [动作、用量与测试回执](workbench.json) · [未交付的早期运行](failed.json) · [架构图](architecture.png)

**超过 168 小时，还能退款吗？** 东区商户把付款日记为第 0 天，允许在当地第 7 天结束前退款。若在 1 月 1 日零点付款，1 月 8 日晚 11 点申请，已经过了 191 小时，仍在退款期内。仓库里的旧实现按小时差判断，会拒绝这笔退款。

## 从实际差异看两轮修复

| #23 东区商户 | Qwen3 原生动作 | 开发检查 | 冻结后独立检查 | 输入加输出 token | 模型调用总耗时 |
| --- | --- | --- | --- | --- | --- |
| [第一轮](round-1-review.png) | search → read → propose | 3/4 | 5/6 | 1837 | 111.3 秒 |
| [第二轮](round-2-review.png) | search → read → propose | 4/4 | 6/6 | 1876 | 113.6 秒 |

第一轮排除了申请早于付款的情形，仍按 168 小时判断。开发测试返回 `refund_deadline`。第二轮根据失败说明和重新读取的商户政策修正了日历日计算。两轮都重新批准编辑和测试，交付另有一次批准。模型候选均未手改。

![工作台同时呈现政策原文、版本、行号和模型的第二轮变更](round-2-review.png)

[本地交付轨迹](trace-published.png)记录了 5 次审批和 5 次受审批的执行。整个 #23 工作流约 258.3 秒，其中包含 6 次本地 CPU 模型调用，总计 3,713 token。计时含冷启动与浏览器自动审批，不能推算真人审核用时。工作台在本地 Git 模拟交付，下载件能从原父提交重建相同的树和提交。独立检查在最后一次提案冻结后运行，没有用于挑选候选。

**早期运行记录** 在 [57e90f8](https://github.com/volcano-code/AetherOS/tree/57e90f8851e2f2fe893e7abba35bc64c9f4458a2) 上，第二轮把小时当成秒，并漏掉了同日逆序。开发测试拦住了交付。随后在 [06ec506](https://github.com/volcano-code/AetherOS/tree/06ec50630f56329993756fca5db41394bfc79e00) 明确输入单位与 24 小时制。新任务的第二轮算对了日期，仍丢失了原始时间顺序检查，未交付。[761b80f](https://github.com/volcano-code/AetherOS/tree/761b80f4b8d897426c1b90918806f27abc062418) 把上一候选作为修复输入后，模型保留了时间顺序检查，却漏加 UTC 偏移。最终版移除了重复源码和无需模型处理的摘要，取证后在单独的纠错提示中列出开发检查。先用已经冻结的开发失败输入做两次单独生成探测，第一次仍未排除同日逆序，第二次在提示中明确要求先校验时间顺序，观察到生成代码保留了这一检查，再新建任务完整重跑。每个任务均限定两轮，未在耗尽的任务上追加请求。更早的联调还拦下过一次过期 MCP 镜像，后续使用与检索源码摘要匹配的离线镜像。

## 同一工作台的其他选择

| 公开任务 | 模型路径 | 宿主或浏览器结果 |
| --- | --- | --- |
| [#24 西区商户](mobile-review.png) | search → read → propose | 读取 UTC−5、不含第 3 天的另一版本。[拒绝](trace-denied.png)后没有编辑、测试和交付。之前的推理与只读取证已发生 |
| [#25 无政策](missing.png) | search → stop | 无命中，模型请求补充政策，无候选与审批 |
| [#13 配置缺省](direct.png) | propose | 模型直接提案。[独立复跑记录](direct.json)也通过了直接提案检查。浏览器拒绝写入，未评估该提案质量 |

两种政策的行号相同，版本分别为 `5251d0ebdc45` 和 `c1233b70fdda`。每种配置另测原始实现、参考实现和边界写反的实现，覆盖开发和独立两组检查。只有参考实现全过。以上任务均为公开样例，退款场景不计入原先十题或后续配对实验。

## 架构与信任边界

![任务、原生工具、证据校验和审批边界](architecture.png)

- **模型与宿主分工**。Hermes AIAgent 在原有提案容器里发起一次补全。新增的[本地会话](../../../aetheros/tasks/agent_turn.py)在宿主侧执行 Qwen3 的原生工具选择，逐步回送经过核对的观察。模型不能改变目标文件、请求任意路径、批准写入或决定测试结论。Hermes 的一次补全可以对应多次本地推理。
- **读取范围**。只有公开演示仓库内的业务文件能进入检索。宿主把原工单固定为查询，用 BM25 返回最多三个候选的排名和路径。模型选择排名后，宿主通过只读 MCP 请求原行段。索引中的 `src/solution.py` 是目标文件的内部别名，只计入版本，不返回命中。测试驱动、独立预期和参考实现不进入模型请求。
- **证据复核**。[审批端](../../../aetheros/workbench/agent_evidence.py)从所有者和工作流定位每轮任务，重算索引与行段，关联 MCP 执行回执、候选摘要与父提交。编辑审批和写入前还会核对本地副本。跨用户无法读取，引用缺失、策略漂移或审批过期时不能执行。
- **修复和预算**。只有同一任务已确认的开发断言不符允许再开一轮。返回上一候选、失败码和对应的固定检查说明。证据摘要只保留在宿主侧。第二轮沿用相同父提交，新建副本，重新审批。每轮最多四次推理、一次搜索、两次读取，第四步只能提案或停止。每次输出最多 1,024 token。本机 CPU 每次推理上限从初拟 60 秒调至 90 秒，为带反馈的较长输入预留时间。两轮提案共用 300 秒，审批等待、测试和交付另计。每轮事先预留，未确认时不重发。
- **局限**。该案例在开发时可见。宿主明确要求缺少退款依据时拒绝提案，模型按约束选择动作。失败码说明给出了日期计算的业务提示，不能将修复归功于模型独立推导。只测试了公开合成任务，未测真实生产仓库、远程发布、付费模型或保留集收益。

**冷启动与并发限制**。两条浏览器路径一起启动时，[西区记录](timeouts.json)显示最后一次请求超过上限。工作台保留未知状态，没有申请编辑，也不会在原任务重发。一次独立控制路径运行在检查缺失政策时进程中断，未生成完整报告，未计入成功样本。后续将两个浏览器验收进程改为串行启动，单次推理与整项提案的超时门槛保持不变。每次推理都要单独启动隔离容器。建议在演示机上串行操作。

**直接提案的开发过程**。配置问题在早期验收时先调用了搜索，未通过直接提案断言。增加空索引提示后仍有一次无效搜索，详见 [原生动作记录](detour.json)。最终在没有可检索文件时使用精简的自包含问题说明，将提案工具排在首位。首次请求仍提供 search、propose、stop，只有搜索命中后才会提供 read。该调整没有改变有业务文件的退款路径。

## 复核方法

Python 3.12 或 3.13 配合 Git 即可离线核验公开记录。第一条命令从相同父版本重建两次差异，复算引用和用量，检查回执与截图摘要，不运行模型生成的代码。第二条使用模拟消息覆盖拒绝、跨用户、篡改只读副本、超时和重复动作等控制分支。第三条检查原十题清单及新增运行时版本。

```bash
python -B -m unittest discover -s tests -p test_agent_evidence.py -v
python -B -m unittest discover -s tests -p test_agent_workbench.py -v
python -IB scripts/aetheros_eval_split.py check
```

真实运行需要 Linux amd64、[原工作台运行环境](../../PHASE_1_9_OFFLINE_WORKBENCH.md)、[本地 Qwen3 依赖](../r3-02/README.md)与[只读检索镜像](../../PHASE_1_10_RETRIEVAL_MCP.md)。具体模型与镜像摘要在 workbench.json 中。四类容器均使用本机已有镜像。缺少匹配文件时停止，不自动下载或调用云端服务。新模式需要独立的状态目录。

```bash
# run 指向已配置的离线目录
out=$(mktemp -d)
python -IB scripts/aetheros_workbench.py demo --agent \
  --data-dir "$out/state" --image-id "$(cat "$run/model.id")" \
  --test-image-id "$(cat "$run/test.id")" --hermes-python "$run/registry/bin/python"
```

按本机终端提示登录。先选 #23，核对证据、批准编辑和开发测试。若首轮失败，重新审查第二轮。另行批准交付后下载完整回执。在干净索引中重建提交并另开断网快照判题。GitHub 上的公开 JSON 已去掉交付 ID 和提交时间，完整提交复验请使用工作台下载件。

```bash
python -IB scripts/aetheros_verify_patch.py --input aetheros-patch.json \
  --test-image-id "$(cat "$run/test.id")"
```

公开报告合并独立状态目录下的两个成功浏览器进程，具体代码提交见 browser_runs，分别使用 `--agent-path delivery` 和 `--agent-path controls`。下面的默认命令在单个进程中依次运行这两条路径。浏览器复测需要本地 Playwright 和 Chromium。脚本在临时仓库自动作出决定并断言演示路径。模型输出不同可能导致验收失败。

```bash
python -IB scripts/aetheros_workbench_probe.py --agent \
  --image-id "$(cat "$run/model.id")" --test-image-id "$(cat "$run/test.id")" \
  --hermes-python "$run/registry/bin/python" --chromium-executable /usr/bin/google-chrome \
  --output "$out/result.json" --screenshots "$out/screens"
```
