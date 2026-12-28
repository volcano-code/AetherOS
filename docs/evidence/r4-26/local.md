# 从本地 Issue 到新副本复验

**想立即看一次决策**，请用[离线回放包](../../../releases/README.md)。**要实际提交自己的决定、运行仓库测试并取回补丁**，需要下面的主机环境。建议从无模型库存例子开始。两个历史仓库样板仅适用于指定版本、依赖、测试和问题描述。六项新任务的[实测交付为 0/6](../r4-25/native.md)。

## 1　检查主机

在完整、可信的 Linux 源码检出中使用 Bash。操作员需要本机 Git、能访问本机 Docker 的账号、已审核的测试代码和固定的镜像。只对获准处理的仓库运行。私有目录会留存问题、差异、审核回执和部分失败信息。不要把生产数据、密钥或私有仓库放进演示环境。

| 项目 | 本次使用的本地版本 |
| --- | --- |
| 离线复算 | CPython 3.12、3.13 标准库 |
| 工作台 | CPython 3.12.15、Uvicorn **0.54.0**、本机 Chrome 144.0.7559.109。`pyproject.toml` 的 web 可选依赖固定为 **0.55.0**，离线环境缺该版本，此处仅验证前者 |
| Hermes | `vendor/hermes` 完整检出 `f7e2898aaefc8f967dbf7345e3999a65672fe60e`，独立 Python 3.14.9、ruamel.yaml 0.18.16 |
| 原生测试 | pytest 9.2.0。镜像 `sha256:013171f2eeff258e5f02253e73940ae65f0a2d02fd2fdeaf86c3c15fa67b51cd` |
| MCP 读取 | `sha256:4620d567d93f1efdbffa941f6969c8f42d94c79c22dbe0385f8dc2cc18093d57` |
| 可选本地推理与嵌入 | Ollama 0.13.4 CPU，镜像 `sha256:44cf1793efa7c7a476bb0f2cff81443f4a072c90c1cb127e2924933daa3e8c64`，Qwen3 8B Q4_K_M 和 BGE-M3。只用词法规则时不加载模型 |

