# Hermes 模型提案进程准入核对

2026-12-12 依据 [ADR 0006](adr/0006-evidence-led-runtime-evolution.md) 核对上游源码。建议保留 `vendor/hermes` 当前 gitlink。候选涉及启动、路由、工具加载和额外请求路径的变化，尚无完整回归证据支持升级。

- 当前版本 [`f7e2898aaefc8f967dbf7345e3999a65672fe60e`](https://github.com/NousResearch/hermes-agent/tree/f7e2898aaefc8f967dbf7345e3999a65672fe60e)
- 比较候选 [v1.0.2 · `750c82d8c6ea29fe0d431cd71d4baef86692eb64`](https://github.com/NousResearch/hermes-agent/tree/750c82d8c6ea29fe0d431cd71d4baef86692eb64)

## 静态观察与验收条件

前两列链接指向固定提交。最后一列列出需要通过实测确认的约束，不能据此认定已经生效。

| 当前版本 | v1.0.2 候选 | 提案进程的验收条件 |
| --- | --- | --- |
| [启动][启动-pin] 时检查依赖，可能切换解释器并重新执行进程。[导入][导入-pin] 时读取 Hermes home 及源码根的 `.env`。 | 保留[启动][启动-tag]和[导入][导入-tag]路径，Windows 重启改用 `call_relaunched`。 | 在导入前隔离环境和工作目录，排除额外凭据文件。核对实际解释器、依赖和启动期间的文件及网络活动。 |
| [初始化][初始化-pin] 先构建客户端，再执行[工具加载][工具加载-pin]。恢复迁移、发现插件后才调用 `model_tools.get_tool_definitions`。 | [初始化][初始化-tag]顺序相近。[工具加载][工具加载-tag] 改走 `tools.schemas` 和 `tools.toolsets`，[旧模块][旧模块-tag] 还会导入 `tools.calls`。 | 禁用记忆、背景审查和上下文文件，核查实际加载插件。模型请求须无工具定义，工具执行次数须为零。空工具列表仍允许初始化代码运行。 |
| [OpenAI 兼容客户端][OpenAI 兼容客户端-pin] 在密钥与地址齐备时走显式配置，否则可进入[自动路由][自动路由-pin]及回退。 | [OpenAI 兼容客户端][OpenAI 兼容客户端-tag] 保留分支。[自动路由][自动路由-tag] 传入按服务商绑定的地址，回退可切换到 Anthropic 协议。 | 只准宿主指定的服务商、模型、协议及端点。核对发出的请求和实际服务模型，排除隐式凭据、回退和额外请求。 |
| [会话入口][会话入口-pin] 转交 `conversation_loop`。每轮另有[重试逻辑][重试逻辑-pin]，`api_max_retries` [默认值][默认值-pin]为 3，最小为 1。 | [会话入口][会话入口-tag] 增加当前主机能否运行该配置的检查。[重试逻辑][重试逻辑-tag]及[默认值][默认值-tag]保留。 | 区分提案次数、内部迭代和实际请求。让请求出口限制次数、输出及时间，超额请求在转发前拒绝。 |
| [正常回合结果][正常回合结果-pin] 含状态、路由、`api_calls` 及会话级用量。[初始费用][初始费用-pin]为 0，状态为 `unknown`。[辅助调用记账][辅助调用记账-pin] 可能缺失。 | [正常回合结果][正常回合结果-tag]、[初始费用][初始费用-tag]和[辅助调用记账][辅助调用记账-tag]有相同限制。 | 中断、失败、部分完成均拒收。仅把符合约束的输出作为待审数据。用供应商响应核验用量，估价标明依据，缺失记为不可用。日志不含消息、推理和凭据。 |
| OpenRouter 路径可启动[元数据预热][元数据预热-pin]线程。[关闭][关闭-pin]时分步释放任务、子 Agent、客户端和会话资源。 | 保留[元数据预热][元数据预热-tag]，另有条件触发的[提示缓存保温请求][提示缓存保温请求-tag]。[回合结束][回合结束-tag]按会话处理，[关闭][关闭-tag]时请求取消。 | 禁止额外模型请求。验证正常结束、超时和取消后的后台请求、子孙进程及退出码。`close()` 多处容错，返回本身不足以证明全部资源已释放。 |
| [基础依赖][基础依赖-pin]针对 Python 3.14，OpenAI SDK 固定为 2.54.0。 | [基础依赖][基础依赖-tag]中 3.14 新列入 `defusedxml==0.7.1`、`aiohttp==3.14.5`、`qrcode==7.4.2`，Windows 的 `pywinpty` 下限从 [3.0.5][3.0.5-pin] 升至 3.1.2。 | 分环境安装、记录实际解析版本及依赖审计结果。此处只比较直接依赖声明。 |

## 仍需独立举证

1. 在两套干净环境分别运行真实 `AIAgent` 构造、单轮会话与关闭，记录上述边界。窄 registry 探针和模拟进程只能验证各自覆盖的路径。
2. 真实供应商验收需已授权的配置及额度。报告关联源码、模型、用量、延迟、费用来源和失败类别。未取得结果时保留阻塞状态。
3. 候选替换前还需通过[发布门槛](RELEASE_GATES.md)中的既有回归。本文只记录源码检查，未修改 gitlink，也未执行模型调用。

[启动-pin]: https://github.com/NousResearch/hermes-agent/blob/f7e2898aaefc8f967dbf7345e3999a65672fe60e/hermes_bootstrap.py#L588-L624
[导入-pin]: https://github.com/NousResearch/hermes-agent/blob/f7e2898aaefc8f967dbf7345e3999a65672fe60e/run_agent.py#L93-L101
[启动-tag]: https://github.com/NousResearch/hermes-agent/blob/750c82d8c6ea29fe0d431cd71d4baef86692eb64/hermes_bootstrap.py#L708-L747
[导入-tag]: https://github.com/NousResearch/hermes-agent/blob/750c82d8c6ea29fe0d431cd71d4baef86692eb64/run_agent.py#L93-L101
[初始化-pin]: https://github.com/NousResearch/hermes-agent/blob/f7e2898aaefc8f967dbf7345e3999a65672fe60e/agent/agent_init.py#L2152-L2196
[工具加载-pin]: https://github.com/NousResearch/hermes-agent/blob/f7e2898aaefc8f967dbf7345e3999a65672fe60e/agent/agent_init.py#L996-L1023
[初始化-tag]: https://github.com/NousResearch/hermes-agent/blob/750c82d8c6ea29fe0d431cd71d4baef86692eb64/agent/agent_init.py#L2127-L2171
[工具加载-tag]: https://github.com/NousResearch/hermes-agent/blob/750c82d8c6ea29fe0d431cd71d4baef86692eb64/agent/agent_init.py#L970-L997
[旧模块-tag]: https://github.com/NousResearch/hermes-agent/blob/750c82d8c6ea29fe0d431cd71d4baef86692eb64/model_tools.py#L1-L20
[OpenAI 兼容客户端-pin]: https://github.com/NousResearch/hermes-agent/blob/f7e2898aaefc8f967dbf7345e3999a65672fe60e/agent/agent_init.py#L892-L917
[自动路由-pin]: https://github.com/NousResearch/hermes-agent/blob/f7e2898aaefc8f967dbf7345e3999a65672fe60e/agent/agent_init.py#L751-L783
[OpenAI 兼容客户端-tag]: https://github.com/NousResearch/hermes-agent/blob/750c82d8c6ea29fe0d431cd71d4baef86692eb64/agent/agent_init.py#L852-L888
[自动路由-tag]: https://github.com/NousResearch/hermes-agent/blob/750c82d8c6ea29fe0d431cd71d4baef86692eb64/agent/agent_init.py#L749-L780
[会话入口-pin]: https://github.com/NousResearch/hermes-agent/blob/f7e2898aaefc8f967dbf7345e3999a65672fe60e/agent/turn_facade.py#L22-L47
[重试逻辑-pin]: https://github.com/NousResearch/hermes-agent/blob/f7e2898aaefc8f967dbf7345e3999a65672fe60e/agent/conversation_loop.py#L1736-L1745
[默认值-pin]: https://github.com/NousResearch/hermes-agent/blob/f7e2898aaefc8f967dbf7345e3999a65672fe60e/agent/agent_init.py#L1274-L1278
[会话入口-tag]: https://github.com/NousResearch/hermes-agent/blob/750c82d8c6ea29fe0d431cd71d4baef86692eb64/agent/turn_facade.py#L42-L71
[重试逻辑-tag]: https://github.com/NousResearch/hermes-agent/blob/750c82d8c6ea29fe0d431cd71d4baef86692eb64/agent/conversation_loop.py#L1771-L1780
[默认值-tag]: https://github.com/NousResearch/hermes-agent/blob/750c82d8c6ea29fe0d431cd71d4baef86692eb64/agent/agent_init.py#L1249-L1253
[正常回合结果-pin]: https://github.com/NousResearch/hermes-agent/blob/f7e2898aaefc8f967dbf7345e3999a65672fe60e/agent/turn_finalizer.py#L821-L855
[初始费用-pin]: https://github.com/NousResearch/hermes-agent/blob/f7e2898aaefc8f967dbf7345e3999a65672fe60e/agent/agent_init.py#L2023-L2035
[辅助调用记账-pin]: https://github.com/NousResearch/hermes-agent/blob/f7e2898aaefc8f967dbf7345e3999a65672fe60e/agent/aux_accounting.py#L47-L67
[正常回合结果-tag]: https://github.com/NousResearch/hermes-agent/blob/750c82d8c6ea29fe0d431cd71d4baef86692eb64/agent/turn_finalizer.py#L839-L873
[初始费用-tag]: https://github.com/NousResearch/hermes-agent/blob/750c82d8c6ea29fe0d431cd71d4baef86692eb64/agent/agent_init.py#L1998-L2010
[辅助调用记账-tag]: https://github.com/NousResearch/hermes-agent/blob/750c82d8c6ea29fe0d431cd71d4baef86692eb64/agent/aux_accounting.py#L109-L130
[元数据预热-pin]: https://github.com/NousResearch/hermes-agent/blob/f7e2898aaefc8f967dbf7345e3999a65672fe60e/agent/agent_init.py#L403-L410
[关闭-pin]: https://github.com/NousResearch/hermes-agent/blob/f7e2898aaefc8f967dbf7345e3999a65672fe60e/run_agent.py#L969-L998
[元数据预热-tag]: https://github.com/NousResearch/hermes-agent/blob/750c82d8c6ea29fe0d431cd71d4baef86692eb64/agent/agent_init.py#L403-L410
[提示缓存保温请求-tag]: https://github.com/NousResearch/hermes-agent/blob/750c82d8c6ea29fe0d431cd71d4baef86692eb64/agent/prompt_cache_lifecycle/__init__.py#L9-L41
[回合结束-tag]: https://github.com/NousResearch/hermes-agent/blob/750c82d8c6ea29fe0d431cd71d4baef86692eb64/agent/conversation_loop.py#L1868-L1873
[关闭-tag]: https://github.com/NousResearch/hermes-agent/blob/750c82d8c6ea29fe0d431cd71d4baef86692eb64/run_agent.py#L986-L1017
[基础依赖-pin]: https://github.com/NousResearch/hermes-agent/blob/f7e2898aaefc8f967dbf7345e3999a65672fe60e/pyproject.toml#L10-L41
[基础依赖-tag]: https://github.com/NousResearch/hermes-agent/blob/750c82d8c6ea29fe0d431cd71d4baef86692eb64/pyproject.toml#L10-L171
[3.0.5-pin]: https://github.com/NousResearch/hermes-agent/blob/f7e2898aaefc8f967dbf7345e3999a65672fe60e/pyproject.toml#L159-L161
