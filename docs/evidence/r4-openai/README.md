# OpenAI 单次实测与多步 Agent 联调

2026-12-21 · 两次真实请求只使用同一合成加法任务。退款 Agent 的多步验证使用脚本回复，外部模型调用为零。浏览器工作台、原有评测和保留集没有启用云端模型。

后续的 [R4-02 东区退款实测](../r4-02/README.md) 使用了真实多步调用，单独记录人工审批与断网测试结果。

## 真实接口与补丁校验

| 单次请求 | 输入 / 输出 token | 接口耗时 | 应用结果 |
| --- | --- | --- | --- |
| [原始请求](https://github.com/volcano-code/AetherOS/commit/a36708aaf37153003186ad714b5225c2ff93de01) | 237 / 84 | 3,772 ms | 接口成功，宿主以 `invalid_schema` 拒收 |
| [严格结构化输出](https://github.com/volcano-code/AetherOS/commit/bdd3bd6503dacd6f89f2bb60eb5f54e7e9b6c62a) | 362 / 93 | 3,201 ms | `accepted`，候选与预期一致 |

使用 [GPT-5.4 nano](https://developers.openai.com/api/docs/models/gpt-5.4-nano) 的固定快照 `gpt-5.4-nano-2026-03-17`。第一次仅指定 JSON 对象，返回值未通过顶层结构检查。账本只保存摘要和受控错误码，无法还原确切的错误字段。第二次在独立授权后启用 [严格 JSON Schema](https://developers.openai.com/api/docs/guides/structured-outputs)，限定五个必填字段、版本、文件路径和上下文摘要，保留 [原有宿主校验](../../../aetheros/tasks/model_proposal.py)。两次都未调度编辑。

复验用 `content_digest(WorkspaceEdit(context.path, context.source_sha256, AFTER).to_dict())` 计算[已知加法修复](../../../scripts/aetheros_model_probe.py)的候选摘要，与第二次账本的 `candidate_digest` 一致。随后用断网 Docker 分别测试固定的原版和匹配的修复版，原版复现断言失败，修复版通过 4 组输入。单个合成例子不能估计真实仓库的修复率。

## 多步 Agent

[命令行](../../../scripts/aetheros_openai_agent.py) 仅开放三个公开的退款样例。[宿主](../../../aetheros/tasks/openai_agent.py)逐步构建 [OpenAI 函数调用](https://developers.openai.com/api/docs/guides/function-calling) 参数，要求一次一个动作，禁用并行工具。模型只能搜索、选择搜索排名、提交候选或停止。检索查询、读取范围、目标路径和审批权限由宿主控制。每次读取都要经过 MCP 校验，缺少政策原文时不得提交候选。

[离线运行记录](offline.json) 对应 [8e4e0ca](https://github.com/volcano-code/AetherOS/commit/8e4e0ca11b5bc39f9e541594c6917188dee7c69d)。模型回复和审批为预设数据，检索、文件编辑和容器测试实际执行。

| 场景 | 动作 | 实际检查 |
| --- | --- | --- |
| UTC+8，第 7 天可退 | search → read → propose | 编辑一次，隔离测试通过 4 组输入 |
| UTC−5，第 3 天不可退 | search → read → propose | 编辑一次，隔离测试通过 4 组输入 |
| 缺少退款政策 | search → stop | 没有候选、编辑或测试 |

### 离线复验

准备[固定的 Hermes、MCP 和测试镜像](../r3-04/README.md)及本机 Hermes 工作进程解释器。离线命令不读取密钥。审批模拟仅接受上述已知样例的精确参考补丁，临时工作区结束后清理。

```bash
python -IB scripts/aetheros_openai_agent.py offline \
  --image-id "$IMAGE_ID" --test-image-id "$TEST_IMAGE_ID" \
  --hermes-python "$HERMES_PYTHON"
python -B -m unittest discover -s tests -p 'test_openai*.py'
```

### 单独授权的真实模型入口

`live` 会产生费用，本轮未运行。使用[仓库外密钥文件](../r4-01/README.md#可选的独立付费入口)和新的私有状态目录。仅在核准提交、样例和整轮费用后使用。上限为 4 次请求、1 次检索、2 次读取，每次最多输出 1,024 个 token。整轮预检按 13,120 微美元估算，实际计费以供应商为准。每步记录用量、延迟和动作摘要。不自动重试。创建状态目录中的 `CANCEL` 文件可在动作边界请求停止，不能撤销已经发出的请求。

```bash
python -IB scripts/aetheros_openai_agent.py live --case refund_east \
  --image-id "$IMAGE_ID" --authorized-commit "$REVIEWED_COMMIT" \
  --key-file "$PRIVATE_DIR/openai.local.toml" --state "$PRIVATE_DIR/agent-run-01" \
  --max-requests 4 --max-estimated-micro-usd 13120 --allow-paid-agent
```

真实模型入口只保存待审候选。已存在的状态目录会阻止再次运行。通过校验时，目录中包含私有候选、账本及 `unreviewed.patch`。候选在人工审核前不会执行。此入口不自动修改仓库、运行候选代码或创建 PR。