`python` 代表工作台 Python。`HERMES_PYTHON` 设为注册表环境解释器的绝对路径。下面两个镜像变量用于启动原有工作台，对应本次本地环境。镜像 ID 不是拉取地址。参见[工作台环境说明](../../PHASE_1_9_OFFLINE_WORKBENCH.md)和[测试依赖构建](../r4-21/workbench.md#扩展测试范围)。命令不会安装依赖。

```bash
set -eu -o pipefail
umask 077
: "${HERMES_PYTHON:?请先设置 Hermes 解释器路径}"
PRIVATE=$(mktemp -d)
HERMES_IMAGE=sha256:79157d6e6006bc59c30c65206a99a45842e51ab9c7c906a48896c3cb19307b53
TEST_IMAGE=sha256:f9a4322dd6fe1ce103f1043a5b9bb208663e2d3f12ec76f98563ec04263889c1
bash scripts/verify_upstream_pin.sh
test "$(git -C vendor/hermes rev-parse HEAD)" = f7e2898aaefc8f967dbf7345e3999a65672fe60e
test -z "$(git -C vendor/hermes status --porcelain)"
python -IB scripts/aetheros_workbench.py check-project-files
python -IB -c 'import uvicorn; print(uvicorn.__version__)'
"$HERMES_PYTHON" -IB -c 'import ruamel.yaml; print(ruamel.yaml.__version__)'
docker image inspect --format '{{.Id}}' "$HERMES_IMAGE" "$TEST_IMAGE" \
  sha256:013171f2eeff258e5f02253e73940ae65f0a2d02fd2fdeaf86c3c15fa67b51cd \
  sha256:4620d567d93f1efdbffa941f6969c8f42d94c79c22dbe0385f8dc2cc18093d57
```

`check-project-files` 只核对项目文件。若本机没有相应资源，请使用标准库复算。实验模型路线还要求 `/usr/local/bin/ollama`、配套 CPU 库与 `/usr/share/ollama/.ollama/models` 下的已验证权重。`python -IB scripts/aetheros_deploy_local.py` 只盘点本机模型。完整清单见[就绪证据](../r4-24/readiness.json)和[检索配置](../r4-22/plan.json)。没有编程专用模型对照结论。

## 2　选一个可复验的任务

下面三个例子一次选一个。切换任务先停止服务，在新的私有目录中重新准备。`prepare` 会在隔离环境执行父版和可选的相邻参考版，登记不可互换的公开检查与独立检查。默认取首个失败节点公开，其余节点保留。此操作要求你信任该仓库和所有依赖。每次校准的运行标识和用时都会变，必须使用本次生成的 `pin`，不能复用上一次的审批。

### 库存示例，推荐首次使用

```bash
spec=$(python -IB scripts/aetheros_rule_example.py "$PRIVATE/inventory")
deps=()
extra=()
suite=tests/test_stock.py
```

脚本新建 Git 仓库并留下一条未提交的注释。选择「词法检索 + 规则 · 无需模型」。问题填写 `add_units incorrectly subtracts incoming units`，公开样例填写下面一行。

```json
[{"args":[3,2],"actual":1,"expected":5}]
```

同时检查差异是否只把减法改成加法。原仓库注释不应进入提案，结束后仍应存在。

### humanize 历史样板

`HUMANIZE` 指向本地 Git 仓库。`H_DEPS` 使用[已固定的私有依赖包](../r4-23/README.md#运行边界)，格式为 `文件绝对路径::sha256:64位摘要`。使用 freezegun 1.5.5、python-dateutil 2.9.0.post0、six 1.17.0 和匹配的 gettext 翻译。版本与摘要见[交付记录](../r4-23/deliveries/humanize/bundle.json)。

```bash
spec="$HUMANIZE::013969a1f7eef437f3c5e13dbd76b5466008fab8"
deps=(--test-dependency "$H_DEPS")
extra=(--test-revision 0a06a3d4a12113cd5f3d0df0cfbb3e27d92499eb)
suite=tests/test_lists.py
```

在「仓库原生测试 · 问题描述生成补丁」选择本地 Qwen3 8B，不填函数、文件或行号。可用以下英文问题。验收应保留单元素列表的原值。

> Formatting a list of zero elements raises instead of returning an empty string. Keep the normal joining of one, two and multiple elements, including falsey values.

### python-dotenv 历史样板

`DOTENV` 和 `CLICK` 指向已具备对应对象的本地 Git 仓库。`IPY_DEPS` 为和上面相同格式的私有依赖包。使用 IPython 8.30.0 等 16 个纯 Python 发行包及指定的 click 提交。可从[交付包](../r4-23/deliveries/python-dotenv/bundle.json)的 `package.contract.plan.dependencies` 查看所有版本与摘要。使用[试用 C 卡](trial/C.md)的英文报告，保留 `dotenv get` 命令。与 humanize 使用相同的模型模式。

```bash
spec="$DOTENV::58f2d7c112235b347040bb5cb579d4ebc0a0ad91"
deps=(--test-dependency "$IPY_DEPS" --test-dependency "$CLICK::60cad4ad6583bf885c62d6f4597f3555d1ee1a0f")
extra=(--test-revision f215c0274dc4c310e5ca5feb4c6bddade25ece21)
suite=tests/test_cli.py
```

## 3　登记验收条件并启动

```bash
python -IB scripts/aetheros_delivery.py prepare --repository "$spec" \
  "${extra[@]}" "${deps[@]}" --suite "$suite" \
  --output "$PRIVATE/check.aetheros-check.json" > "$PRIVATE/setup.json"
pin=$(python -IB -c 'import json,sys; print(json.load(open(sys.argv[1]))["pin"])' "$PRIVATE/setup.json")
python -IB scripts/aetheros_workbench.py demo \
  --data-dir "$PRIVATE/state" --port 8765 \
  --hermes-python "$HERMES_PYTHON" \
  --image-id "$HERMES_IMAGE" --test-image-id "$TEST_IMAGE" \
  --repository "$spec" "${deps[@]}" --delivery-contract "$pin"
```

1. 打开 `http://127.0.0.1:8765/#projects`。从终端提示的私有文件读取一小时有效的登录凭据，仅在登录页使用。一个状态目录只开一个实例。这里不需要 API 密钥。
2. 「结项评测」只显示归档。要实际运行，选「创建任务」，按所选示例填写并授权。读清楚允许探测的范围。先用库存示例走一次拒绝，确认没有下载入口。新建另一项任务观察成功路径。
3. 看清差异后才批准公开测试。公开测试失败时可在支持的模型模式另行授权一次修正，旧提案审批失效。没有提案、结果未知、独立失败时都停止。明确显示公开测试通过后，再决定是否批准独立验收。
4. 核对父版本、公开与保留用例数以及变更文件。下载交付包，另记审核页面的 **64 位摘要**。不能直接从待核验的下载文件中提取信任依据。按 Ctrl+C 停止服务，撤销本次登录凭据并保留本地状态。

**运行中如何停止**　如果界面显示“停止后续步骤”，按下后等当前操作完成并清理，系统会在下一次探测、推理或测试前停止。较早的生成模式需等待生成结束，随后可以拒绝提案。词法检索不加载向量模型，耗时记录中也不计向量缓存命中。

## 4　在新副本中实测与撤回

复验允许本机副本改名。仍须使用相同的提交、源码、测试、依赖和可信摘要。若要用新目录发起新的工作台任务，请重新登记该目录的验收条件。
在同一 Bash 终端继续。`BUNDLE` 指向刚下载的 JSON，`EXPECTED` 为审核时另存的摘要。每次使用未占用的输出路径。`rehearse` 在新的临时源码副本里应用补丁，分别执行两组原版与候选检查，再反向撤回并核对字节。`audit` 仅核对已有回执。

```bash
python -IB scripts/aetheros_delivery.py rehearse \
  --repository "$spec" "${deps[@]}" --bundle "$BUNDLE" --expected "$EXPECTED" \
  --output "$PRIVATE/replay.json"
python -IB scripts/aetheros_delivery.py audit \
  --bundle "$BUNDLE" --expected "$EXPECTED" --receipt "$PRIVATE/replay.json"
```

库存示例应显示 `origin=grammar`、公开 1 项、独立 2 项。两个历史交付的独立分区是保留回归检查，分别为 7 项、44 项，均无父版失败。它们能暴露部分新回归，不能证明补丁覆盖所有边界。只有合成库存任务另有一项独立检查能触发原缺陷。若检查缺失、环境不一致或无法撤回，请保留本次回执、停止交付并调查。程序没有写入原仓库或向 GitHub 提交修改的步骤。

## 5　停用和回滚

关闭服务后确认登录文件已消失，查看原仓库 `git status --short`。保留需要的本地回执，在独立目录检出先前验证的版本、使用全新的状态目录，避免不同版本共用账本。验证用基线为 `c77836cb0ba81f2b8021ca3acdb83366e7c9d9a4`。切换回放包只要关闭页面，另行解压并校验旧版。旧版 R3 演示不具备新的仓库交付接口。未经授权不要清理用户原有的工作树、缓存或试用记录。

## 可选的全流程自测

若工作台 Python 同时具备 Playwright，可在项目根目录执行下面的命令。本次浏览器工具为 Playwright 1.62.0、pyee 13.0.1、greenlet 3.5.6。工具脚本单独运行，浏览器不需要安装任何插件。

```bash
python -B scripts/aetheros_inventory_smoke.py \
  --image-id "$HERMES_IMAGE" --test-image-id "$TEST_IMAGE" \
  --hermes-python "$HERMES_PYTHON" --chromium /usr/bin/google-chrome
```

该命令只接受本地运行环境参数，自动创建临时库存仓库、测试登记和工作台。它在独立浏览器里先确认归档演练没有写请求，再走一次拒绝、一次重新提案、两轮审批和下载，随后核对复跑和撤回，清理临时状态。这里的第二次提案属于一项新任务。它不计入失败反馈挽回、真实模型成绩或用户试用。可对照[预期结果](rechecks/inventory.json)。
