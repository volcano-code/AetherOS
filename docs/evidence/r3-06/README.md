# 从文件时间异常到可复验的补丁

[需求初稿](problem.json) · [补充后的验收条件](request.json) · [完整回执](report.json) · [命令入口](../../../scripts/aetheros_history.py)

## 案例与结果

在 [ComfyUI 父提交 160b95f](https://github.com/Comfy-Org/ComfyUI/tree/160b95f75c9cf60b04fbbf4ec0b8f35f474ffb2a) 上，文件列表的时间戳按秒返回，按毫秒解释会落在 1970 年附近。历史依据为 [#12996](https://github.com/Comfy-Org/ComfyUI/pull/12996) 与 [上游修复 2b63add](https://github.com/Comfy-Org/ComfyUI/commit/2b63add0ad975d5f2f0cdc3d4fd8e71ae6553cbf)。问题由本轮根据现象手写，未导入上游讨论或参考差异。

| 步骤 | 验收记录 |
|---|---|
| 需求 | v1 只含问题，停下并提出五个问题。v2 绑定两个时间字段、整数毫秒和截断方式 |
| 原始行为 | 两组均精确重现秒数，毫秒契约通过 0/2。执行崩溃或缺失观测不能充当复现 |
| 本地提案 | Hermes 调用 Qwen3 8B Q4_K_M 一次，输入 250、输出 38 token，宿主计时 28.660 秒 |
| 介入 | 编程助手补齐条件、审查差异并逐步批准。独立人工审核 0 次，补丁手改 0 次 |
| 首次应用 | 临时检出未同步索引，Git 拒绝应用。修正宿主的 checkout-index 更新选项后重新批准同一摘要。回执第 8–11 项保留这次失败 |
| 测试 | 原始回归 2/2，额外五组边界与不同时钟 5/5 |
| 导出复验 | 独立新建临时索引和检出，重新应用同一补丁，回归 2/2，独立 5/5。未向上游提交 |

补丁 SHA-256 为 `ae3e3336a9b157794e733f4d6e88ffb55ce2d4ff2de8f794f341bc6f8ad729e7`。本案例独立于十题评测，属于已知历史缺陷的限定范围回放。未测模型能否自行定位文件，无法排除训练语料中已有该修复。

## 离线复验

需要 Linux、Git、Python 3.12 或 3.13、可访问本地 Docker 的账户、含父提交及其 Git 对象的本地 ComfyUI 克隆，以及 [固定测试镜像](../../../aetheros/history/contract.py)。本命令不下载缺失对象或镜像，不需要模型、密钥或上游工作区处于干净状态。下列命令均从 AetherOS 根目录运行。

```bash
export COMFY=/absolute/path/to/ComfyUI
python -IB scripts/aetheros_history.py verify --repo "$COMFY" --report docs/evidence/r3-06/report.json
# 拿到本地变更包时，用此命令同时核对实际补丁和上游许可证
python -IB scripts/aetheros_history.py verify --repo "$COMFY" --bundle /absolute/path/to/delivery
```

校验器用已冻结的原始回答重建两个表达式和统一差异，补回公开回执中省略的上游源码上下文，验证事件哈希、操作顺序、审批和用量，再执行三次隔离测试。成功返回 `verified` 并列出新的运行编号。回执里的 clean 是导出时的第二轮观测，与首次测试分别比对。事件链用于核对一致性，不提供外部签名或审批人身份认证。请只使用可信的本地账本和已核准的上游对象。

## 发起新任务

新生成还需要与清单匹配的 Hermes 和 Qwen 容器、本地 Ollama CPU 库、模型文件和工作进程。查看 [模型及宿主配置](../../../aetheros/history/proposal.py)。不支持付费回退。输入仅接收脱敏后的 problem 与 acceptance，采用针对本案例的关键词检查，仍需操作者核对语义。原始输入会进入私有账本及变更包。

```bash
umask 077
run=$(mktemp -d)
history_step() { python -IB scripts/aetheros_history.py --state "$run/events.sqlite" "$@"; }
history_step submit docs/evidence/r3-06/problem.json
# 每次检查输出后，将 HEAD_FROM_LAST_STEP 替换成上一步返回的 head
history_step submit docs/evidence/r3-06/request.json --previous HEAD_FROM_LAST_STEP
history_step decide reproduce --repo "$COMFY" --approve HEAD_FROM_LAST_STEP
history_step decide propose --repo "$COMFY" --approve HEAD_FROM_LAST_STEP
history_step status
history_step decide apply --repo "$COMFY" --approve HEAD_FROM_LAST_STEP
history_step decide test --repo "$COMFY" --approve HEAD_FROM_LAST_STEP
history_step decide export --repo "$COMFY" --approve HEAD_FROM_LAST_STEP --output "$run/delivery"
```

任一步可改用 `--reject` 结束。审批先落账再执行，旧版本或已消费的审批不能重用。仅明确的临时 Git 应用失败可重新审批一次。结果未知时停止，禁止自动重试。交付目录含 fix.patch、上游 LICENSE、report.json 和维护者说明。公开仓库只保存模型输出、摘要和回执，不打包 ComfyUI 源码。

## 边界

- [检出](../../../aetheros/history/snapshot.py) 仅从本地对象库读取固定父提交，校验树、文件和许可证。临时索引基于整个树，只检出目标模块、空包入口及许可证。每次应用均核对唯一改动路径和完整文件字节。原仓库的分支、索引和工作树不变。
- 宿主预选函数与两个可编辑位置。模型只收到本轮需求、父版本函数及回复结构，无仓库挂载、测试预期或后续提交。模型只能输出受限算术表达式，不能选择路径、命令或审批。模型原始回复逐字保留，宿主负责确定性拼接。
- [固定测试](../../../aetheros/history/contract.py) 使用无网络的只读 Docker 快照，导入完整 user_manager 模块，以空依赖替代 Web 与配置组件。测试使用真实临时目录和文件，控制两个时间来源，在宿主对照字段、数值、类型、相对路径与大小。独立样例在生成前冻结，随代码公开，不反馈给模型。未运行整套 ComfyUI 服务、GPU 工作流或上游 CI。
