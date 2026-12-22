# R4-04 · Agent 如何决定读哪个文件

[完整模块](full.json) · [缺少目标模块](missing.json) · [空命中保护](guard.json) · [定位器](../../../../aetheros/history/locator.py) · [命令行](../../../../scripts/aetheros_locate.py)

试点只使用 [humanize #320 的父版本](https://github.com/python-humanize/humanize/tree/976484a655df046aa6849f440a4f0cd44fc4918c)。模型只收到负带分数重复负号的现象，没有目标路径、行号或函数名。试点与六道正式候选分开，不生成补丁、执行写入或请求付费服务。

| 输入 | Qwen3 8B 的选择 | 结果 | 本地 token |
| --- | --- | --- | ---: |
| 四个模块 | 搜索、读取第 1 名、选定 | `src/humanize/number.py` 的 `fractional`，引用第 353–370 行 | 787 |
| 仅移除 number.py，保留三模块 | 搜索、读取第 1 名、停止 | 时间格式化代码没有直接实现带分数输出，模型主动放弃提名 | 716 |
| 三份合成中性模块，复用首轮探针的查询 | MCP 搜索没有命中 | 宿主直接停止，没有读文件或新推理 | 新增 0 |

**一次真实误判。** [初版正常组](initial-full.json)选对文件，[初版缺证组](initial-missing.json)错误选择 `time.py` 的 `_rounding_by_fmt`。该错误提名不能通过宿主允许写入路径的比对。随后只加强第三轮提示，要求找出直接实现该行为的代码，将只共享关键词的命中视为证据不足。两组均重新推理，保留最初的误判。这里是已知开发题的迭代记录，没有测量陌生项目的泛化率。

## 资源账

| 实测 | 新增本地推理 | 新增 token |
| --- | ---: | ---: |
| [查询探针与早期两次解析失败](development.json) | 1 + 4 | 151 + 671 |
| 初版两条完整轨迹 | 6 | 1,394 |
| 最终两条完整轨迹 | 6 | 1,503 |
| 合计 | **17** | **3,719** |

早期两次解析失败均因排名字段返回字符串 `"1.0"`，被原校验器拦在读操作前。现在只接受当前结果中存在的整数标签及其精确的 `.0` 写法，拒绝小数截断、指数或自选路径。空命中对照保留模型探针原始计数，合计时只计算一次。每次新鲜轨迹最多 3 次本地推理、1 次搜索、1 次按排名读取。

## 实现和边界

- Hermes 和 Qwen3 在禁网容器运行。模型生成检索词、选择动作与排名。宿主将结果转换为受控的只读 MCP 请求。搜索词、命中及读取内容必须和父版本快照的本地计算一致。
- MCP 索引仅含预授权 Python 模块的顶层函数和类方法投影。函数太长时保留连续末尾片段、符号名和文档开头，可能遗漏中间分支。超过单帧上限时先按查询的关键词重合度筛选，每个含函数的模块优先留一项，再补充高分项，最后用 BM25 搜索并在轨迹中记录覆盖数。任一证据都能回到父版本原文件的行号与内容摘要。
- 该流程处理宿主提供的源码字节，不导入仓库代码。提名不能授权写入。宿主另行核对读证据、任务版本和允许编辑的单一文件。原始 SQLite 账本保存在本机；公开报告可检查一致性，不提供外部签名。

## 离线复核

在 AetherOS 根目录提供已有父提交的本地 Git 路径。核对公开四条轨迹、查询探针、解析失败和空命中回执不需要 Docker 或模型。

```bash
python -IB scripts/aetheros_locate.py verify --humanize "$HUMANIZE_REPO" \
  --reports docs/evidence/r4-04/locate
python -B -m unittest discover -s tests -p 'test_locator*.py'
```

重新推理需要已缓存的 [R3 本地模型与 MCP 环境](../../r3-04/README.md)。以下命令仅运行当前版本的两条试点及一项空命中对照。新目录中的结果仅统计该次运行，复核时不要额外混入历史记录。

```bash
umask 077
run="$(mktemp -d)/locator"
python -IB scripts/aetheros_locate.py run --humanize "$HUMANIZE_REPO" --state "$run"
python -IB scripts/aetheros_locate.py verify --humanize "$HUMANIZE_REPO" --reports "$run"
```
