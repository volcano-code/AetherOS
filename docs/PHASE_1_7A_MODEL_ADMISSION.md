# Phase 1.7a · 从 Issue 到待审改动

**2026-12-12，离线场景已实现。** 固定版本的真实 Hermes AIAgent 在独立容器里运行。模型服务、Issue 和审批决定均使用合成数据。真实供应商验收未运行。当前证据只能说明工程链路的行为，不能估算模型修复率。

## 面试演示

用同一个加法缺陷展示三种结果。一次命令生成一份脱敏 JSON，输出文件必须是新路径。云端运行可从 Cloud CI 的 `isolated-tests-docker` 下载 `model-proposal.json`。

| 场景 | 操作和预期证据 |
| --- | --- |
| 合法修改 | 四组算术输入先证明原始减法实现有错。受控提案只允许 `addition.py`。等待审批时文件保持原样，编辑和测试各取得独立决定，各消费一次许可。真实 registry worker 修改文件，第二个 Docker 环境运行同一套断言并通过，独立进程读回证据。 |
| 模型尝试修改测试 | 目标换成 `tests/test_contract.py`。提案以 `path_mismatch` 拒绝，不创建编辑意图，原始任务保持 CREATED。 |
| 模拟服务在请求后挂起 | 等待达到时限后返回 `unknown / deadline`，检查容器终止和移除。二次提交由持久预留拒绝。终止本地进程无法确认外部请求是否计费。 |

所有场景都会检查相同任务不能再次申请提案。执行时间 `elapsed_ms` 包括模型容器准备与清理，不包括人的等待、后续修改或测试。离线服务不返回虚构用量，`usage` 和费用为 null。每种场景各运行一次，不能推断生产延迟分布。

### 本地复现

需要可信 Linux x86_64 主机、系统 Docker CLI 和本地 socket、cgroup v2、Python 3.12+、uv 0.13.5。准备依赖和基础镜像需要联网，模型容器无外网。用项目根目录执行下列命令。不要把模型凭据放进仓库或镜像。

```bash
set -eu
bash scripts/verify_upstream_pin.sh
git submodule update --init --depth 1 vendor/hermes
run=$(mktemp -d)
export UV_PYTHON_INSTALL_DIR="$run/python"
bash scripts/ci/build_model_runtime.sh "$run/model.id"
uv venv --python 3.14.9 "$run/registry"
uv pip install --python "$run/registry/bin/python" ruamel.yaml==0.18.16
docker pull python:3.13-slim-bookworm
base=$(docker image inspect python:3.13-slim-bookworm --format '{{index .RepoDigests 0}}')
docker build --network=none --pull=false --build-arg BASE_IMAGE="$base" \
  --iidfile "$run/test.id" --file scripts/ci/test-runtime.Dockerfile scripts/ci
python3.12 scripts/aetheros_model_probe.py --image-id "$(cat "$run/model.id")" \
  --test-image-id "$(cat "$run/test.id")" --hermes-python "$run/registry/bin/python" \
  --output "$run/model-proposal.json"
echo "$run/model-proposal.json"
```

### 设计与证据边界

