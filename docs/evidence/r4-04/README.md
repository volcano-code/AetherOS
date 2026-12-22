# R4-04 · 哪些开源缺陷可以用来评测单文件修复

**六题都复现，五题准入。** 三个项目的六个父版本都在两套检查中出错，对应上游修复全过。Click #3328 的两个局部修复都没能单独解决问题。下一轮单文件评测保留 H1、H2、D1、D2、C1，将 C2 作为多文件对照单列。

[冻结协议与测试选择](protocol.json) · [80 次运行回执](report.json) · [报告校验值](report.json.sha256) · [检索容量](inventory.json) · [独立的 #320 定位试点](locate/README.md)

## 六份准入记录

每格依次列出 **父版本 → 上游修复 → 近似错误补丁** 的通过数。分母在同一格内固定。两轮都使用新快照，数字按单轮列出。上游测试只运行协议中列出的 pytest 节点，未运行三个项目的全量测试。独立检查按行为样例计数，单个样例可以同时检查输出、返回码等多个字段。

| 编号与上游 | 缺陷 | 所选上游测试 | 独立检查 | 错误补丁遗漏的边界 | 结论 |
|---|---|---:|---:|---|---|
| H1 [humanize #318](https://github.com/python-humanize/humanize/pull/318) | 空列表格式化抛错 | 7 → 8 → 8 / 8 | 5 → 6 → 4 / 6 | 单项列表中的 0 和 False | 单文件 |
| H2 [humanize #329](https://github.com/python-humanize/humanize/pull/329) | 舍入后单位未进位 | 70 → 76 → 76 / 76 | 4 → 9 → 7 / 9 | 调用者指定的显示精度 | 单文件 |
| D1 [python-dotenv #700](https://github.com/theskumar/python-dotenv/pull/700) | 读取空字符串误报缺失 | 5 → 6 → 6 / 6 | 4 → 7 → 6 / 7 | 引号内的首尾空格 | 单文件 |
| D2 [python-dotenv #698](https://github.com/theskumar/python-dotenv/pull/698) | 不覆盖模式下展开结果与子进程不一致 | 2 → 4 → 4 / 4 | 3 → 7 → 5 / 7 | 子进程需要继承空字符串 | 单文件 |
| C1 [Click #3239](https://github.com/pallets/click/pull/3239) | 布尔开关默认值被激活值覆盖 | 166 → 170 → 170 / 170 | 6 → 7 → 6 / 7 | 布尔参数类型的子类 | 单文件 |
| C2 [Click #3328](https://github.com/pallets/click/pull/3328) | 交互提示未显示自定义默认标签 | 2 → 10 → 10 / 10 | 3 → 7 → 5 / 7 | 选择型选项的显示文本 | 仅多文件对照 |

每轮上游修复通过 **274/274** 个所选测试和 **43/43** 个独立样例。我们有意构造了六份能绕过所选上游测试的错误补丁。它们在独立检查中只通过 33/43，每份至少漏掉一个边界。这个实验说明额外用例对这六种错误有用，不能估计它们对未来模型补丁的检出率。

C2 只替换 `core.py` 时分别通过 3/10、3/7，只替换 `termui.py` 时为 2/10、5/7。同时替换才通过全部检查。这一结论限于实测的上游改动拆分，未排除其他单文件算法。六题均保留在准入报告，未用其他题替换 C2。

## 从上游版本到可复验任务

1. [仓库配置](../../../aetheros/history/admit_catalog.py)固定了父提交、修复提交、树、许可证摘要、可读模块和改动范围。[读取器](../../../aetheros/history/repository.py)直接读取本地 Git 对象，经实际第一父提交关系及源码差异核对后才组装快照。H2 使用修复提交的实际父版本 `7574e0c`，PR 基线 `976484a` 不参与这道题的判分。
2. [测试驱动](../../../aetheros/history/admit_runner.py)对每种源码使用完全相同的修复版上游测试。独立检查另开容器，期望值由宿主比较。检查、参考差异和修复版不进入模型索引。上游程序只在无网络的临时容器中运行。依赖、收集或准备失败，跳过测试，容器清理未确认和两轮观察摘要不一致都会中止验收。
3. [准入流程](../../../aetheros/history/admission.py)先核对冻结协议再调度。最初并行批次遇到快照锁冲突，已保留本机中断标记且未生成正式报告。随后沿用原协议，从新目录串行执行。六题各三种源码，C2 再加两个局部对照，共 20 种源码 × 两套检查 × 两轮新副本，共 80 次。准入测试没有调用模型。
4. 适配层目前支持 `src/<package>/*.py` 的单层 Python 包。接入新项目要审核仓库配置、测试选择、依赖和行为契约。缺对象、树不符、嵌套 Python 模块、非普通文件或越界替换都会被拒绝。原有 ComfyUI 修复入口保持兼容。

## 模型能否自己找到文件

[只读试点](locate/README.md)沿用 humanize #320，独立于这六题。只给问题现象，Qwen3 8B 通过 Hermes 和只读 MCP 在四个模块中找到 [number.py 第 353–370 行](https://github.com/python-humanize/humanize/blob/976484a655df046aa6849f440a4f0cd44fc4918c/src/humanize/number.py#L353-L370)。移除目标模块后，初版误选时间格式化代码，宿主判定所选路径越界。收紧证据要求后，模型选择停止。全部调试和两版实测共 17 次本地推理、3,719 个 token，付费调用为 0。试点只提名文件，没有写入或修复。

[通用入口](../../../scripts/aetheros_repo_locator.py)在 `run` 和 `verify` 前复算准入报告，只允许五个单文件任务。模型自行决定搜索词和读取排名，宿主核对工单、版本、读取证据及允许范围。提名不授予写权限。六题仅用中性查询做了索引容量检查。humanize 有 5 个模块、36 个函数或方法，python-dotenv 有 4 个模块、58 个函数或方法。Click 有 7 个模块、304 个函数或方法，受 MCP 帧长限制，按查询筛选出 24 项并覆盖所有模块。筛选和长函数截断都可能丢失证据。正式的固定检索与自主取证配对实验尚未运行，以上数据不能当作模型修复率。

## 离线复验

从 AetherOS 仓库根目录运行。第一步只需 Python 3.12 或 3.13 的标准库。协议摘要按规范化 JSON 计算，报告摘要按原始文件字节计算。请从可信提交核对这两个值。回放检查回执的完整性与内部一致性，无法独立证明容器执行过程。

```bash
e=docs/evidence/r4-04
protocol=b3335740a5bd7ca58bfd996bdd8cf0767b582a92a599532377fe3eb91bebbb4e
report=8ee8d24d84b2bc777d318cb516e25f8facecf58a807c557b71cbfe90ed5aaa74
python -IB scripts/aetheros_admit.py replay --plan "$e/protocol.json" \
  --protocol-sha256 "$protocol" --report "$e/report.json" --report-sha256 "$report"
```

要重建索引和测试，先提供本地目录 `REPOS`，其中三个子目录 `humanize.git`、`python-dotenv.git` 和 `click.git` 含协议列出的 Git 对象。原样重跑还需本机已有对应镜像和 Docker，输出目录必须尚不存在。P0 的父版本另行提供，见[试点复核命令](locate/README.md#离线复核)。

```bash
umask 077
stage="$(mktemp -d)"
python -IB scripts/aetheros_repo_locator.py inventory --repos "$REPOS" > "$stage/inventory.json"
cmp "$stage/inventory.json" "$e/inventory.json"
python -IB scripts/aetheros_admit.py run --repos "$REPOS" --plan "$e/protocol.json" \
  --protocol-sha256 "$protocol" --output "$stage/rerun"
```

镜像依赖 Python 3.12 及 pytest 9.2.0。humanize 的构建版本号由测试专用的 `0+offline` 提供。python-dotenv 使用固定的 Click 父版本和命令行入口，所有环境变量与文件均为测试样例。若要用离线缓存重建镜像，先提供本地测试基础镜像 ID `TEST_IMAGE` 和已缓存的依赖，生成新协议并核对新摘要后再单独运行。保留原报告用于对照。

```bash
bash scripts/ci/build_humanize_runtime.sh "$TEST_IMAGE" "$stage/pytest.id"
bash scripts/ci/build_dotenv_runtime.sh "$(cat "$stage/pytest.id")" "$stage/dotenv.id"
python -IB scripts/aetheros_admit.py freeze --repos "$REPOS" --plan "$stage/new.json" \
  --pytest-image "$(cat "$stage/pytest.id")" --dotenv-image "$(cat "$stage/dotenv.id")"
```
