# 复现场景与工作台操作

本页记录如何从**用户入口**观察原生失败、如何提交问题和补充证据。只读报告与复算方法见 [R4-21 验收](README.md)。命令在仓库根目录执行，使用本机已就绪的 Python、Docker、镜像、Git 对象和模型文件。没有依赖下载、远程模型回退或原仓写入步骤。

先运行 `python -IB scripts/aetheros_workbench.py check-project-files` 检查本地打包文件。输出只含相对路径、缺失或权限问题，以及文件齐全时的 MCP 源码摘要。它不启动服务，也不检查镜像或权重。

请从完整的项目检出运行。仅复制应用目录会漏掉 MCP 镜像校验使用的 `tests/test_retrieval_hermes.py`。打包副本时要保留容器内非特权用户对公开工作脚本的读取权限。用户数据、依赖包、向量缓存和登录文件仍放在私有目录。

## 用一个真实缺陷走完原生测试

以 python-dotenv [#700](https://github.com/theskumar/python-dotenv/pull/700) 为例。使用可信的本地 Git 仓库和已配置的 Hermes 环境。变量 `upstream` 指向包含 `python-dotenv.git`、`click.git` 的本地目录，`image_id` 和 `test_image_id` 沿用[工作台的镜像设置](../r4-12/README.md)，`hermes_python` 是已安装 Hermes 的 Python 绝对路径。原生测试另由固定的 pytest 镜像执行，实际标识见 [native.json](native.json)。

```bash
umask 077
run=$(mktemp -d)
before=58f2d7c112235b347040bb5cb579d4ebc0a0ad91
after=f215c0274dc4c310e5ca5feb4c6bddade25ece21
click=60cad4ad6583bf885c62d6f4597f3555d1ee1a0f

python -IB scripts/aetheros_workbench.py demo \
  --data-dir "$run/state" --port 8765 \
  --image-id "$image_id" --test-image-id "$test_image_id" \
  --hermes-python "$hermes_python" \
  --repository "$upstream/python-dotenv.git::$before" \
  --repository "$upstream/python-dotenv.git::$after" \
  --test-dependency "$upstream/click.git::$click" \
  --vector-cache "$run/project.aetheros-vectors.sqlite"
```

1. 在本机打开命令提示的回环地址，从临时私有文件读取短期登录凭据。凭据不进入工单、URL 或报告。用 Ctrl+C 关闭工作台并撤销本次凭据。
2. 进入「本地仓库修复」的「原生复现」，选择带箭头的两版组合与 `tests/test_cli.py`，点「预览测试范围」。核对提交、测试、依赖、配置和镜像。预览不执行项目，可以取消。
3. 仅对可信的代码与配置点「批准两版断网测试」。首次执行完成后，基准有 1 个失败，参考版 45 个节点全通过。失败节点为 `tests/test_cli.py::test_get_empty_string_value`。撤销预览或选单版时不做两版结论。
4. 选择 `tests` 前需要再提供本地 IPython 依赖包。使用下文的附加参数重新启动，选「全部 tests/ 测试」。本轮 D1 完整目录从 259/260 通过变为 260/260。缺少 click 时报告依赖不足，不计缺陷复现。

### 本轮核验过的相邻版本

| 编号 | 仓库 | 基准提交 | 参考提交 | 最小已验证文件 |
| --- | --- | --- | --- | --- |
| H1 | humanize | `013969a1f7eef437f3c5e13dbd76b5466008fab8` | `0a06a3d4a12113cd5f3d0df0cfbb3e27d92499eb` | `tests/test_lists.py` |
| H2 | humanize | `7574e0cc377d80db0d2756fc2c5e0b8799a6f8b4` | `823ad6096e1e5ba82ea876ce761fc2efebd76157` | `tests/test_filesize.py` |
| D1 | python-dotenv | `58f2d7c112235b347040bb5cb579d4ebc0a0ad91` | `f215c0274dc4c310e5ca5feb4c6bddade25ece21` | `tests/test_cli.py` |
| D2 | python-dotenv | `a00cb2eed0704cd6d2071b2004c37e95ccc86ee5` | `e0310e5bb3f2b701b11bbc007ca0c82c1bd56f38` | `tests/test_cli.py` |

H1、H2 的上述单文件不需要额外依赖。更换两条 `--repository`，使用相应的 `humanize.git` 和完整提交号，移除 click 依赖。本次演练为各组实验使用了新的私有数据目录。对两版复现，只接受同一个已授权本地库内的第一父提交和子提交。工作台装配相同的**参考版本测试和数据**，只替换项目源码。父版自带的旧测试可能没有覆盖该缺陷。

## 扩展测试范围

`scripts/aetheros_native_deps.py` 只接收可信本地发行包的 `.dist-info/RECORD`。按清单核对每个选中的 Python 源文件及其长度和 SHA-256，拒绝冲突、越界和既有输出。输出包含第三方源码，只在私有目录保存，不提交到 Git。清单与工具版本、依赖指纹、预期环境在 [native.json](native.json) 的 `directories` 中。

下面的 Bash 函数从已发布的依赖列表定位本机清单。`site` 是**已具备**相应发行包的 site-packages 目录。若清单分散在多个本地环境，可逐项传入 `--record /绝对路径/包名-版本.dist-info/RECORD`。

```bash
build_project_bundle() {
  local key="$1" output="$2" release
  shift 2
  local records=()
  while IFS= read -r release; do
    records+=(--record "$site/$release.dist-info/RECORD")
  done < <(python -IB - "$key" <<'PY'
import json, pathlib, sys
evidence = json.loads(pathlib.Path("docs/evidence/r4-21/native.json").read_bytes())
deps = evidence["directories"][sys.argv[1]]["plan"]["dependencies"]
for dep in deps:
    for release in dep.get("releases", {}):
        print(release)
PY
  )
  python -IB scripts/aetheros_native_deps.py "$@" "${records[@]}" --output "$output"
}
```

- python-dotenv 的完整目录使用 click 加 IPython 8.30.0 及 15 个配套发行包。运行 `pin=$(build_project_bundle D1 "$run/ipython.aetheros-deps.json")`，在前面的启动命令中保留 click 并增加 `--test-dependency "$run/ipython.aetheros-deps.json::$pin"`。
- humanize 的五个文件使用 freezegun 1.5.5、python-dateutil 2.9.0.post0、six 1.17.0 和 35 份已核对源文件的 gettext 翻译。把 `msgfmt` 设成可信本地 GNU msgfmt 0.21 的绝对路径。为 H1 和 H2 复用的翻译源与两版匹配。使用以下命令生成包，启动时只加 `--test-dependency "$run/humanize.aetheros-deps.json::$pin"`。

```bash
pin=$(build_project_bundle H1 "$run/humanize.aetheros-deps.json" \
  --catalogs "$upstream/humanize.git::0a06a3d4a12113cd5f3d0df0cfbb3e27d92499eb" \
  --msgfmt "$msgfmt")
```

`pin` 已带 `sha256:` 前缀。回执中同时保留构建工具摘要和包内容摘要。本轮 humanize 的 `benchmark` 夹具仍缺失。完整目录中遇到夹具错误会停止，因此不报告整仓通过。可分别批准 `tests/test_number.py`、`tests/test_lists.py`、`tests/test_i18n.py`、`tests/test_filesize.py`、`tests/test_time.py` 查看逐文件结果。基准和参考都通过时显示「未复现」。

### 装配边界与失败条件

- [只读快照](../../../aetheros/workbench/local_repository.py)从授权提交读 Git 对象，支持至多 1,500 个符合命名规则的常规 Python 文件，单文件 512 KiB，合计 12 MiB。工作区未提交文件、符号链接、外部构建步骤和包管理脚本均不参与。
- [测试装配](../../../aetheros/workbench/native_snapshot.py)允许根目录 `pyproject.toml`、`pytest.ini`、`setup.cfg` 和 `tox.ini`，两版必须相同。保留参考版根 `conftest.py` 和 `tests/` 中的受支持 Python 文件。可选整个目录、嵌套的 `test_*.py` 或 `*_test.py`，以及从语法树提取的同步 `Test*::test_*` 方法，方法选项最多 512 个。
- 允许 `tests/` 下的 `fixtures`、`data`、`resources` 中受限命名的 CSV、JSON、TXT、TOML、YAML 和 YML。配置与数据按单个 256 KiB、总共 2 MiB、128 个条目限制，忽略含明显敏感词的数据路径。只用无敏感内容的可信测试库。
- 每次启动最多四个固定依赖，限本地 `src/` Git 纯 Python 包或带摘要的私有包，合计至多 2,048 个模块、16 MiB。按 `project.scripts` 声明在沙箱内提供入口，本轮对应 `dotenv`。humanize 两版均缺少 Hatch VCS 生成文件，仅在副本放入相同的 `src/humanize/_version.py`，值为 `0+offline`。不测试打包发布、真实版本号或依赖安装。
- [pytest 驱动](../../../aetheros/workbench/native_probe.py)使用固定镜像内的 pytest 9.2.0，清空 `addopts`，禁用插件自动加载、pytest 缓存和断言改写。容器只读挂载输入并断网。各版 30 秒上限。两次执行分别绑定源文件、测试、依赖、环境、运行编号、终止和清理回执。
- [判定器](../../../aetheros/workbench/native_tests.py)要求同一非空节点集、相同环境、无跳过且执行完整。只有基准失败且参考全部通过才算复现。两版都过为「未复现」，参考仍有失败单列。缺依赖、数据缺失、配置错误、超时、收集异常、结果未知不会被记为成功。批准绑定到本次预览，重复提交和中断恢复不得静默重跑。

如需从本机源文件核对全部 20 份测试计划，保留两份构建产物并运行下列命令。该操作不执行测试。

```bash
python -IB scripts/aetheros_twentyone.py check-sources --upstream "$upstream" \
  --humanize-bundle "$run/humanize.aetheros-deps.json" \
  --dotenv-bundle "$run/ipython.aetheros-deps.json"
```

## 从问题描述到定位与编辑

在「本地仓库修复」选择「全仓定位与消歧 · 约束表达式修复」。描述期望行为，可以包含业务术语和标识符。每个样例使用无敏感信息的位置参数数组、实际结果和预期结果。问题描述上限 1,200 字节。示例最多 8 行，序列化后不超过 4,096 字符，参数组合不能重复。异常可使用 `actual_error` 提供异常类型名。上线前要确认仓库可信，公开样例和工单会进入私有记录。

| 本次停在哪一步 | 可验证的下一步 |
| --- | --- |
| 仅静态建议 | 补充能触发问题的输入和期望值，先核对实际行为 |
| 未定位 | 核对参数个数、实际值或异常名。依赖实例状态可转原生测试 |
| 多个定义匹配 | 提供可区分两者的新输入，或补充路径与调用证据。若证据不足，返回记录 |
| 缺少依赖 | 固定可信的本地版本，重启并重新预览 |
| 公开样例通过 | 审阅差异，单独批准仓库测试。没有测试时保留未独立验收的状态 |
| 仓库验证通过 | 仅代表所选测试通过。独立验收须有另行封存的判题记录 |

「仅定位函数」同样可能在断网容器执行公开输入，不调用生成模型。「授权自主定位与修复」才启用本地编辑器。遇到歧义会停下。可点击「补充样例」发起新任务或「返回记录」退出。工作台保留拒绝测试的选择。历史参考代码不会进入自主定位和模型输入。

命令行与工作台使用相同的定位函数。以下命令会在新的临时目录里生成一个合成 Git 项目。项目故意留下一处未提交修改，供核对只读提交的行为。合成示例的业务逻辑、限制与支持的本地模型见[协同编辑说明](../r4-16/workbench.md)。

```bash
umask 077
run=$(mktemp -d)
invoice_repo="$run/billing"
python -IB - "$invoice_repo" <<'PYTEST'
from pathlib import Path
import sys
sys.path.insert(0, str(Path.cwd()))
from scripts.aetheros_linked_smoke import fixture
fixture(Path(sys.argv[1]))
PYTEST
cat > "$run/ticket.json" <<'JSON'
{
  "issue": "Invoice total is negative. The invoice should add the fee to the original amount, and the fee itself should be three times the amount instead of double. Correct both calculations.",
  "examples": [
    {"args": [2], "actual": -2, "expected": 8},
    {"args": [0], "actual": 0, "expected": 0}
  ]
}
JSON
python -IB scripts/aetheros_twentyone.py locate "$invoice_repo" \
  --ticket "$run/ticket.json" --output "$run/locations.json" \
  --vector-cache "$run/project.aetheros-vectors.sqlite"
```

将 `locate` 换成 `evaluate` 并使用新的输出文件，可按固定本地模型与约束编辑策略请求候选。两个子命令只给公开证据，不批准仓库测试或交付。工作台默认用进程内缓存，可选私有 SQLite 文件。磁盘缓存含向量，限本人读写。检索覆盖每个提交至多 16,384 个可索引位置，限可解析、带换行结尾、至多 3,072 字节的多行顶层函数与直接类方法。嵌套定义、任意动态派发和复杂对象初始化超出本轮实证。固定开发集还使用既有公开调用适配器，通用工单没有这些适配器。
