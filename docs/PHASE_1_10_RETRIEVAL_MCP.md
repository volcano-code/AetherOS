# Phase 1.10 · 跨文件检索与只读 MCP

[查看实测结果与逐题交互报告](evidence/phase1-10/README.md) · [下载原始对照记录](evidence/phase1-10/comparison.json)

如何用一份源码回答两个结果不同的 Issue？在 `packing_a` 和 `packing_b` 中，题面和待改的 `src/solution.py` 完全相同。每箱容量来自只读文件 `src/packing.py`，分别是 8 件和 12 件。装 25 件货物应返回 4 箱和 3 箱。第二对 `renewal_a`、`renewal_b` 把续费宽限期由 24 小时改为 72 小时，过期 48 小时后的答案随之改变。

本实验在工作台之外运行。原有提案进程继续禁用模型可见工具。没有调用外部模型，也没有让检索器访问任意 Git 项目、用户工作区或私有题库。

## 先在本机复算检索

从仓库根目录运行。只需 Python 3.12 或 3.13 和标准库，无需 Docker 或 Hermes 子模块。

```bash
python -I scripts/aetheros_retrieval.py replay --input docs/evidence/phase1-10/comparison.json
python -I scripts/aetheros_retrieval.py baseline > /tmp/aetheros-baseline.json
python -m unittest discover -s tests -p 'test_retrieval*.py' -v
```

[公开语料](../evals/retrieval/v1.json)包含 10 份合成 Python 快照、8 种不同的题面与目标文件组合、51 份只读参考文件、12 处标注。一个快照仅有一个待改文件，本实验不执行文件中的代码，也不写入修改。每例以排序、紧凑、UTF-8 编码的文件映射的 SHA-256 标识版本。这个版本号是内容摘要。它和 Git 提交号分别记录。

- [索引](../aetheros/retrieval/index.py)把每条顶层 Python 语句切成一个片段。只接收受信宿主给定的内存快照，最多 8 个文件，每个最多 4096 字节。拒绝隐藏路径、越界路径和受限名称。路径检查无法识别所有敏感内容，所以入口仅加载摘要固定的公开样例。
- 每个引用包含版本、相对路径、从 1 开始的闭区间行号、原文和原文摘要。单段最多 1024 字节。注释、字符串中的指令只作为待检索数据。
- [评测器](../aetheros/retrieval/benchmark.py)仅用原始 Issue 查询。标注与说明只在宿主评分时使用。固定上下文包括题面、目标路径和原始代码。其他三种策略在相同的 1200 UTF-8 字节上限内追加最多 3 条引用。计入 JSON 结构、摘要和正文。保留能容纳的最长排名前缀。前一条放不下就停止，不跳过它挑小片段。
- 路径策略按文件名主体，符号策略按顶层函数、类和赋值名排序。完整标识符优先，再计不同子词的交集。BM25 以片段源码为文档，取 k1 = 1.2 和 b = 0.75。三者按 ASCII 大小写边界、下划线、标点和数字分词，同分按路径与行号排序。只保留正分结果。

### 如何解读结果

Recall@k 先对每例计算前 k 条命中的标注数除以本例全部标注数，再对 10 份快照取平均。完整覆盖要求命中该例的全部标注。引用精确率按所有命中条数除以所有实际纳入的引用条数计算。固定上下文没有只读引用，因此召回为 0，精确率为空。这个零值由样例选择和指标定义决定，不能反推模型答题结果。

评分前从原始源码独立切片，核对所有排名结果，包括超出上下文预算的片段。错误版本、伪造正文、重复引用或非完整标注粒度都会使整次评测失败。来源有效率只描述通过这些校验的记录。来源真实的片段也可能与问题无关。

## 两个工具如何接入 Hermes

```mermaid
flowchart LR
    A["宿主选择快照与题面"] --> B["本地检索与预期结果"]
    B --> C["独立审批与一次性许可"]
    C --> D["断网容器 · Hermes MCP 客户端"]
    D -->|stdio| E["只读服务 · search / read"]
    E --> D
    D --> F["比对返回值与原始引用"]
    B --> F
    F --> G["SQLite 结算与离线报告"]
```

[宿主](../aetheros/retrieval/host.py)把所有者、任务、会话、目标、查询、版本、工具签名、服务身份和镜像 ID 绑定到调用。每次调用由测试宿主合成独立决定，复用 [DispatchGateway](../aetheros/effects/gateway.py) 消耗一次性许可。拒绝跨用户、跨会话、重复消费和审批后的清单漂移。这个测试路径没有真人逐次审批。

