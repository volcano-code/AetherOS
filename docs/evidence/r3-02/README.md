# 本地 Qwen3 经 Hermes 修复公开工单

[实测版本 ed9e284](https://github.com/volcano-code/AetherOS/tree/ed9e284ef3288c00035def7e0b2035515afe3d16) · [三项探针](probes.json) · [浏览器记录、失败样本与补丁](workbench.json)

**一个成功交付的公开示例，一个被拒绝的提案。** 在 #13 中，配置明确给出了 0，原函数却回退到 9。模型将真值判断改为逐级判空。浏览器测试程序分别批准了修改、开发测试和本地模拟交付。下载的变更在空白 Git 索引从指定父版本重建，树和提交与批准内容一致。新建快照后通过全部 3 个开发输入和 5 个独立输入。

![工作台显示模型生成的第一轮差异与本地用量](review.png)

## 证据怎么读

| 实测环节 | 观察结果 | 限制 |
| --- | --- | --- |
| 本机直连 | 两个合成函数分别返回乘以 2 和 3 的源码，另一次从两个工具中选中 find_definition 并给出正确参数 | 只比较语法树和调用结构，没有执行工具。工作台本轮仍禁用模型可见工具 |
| #13 正式验收 | 输入 372、输出 178，共 550 token。容器内请求约 40.36 秒，宿主提供方调用约 53.72 秒，提案约 61.02 秒，工作流约 66.27 秒 | 单次 CPU 冷启动样本，计时范围相互包含。自动审批等待不代表真人用时 |
| #14 拒绝 | 生成用了 559 token，编辑被拒绝，1 份审批回执、0 次动作执行，不能导出补丁 | 没有验证这个提案的修复质量 |
| 交付反馈 | 复验开发行为后由浏览器自动标记接受，独立判题在交付冻结后另行运行 | 用户可选择接受或三种退回原因。反馈只写入本地账本，不能触发重新执行 |

**保留一次失败。** 前期 #13 试跑用简短的系统提示，收到了 `next((explicit, env, default), None)`。JSON 合法，但元组不是迭代器。从差异还原这段源码后，在断网开发测试中没有得到有效观测。随后调整通用提示，要求用直观的条件分支、核对边界与语法，以新任务重新验收。未手改模型输出。这是开发期间的提示迭代，不能算作 Agent 自动纠错。试跑和正式验收都使用已知公开题，不能由此估计修复率。

- 固定版本 Hermes AIAgent 在原有无外网容器中请求一次补全。[宿主](../../../aetheros/tasks/proposal_run.py)持久预留后将受限输入交给[本地提供方](../../../aetheros/integrations/hermes/local_qwen.py)。[第二个容器](../../../aetheros/integrations/hermes/qwen_worker.py)只挂载推理脚本、固定 Ollama CPU 库和只读权重，不包含题库、独立评测、工作区或凭据。服务仅监听容器自身回环地址。
- Ollama 0.13.4，qwen3:8b-q4_K_M，8 个 CPU 线程，12 GiB 容器上限，无 GPU。每轮最多请求一次，输出至多 1,024 token。CPU 冷启动需要时间，本地提案总期限配置为 120 秒，Ollama 连接超时 95 秒。原有预设路径维持原预算。无自动重试、无在线回退、无云端定价。模型或用量不符合约定将阻断候选。
- [工作台](../../../aetheros/workbench/worker.py)按初始化时的独立状态目录绑定路由。给本地模型的输入仅含系统说明、工单、目标文件、版本绑定、回复结构和适用时的开发反馈。不传题库答案、预设补丁或独立用例。工作台仅支持既有公开单文件任务。Hermes、SQLite、编辑、Docker 测试和本地 Git 对象均真实运行。GitHub 由本地模拟服务承担，未在远端发布示例工单的 PR。
- [下载接口](../../../aetheros/workbench/patch.py)复核所有权、审批、候选与测试证据。补丁文件含源码和还原提交所需的本地交付标识，仅供任务所有者保管。仓库公开样本去掉交付编号和提交时间，保留代码差异、树、摘要、用量和匿名轨迹。公开测试重建 Git 树，原始下载件才可重建精确提交。摘要用于核对一致性，无法单独证明推理来源或时间。

## 从源码离线运行

使用 Git 和 Python 3.12 或 3.13，可以直接复核公开补丁、探针、两条审批轨迹与测试计数。该命令不调用模型，也不会执行示例源码。

```bash
python -B -m unittest discover -s tests -p 'test_local_evidence.py' -v
```

实际生成需要 Linux amd64，已配置的[工作台运行目录](../../PHASE_1_9_OFFLINE_WORKBENCH.md)、可信本地 Docker 和三份预缓存镜像。推理容器的 Python 镜像、模型清单、Ollama 二进制和库的摘要见 probes.json。默认读取本机 /usr/local/bin/ollama 以及 /usr/share/ollama/.ollama/models。镜像缺失、文件改变或配置不兼容时会停止。脚本不负责下载。

```bash
# run 指向已有 model.id、test.id 和 registry/bin/python 的目录
out=$(mktemp -d)
python -IB scripts/aetheros_qwen_probe.py --output "$out/probes.json"
python -IB scripts/aetheros_workbench.py demo --local-qwen \
  --data-dir "$out/local" --image-id "$(cat "$run/model.id")" \
  --test-image-id "$(cat "$run/test.id")" --hermes-python "$run/registry/bin/python"
```

使用终端提示的临时登录文件进入工作台。选择 #13，核对右侧来源，依次审阅编辑、测试和交付。下载 JSON 后，在另一终端通过下面的命令重建变更并在 Docker 中判题。反馈由审核者决定。拒绝测试可用 #14。省略 `--local-qwen` 会启用原有预设模式，不能用另一模式重开同一状态目录。

```bash
python -IB scripts/aetheros_verify_patch.py --input aetheros-patch.json \
  --test-image-id "$(cat "$run/test.id")"
```

完整浏览器复测还需要已安装 Playwright 和本地 Chromium。该命令自动批准演示任务，只操作临时工作区。它断言指定路径，新模型输出可能使验收失败。

```bash
python -IB scripts/aetheros_workbench_probe.py --local-qwen \
  --image-id "$(cat "$run/model.id")" --test-image-id "$(cat "$run/test.id")" \
  --hermes-python "$run/registry/bin/python" --chromium-executable /usr/bin/google-chrome \
  --output "$out/browser.json" --screenshots "$out/shots"
```