1. 宿主从已核对仓库的 GitHubBase 和 Issue 快照选一个既有文件，由 [ProposalContext](../aetheros/tasks/model_proposal.py) 绑定任务、Issue 全量摘要、revision、路径和源文件摘要。独立演示直接提供固定快照。Issue 只作数据。模型只能提交关联摘要、原路径、完整替换文本和单行解释。解析拒绝重复字段、未知字段、超限、错版本和无效修改。
2. [提案服务](../aetheros/tasks/proposal_run.py) 采用 SQLite 事务同时检查 task、Issue 与独立提案流的版本。先预留一次调用，再启动运行时。结果以预留事件为条件写入。崩溃后孤立的预留仍占用名额。模型输出无权授予许可。当前未持久化待转换的候选正文，进程在结算与准备审批间崩溃时不能自动重建正文或重发模型请求。
3. [模型容器](../aetheros/integrations/hermes/proposal_runtime.py) 使用独立镜像，依据 Git archive 和 Hermes 自带 uv.lock 构建，Python 3.14.9。镜像 ID 由可信宿主决定，标签检测配置漂移，不能证明任意镜像可信。容器只读、无项目挂载、无外网、非 root、去掉 Linux capabilities、无 Docker 日志、64 MiB 临时目录、1 GiB RAM、2 CPU、64 PID。执行前检查容器配置，退出后核实状态和删除。Docker 管理命令有独立的 8 秒超时，清理可能超出回合期限。宿主失联或 Docker 出错时要查清残留状态。
4. [桥接器](../aetheros/integrations/hermes/proposal_bridge.py) 在容器内建立空白 HOME 和回环 HTTP 服务，固定 65,536 上下文窗口和非流式请求。关闭记忆、后台复核、用户上下文和模型工具。Hermes 仍会导入内置模块和发起本地模型元数据探测，后者在容器内拒绝。仅核对 Chat Completions 请求中的模型、角色、无工具和相同用户正文。宿主接收一次请求信号，用自己的 Harness 提示词与已绑定上下文重建请求，不透传 Hermes 自动拼接的机器信息、HTTP 头、任意 URL 或额外消息。模型响应只返回助手文本与经验证的用量。回合身份、返回内容、关闭和正常退出都要吻合。
5. [请求预算](../aetheros/integrations/hermes/completion.py) 将提案次数、迭代和对外请求分别限为 1。默认请求上限 8 KiB，供应商响应上限 128 KiB，提案 64 KiB，文件 16 KiB。输入 10,000 token，输出 1,024 token。发送前用 UTF-8 字节数加 256 做保守筛选，收到返回值后核对 usage。预估费用按 [DeepSeek 公开价格](https://api-docs.deepseek.com/quick_start/pricing) 的 2026-12-12 Flash 高峰未命中缓存价上取整。估算不能代替分词器、账单或供应商额度。无用量时不会填零，真实模式拒收该结果。
6. [prepare_candidate](../aetheros/tasks/workspace.py) 复核已接受的提案、当前文件内容及原 Issue 绑定，在现有事务内追加关联事件。候选必须重新走原始 owner、capability、精确审批与单次许可约束。模型与测试各用一个隔离环境。演示审批是独立的宿主测试决定，未在本次模型演示中操作浏览器。既有认证审批测试和 GitHub 交付测试独立运行。

### 版本比较和后续验收

参见[上游源码审查](HERMES_MODEL_SURFACE.md)。本地分别构建固定提交和候选，独立运行同一短输入及固定 JSON 应答。各版均完成导入、初始化、一次请求、关闭和容器清理。两次短输入分别观察到 7 次本地元数据拒绝。模块数是调用完成时以 `plugins.` 为前缀的 Python 模块数量，并非可用工具数。元数据探测次数可能随运行变化。

| 实测对象 | 当前 gitlink | v1.0.2 候选 |
| --- | --- | --- |
| 上游提交 | `f7e2898a` | `750c82d8` |
| CPython | 3.14.9 | 3.14.9 |
| uv.lock SHA-256 前缀 | `3501084a` | `f5d8a4ac` |
| 模块数及名称列表摘要前缀 | 78 / `3f7d3b80` | 74 / `6bff19c1` |
| 外部模型调用 | 0 | 0 |

**保留当前 gitlink。** 候选只做隔离兼容性对照，未通过全量回归、供应商验收或新增依赖审计。控制面标准库依赖保持不变。CI 的包审计针对控制面，不能覆盖所有 Hermes 与镜像依赖。旧 [Phase 1 adapter](PHASE_1.md) 已改为显式回环配置，限制进程组与输入输出，仅供可信本地夹具使用。

[独立供应商验收脚本](../scripts/aetheros_live_model_smoke.py) 默认返回 blocked，退出码 2。CI 只运行离线探针，禁止给 PR 代码提供凭据。未来另行获得授权及额度后，受信本机必须同时具备干净提交、专用环境变量 `AETHEROS_LIVE_DEEPSEEK_KEY`、对应的 `--authorized-commit`、不可变 `--image-id`、工作区外持久 `--ledger`、`--max-estimated-micro-usd` 与 `--allow-one-paid-request`。只允许一次合成算术提案，不能执行编辑、测试或发布。真实服务响应协议、返回的模型名和账单尚未验证。

后续优先固定更多开发任务及独立判题，再将开发测试反馈用于最多一次修复。需要新的尝试预算和变更后的独立审批。保留集不能用于修复提示。对照任务应同时报告启动数、阻塞数、首次及最终通过数、延迟、可用的用量和成本。
