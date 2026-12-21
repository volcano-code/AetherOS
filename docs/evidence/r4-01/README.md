# R4-01 · 试用准备与 humanize #320 接入

2026-12-21 · [演练代码 b8ae16e](https://github.com/volcano-code/AetherOS/tree/b8ae16ebf82c6e7493fd249cd769bee5fd82c56c) · [前一版工作台 ed3c127](https://github.com/volcano-code/AetherOS/tree/ed3c127d5ef1b806cd002c3cce94381874a71aea)

## 01A　首次试用准备

[参与者说明](consent.md) · [参与者任务卡](participant.md) · [主持流程、邀请草稿和空白观察卡](observer.md) · [脚本对照](controls.json) · [本地模型自测](local.json)

本轮邀请 0 人，参与者 0 人。下面是浏览器自动化验收。无真人用时、采纳或误批数据。预设候选和现场生成分开计数。

| 模式 | 结果 |
| --- | --- |
| 预设候选，AB 和 BA 两个顺序 | 共四场。每次从空队列开始。A 卡候选独立检查 4/5，脚本两次拒绝后均为 0 次受审批执行。B 卡 6/6，两次均逐步授权，核对 Git 父提交和交付内容 |
| 本地 Qwen3 8B，配置 #13 | 1 次推理，559 token，脚本逐步批准 3 次，本地模拟交付。下载件新副本复验开发 3/3、独立 5/5。含反馈和轨迹共 38.845 秒，含复验 1.359 秒 |
| 隔离和清理 | 四个对照会话和一个本地模型会话均检查撤销后凭证失效、临时目录移除。没有访问生产服务、发送邀请或调用付费 API |

### 启动

Linux 主机需本地 Docker、Git、Python 3.12 或 3.13、固定 Hermes 检出和独立的 Hermes Python。复用 [R3 工作台](../../../README.md) 的模型执行镜像。控制脚本还需 Playwright 和 Uvicorn，本轮使用缓存的 Playwright 1.65.2、Uvicorn 0.54.0 与 Chrome 144。工程锁定的 Uvicorn 0.55.0 仍未验证。真人界面需桌面会话，脚本演练可无头运行。

以下命令从项目根目录运行。环境变量只提供公开镜像摘要和本机工作路径。HOST_PYTHON 指向有浏览器依赖的解释器。测试基础镜像须已在本地，命令不拉取远程依赖。

```bash
base=python@sha256:44cf1793efa7c7a476bb0f2cff81443f4a072c90c1cb127e2924933daa3e8c64
docker image inspect "$base" >/dev/null || exit 1
stage=$(mktemp -d)
cp scripts/ci/test-runtime.Dockerfile "$stage/Dockerfile"
docker build --network=none --pull=false --build-arg BASE_IMAGE="$base" --iidfile "$stage/test.id" "$stage"
export TEST_IMAGE="$(cat "$stage/test.id")"
export HERMES_IMAGE=sha256:79157d6e6006bc59c30c65206a99a45842e51ab9c7c906a48896c3cb19307b53
trial=("$HOST_PYTHON" -B scripts/aetheros_trial.py --hermes-python "$HERMES_PYTHON" --image-id "$HERMES_IMAGE" --test-image-id "$TEST_IMAGE")
"${trial[@]}" check
"${trial[@]}" session
```

session 每次启动一个新浏览器和空状态目录，自动登录后由参与者操作。关窗后退出、撤销临时凭证、清理。每张卡单独执行一次。check 只供主持人预检，使用预设候选和自动审批，会把观察结果写到标准输出，不应用于参与者会话。

准备好 [R3 本地模型与 MCP 依赖](../r3-04/README.md) 后可执行 `"${trial[@]}" session --agent`。此时由参与者决定是否下载，脚本会自动对临时下载件复验，并把结果显示在主持终端，下载件随后删除。这个环节应计为用户触发、程序复验。可用 `"${trial[@]}" check --agent` 做一次独立自测。两条路径均不启用付费后备。关闭浏览器前等待正在执行的步骤结束，异常退出需要核对临时状态。

## 01B　负带分数重复负号

[上游 #320](https://github.com/python-humanize/humanize/pull/320) · [父版本](https://github.com/python-humanize/humanize/commit/976484a655df046aa6849f440a4f0cd44fc4918c) · [修复版本](https://github.com/python-humanize/humanize/commit/c2c410c1521a3b1eb3efef52f3b06c2e42f7b92b) · [四次原始观测](humanize.json)

对两个固定提交使用同一份修复版 tests/test_number.py 中的 test_fractional。直接从本地 Git 对象读取六个包模块，补上构建时生成的版本字段占位值 0+offline。原始模块、许可证和测试都来自固定 Git 对象。容器使用 Python 3.12.16、pytest 9.2.0 和断网只读快照。两次各自新建父版本和修复版快照，执行相同的 20 个原生参数化用例并直接观察 8 个输入。

| 输入或检查 | 旧版两次 | 修复版两次 |
| --- | --- | --- |
| -1.3 | `-1 -3/10` | `-1 3/10` |
| -2.5 | `-2 -1/2` | `-2 1/2` |
| -0.5 | `-1/2` | `-1/2` |
| 原生用例 | 18/20 | 20/20 |

仅当旧版恰好出现这两次断言失败，修复版全部通过，两版额外观察逐项符合预期，才接受记录。依赖缺失、收集异常、跳过和容器失败均不算复现。保留上游 MIT 许可证及 [LICENCE](https://github.com/python-humanize/humanize/blob/c2c410c1521a3b1eb3efef52f3b06c2e42f7b92b/LICENCE) 摘要。本仓库仅发布接入代码、校验信息与观测汇总，不附上游包副本。P0 是历史修复试点，未运行全仓测试，未让模型生成补丁，不纳入之后的六题评测。

### 本地复验

HUMANIZE_REPO 可指向包含上述两个提交的普通或裸 Git 仓库。需已缓存 pytest、iniconfig、packaging、pluggy 和 pygments 的锁定版本。构建脚本只使用 uv 离线缓存。容器复建后的镜像 ID 可变化，请传入本机具体镜像 ID，原始观测中的镜像 ID 仅用于追溯。

```bash
PYTHON="$HOST_PYTHON" bash scripts/ci/build_humanize_runtime.sh "$TEST_IMAGE" "$stage/pytest.id"
"$HOST_PYTHON" -IB scripts/aetheros_humanize.py --repo "$HUMANIZE_REPO" --test-image-id "$(cat "$stage/pytest.id")"
python -B -m unittest discover -s tests -p 'test_r4_pilot.py'
```

### 可选的独立付费入口

上述离线复验均不需要密钥。[单次算术探针](../../../scripts/aetheros_live_model_smoke.py) 可以单独验证 OpenAI 接入。只发送合成加法任务，不发送试用记录或 humanize 仓库内容，不执行模型生成的代码。

在仓库外的私有目录创建 `openai.local.toml`，权限设为 `0600`，仅在本机编辑下方双引号里的值。不要把密钥放入命令行、聊天、源码、截图或公开包。

```toml
api_key = ""
```

默认使用 OpenAI。文件须由本人拥有，不能是链接。缺少文件、文件名与服务商不匹配、权限过宽或内容不合规时会停止。OpenAI 路径不从环境变量读取密钥。旧版 DeepSeek 路径需要显式指定 `--provider deepseek`，如使用文件须命名为 `deepseek.local.toml`。

只有明确同意付费后才运行以下命令。将变量分别指向本机的私有目录、已验证的 Hermes 镜像 ID 和已审核的干净提交。相同账本和提交只允许一次尝试。

```bash
python -IB scripts/aetheros_live_model_smoke.py \
  --provider openai --key-file "$PRIVATE_DIR/openai.local.toml" \
  --authorized-commit "$REVIEWED_COMMIT" --image-id "$IMAGE_ID" \
  --ledger "$PRIVATE_DIR/openai.sqlite" --max-estimated-micro-usd 5000 \
  --allow-one-paid-request
```

[OpenAI 适配器](../../../aetheros/tasks/openai_smoke.py) 在断网容器内使用固定名称 `aetheros-openai-smoke-v1`，以兼容 Hermes 的消息角色检查。宿主端固定使用 [GPT-5.4 nano](https://developers.openai.com/api/docs/models/gpt-5.4-nano) 的 `gpt-5.4-nano-2026-03-17` 快照和 [Chat Completions](https://developers.openai.com/api/reference/resources/chat/subresources/completions/methods/create)，设置 `store=false`，最多生成 1,024 个 token。按每百万输入 0.20 美元、输出 1.25 美元估算，默认预算预检为 3,280 微美元。估算仅用于本地准入，实际费用以服务商账单为准。后续已使用同一合成任务完成[真实接口复验](../r4-openai/README.md)。