[传输层](../scripts/ci/retrieval_transport.py)为每个快照启动一个独立 Linux 容器，非特权用户、只读根、无网络、无宿主挂载、无新增权限，限制 CPU、内存、进程和临时存储。宿主先检查容器，再发送文件映射和目标路径。客户端和只读服务在同一容器内通过标准流通信。服务能读到这份合成快照，故不把秘密或评分标注装入容器。镜像 ID 由受信操作者选择，标签仅辅助发现漂移。

[客户端](../scripts/ci/retrieval_hermes.py)复用固定 Hermes 版本的 MCPServerTask、会话协商、调用锁和原生 stdio 调用处理，使用 MCP SDK 2.3.0 与协议 2025-11-25。AetherOS 限制原始帧、严格校验响应与消息编号。不会启动全局服务发现、自动重连、工具注册、采样或用户信息收集。该实现用到 Hermes 私有接口，升级前要重跑协议和进程测试。

[服务](../scripts/ci/retrieval_server.py)只允许初始化、就绪通知、一次工具清单和最多 16 次工具调用。每次会话只绑定一份版本。宿主允许以原始题面和指定策略调用 `search`，随后只允许对已验证的命中行段调用 `read`。协议帧上限 32768 字节，单个工具文本结果上限 12288 字节，客户端调用预算 3 秒，宿主单次交换 5 秒，容器启动与握手共用 20 秒交换预算。宿主和容器工具完全比对后才结算成功。已消耗许可的中断可能保留 UNKNOWN，不自动重试。

## 用已缓存的依赖重跑 MCP

要求本机 Docker、已准备的[提案镜像](../scripts/ci/build_model_runtime.sh)、干净 Git 检出和 6 个已解压的纯 Python wheel。构建过程不联网，不安装控制面依赖。只在本机已有这些材料时运行。变量 `run` 指向已有的本机运行目录，其中 `model.id` 是受信镜像 ID。

```bash
out=$(mktemp -d)
python -I scripts/ci/build_retrieval.py --base "$(cat "$run/model.id")" --output "$out/image.id"
python -I scripts/aetheros_retrieval.py compare --image-id "$(cat "$out/image.id")" --run-dir "$out/trial"
python -I scripts/aetheros_retrieval.py replay --input "$out/trial/report.json"
```

[镜像构建器](../scripts/ci/build_retrieval.py)默认检查本地 uv 缓存。也可用 `--cache` 指定目录，每个解压树以 `包名==版本` 命名。构建器先固定各自 RECORD 摘要，再检查并只复制列出的文件。额外依赖为 mcp 和 mcp-types 2.3.0、httpx2 和 httpcore2 2.15.1、opentelemetry-api 1.45.2、sse-starlette 3.7.0。上游锁文件的 sse-starlette 为 3.5.0。本机没有该版本，实验镜像单独固定了 3.7.0 供 SDK 导入。实验只启用 stdio。原提案镜像和 Hermes gitlink 保持不变。

运行目录必须是仓库外的新目录。失败时保留已落盘的本地账本，不发布成功报告。成功报告按顺序保留每次调用的参数、结果、动作和结算摘要及计时，不包含源码和私有标识。复算会重新生成直接调用与预期读取计划，核对摘要、评分和延迟分位数。公开文件无法独立证明测试主机可信或测量值真实，核查原始许可需使用该次本地 SQLite 账本。

以下命令在同一镜像内用真实 Hermes 和 SDK 对接受控测试服务。覆盖一个正常对照和十个异常场景，包括返回异常、未准入回调、超时、取消与禁止重试。

```bash
docker run --rm --pull=never --network=none --read-only --user=65532:65532 \
  --security-opt=no-new-privileges --cap-drop=ALL --log-driver=none \
  --pids-limit=64 --memory=1g --memory-swap=1g --cpus=2 \
  --tmpfs=/tmp:rw,nosuid,noexec,nodev,size=64m,mode=1777 \
  --entrypoint=/opt/python/bin/python "$(cat "$out/image.id")" \
  -IB /opt/probe/test_retrieval_hermes.py --native
```

## 使用决策

单机实验继续优先直接调用。MCP 保留为显式启用的兼容性探针。这里只使用同一索引和算法，协议路径增加进程隔离、调用和清理开销。计时从已建索引的直接调用或已握手的 RPC 开始，包含对应实现的计算和传输，排除审批与账本结算。另按快照统计容器准备至就绪的耗时。每个计划项只测一次，固定策略顺序，分位数按最近秩计算。该实验无法证明真实业务中的时延或成本收益。

三种策略都漏掉了 `yard` 的装卸位数量。可为这类术语差异另建未参与调参的样例，先比较词汇映射与当前基线，再决定是否引入向量检索。当前未启用 embedding、重排或向模型自动注入检索内容。
