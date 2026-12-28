# R4-25C　从问题描述到独立交付

**新任务交付 0/6，未达到至少 3 项且覆盖两仓的目标。** 三仓各两题，全部按[预登记顺序](native-protocol.md)走完。未换题或补跑。对外演示仅限 [R4-23 已复验的两个历史缺陷](../r4-23/README.md)。这六项没有参与者，不能用于估算用户通过率，也不计入另外的 24 道[函数盲测](README.md)。

## 哪一步停了

在 `4b471a4` 固定[问题、测试与生成版本](native-plan.json)。对每个任务先把父版和参考版运行结果分区校准，再用一次性身份通过 Chromium 登录本地工作台。只提供英文问题描述，审批由脚本模拟。Qwen3 8B 与 BGE-M3 全程本地运行，仓库测试在隔离容器内完成。后续工作台新增评测页及纯规则入口，这六次使用的是登记时的界面与流程。

| 任务与上游修复 | 原缺陷复现 | 提案 | 批准测试 | 公开通过 | 独立通过 | 下载 | 新副本复验 |
| --- | --- | --- | --- | --- | --- | --- | --- |
| [N01 humanize](https://github.com/python-humanize/humanize/commit/984526c02448110a8392dde3f5e26096dfd7c729) | 是 | 无 | — | — | — | — | — |
| [N02 humanize](https://github.com/python-humanize/humanize/commit/a47a89ea9111a5eaba138c391e8a564134a15c60) | 是 | 1 | 是 | 失败 | — | — | — |
| [N03 boltons](https://github.com/mahmoud/boltons/commit/766b5547392fe8d54c1e000098499dc556bb5cb7) | 是 | 无 | — | — | — | — | — |
| [N04 boltons](https://github.com/mahmoud/boltons/commit/1e61524a798ea73632029a013a7686036d5c126f) | 是 | 无 | — | — | — | — | — |
| [N05 more-itertools](https://github.com/more-itertools/more-itertools/commit/71e070b35d8c136484e91189719c2a4eccd36fc3) | 是 | 无 | — | — | — | — | — |
| [N06 more-itertools](https://github.com/more-itertools/more-itertools/commit/f51a53bfd2fe9504063a33ef5f4a73e30d82d0e2) | 是 | 无 | — | — | — | — | — |

破折号表示未进入该步骤。6 项父版复现由仓库原有测试给出。候选只有 N02 进入公开测试，没有任何候选到达独立检查。预留的 663 项检查中，只有 N01 的一项在父版即失败，其余用于检测回归。不能把未执行当成通过，也不能把“独立检查未运行”写成“独立检查拦截了六次”。

## 耗时与失败复盘

| 浏览器记录 | 最后选中 | 请求 | token | 模型秒数 | 操作秒数 | 实际停止原因 |
| --- | --- | ---: | ---: | ---: | ---: | --- |
| [N01](native/N01/walk.json) | `intcomma` | 4 | 2,276 | 58.790 | 79.933 | 三次输出都没有改变语法树，未修正大整数的转换。 |
| [N02](native/N02/walk.json) | `_convert_aware_datetime` | 6 | 2,426 | 74.696 | 104.750 | 给相邻函数加去时区操作，公开项仍失败。经批准发起一次纠错，三次编辑均未通过编译，未产生新提案。 |
| [N03](native/N03/walk.json) | `bytes2human` | 4 | 1,629 | 42.223 | 205.758 | 精确到达 1024 的幂时单位有误，三次编译拦截。 |
| [N04](native/N04/walk.json) | `singularize` | 4 | 2,083 | 57.546 | 218.981 | 先未改变语法树，随后两次未形成需要的条件保护。 |
| [N05](native/N05/walk.json) | `all_unique` | 4 | 1,665 | 57.005 | 128.712 | 首次编译失败，第二次引入额外迭代，第三次未改变代码。 |
| [N06](native/N06/walk.json) | `interleave_evenly` | 4 | 2,647 | 66.879 | 142.114 | 空迭代集合的处理连续三次编译失败。 |
| 合计 | 6 项 | 26 | 12,726 | 357.139 | 880.248 | 7 次诊断，19 次编辑，1 份提案。 |

操作耗时从每个授权按钮点击到工作台返回任务结果，含索引、模型、测试和浏览器轮询。没有计入校准、登录与真人思考时间。测试时本机还在运行开发集的延迟实验。模型耗时包含在操作耗时中。两列不能相加。

五项选中了与上游修改同名的函数。19 次编辑中有 10 次未通过编译、5 次未改变语法树、2 次未形成保护条件、1 次引入额外迭代。下一次开发优先用这些已公开的失败验证编译前的结构化语句生成、范围校验与无进展停止。新策略需要另选独立样本验证。

## 复核

`verify` 复算各轮调用、公开审批、提案替换和分母。`replay` 再用本地父提交复查读取证明、差异与审批绑定。二者均不进行推理。每个任务目录下的 `contract.json` 保存父版与修复版校准，`walk.json` 保留失败轨迹。另见[成绩](native-report.json)和[许可](LICENSES.md)。

```bash
python -IB scripts/aetheros_native_score.py verify
python -IB scripts/aetheros_native_score.py replay \
  --roots "$GIT_ROOT"/{humanize,boltons,more-itertools}.git
```

重算成绩的规范 JSON 摘要为 `695dbd72415b00b7c351e60c139b99fc815458d439dffad39776ee3da3a09759`。

## 核对历史版本

六项原生任务使用 R4-23.5。结项复核后，工作台更新到 R4-23.6。重新提案时会先保留公开失败数、总数、可披露的首个测试名和最近一次校验错误，再按字节预算提供上次改动与带行号的原始代码。本次更新只做回归验证，未重跑这六项任务。

在包含登记提交的本地 Git 仓库根目录执行以下命令。第一步核对登记文件中 16 个源码摘要，第二步核验每个流程的模型请求回执、审批与交付状态。只需读取已经保存的对象。

```bash
GIT_ALLOW_PROTOCOL="" GIT_NO_LAZY_FETCH=1 GIT_NO_REPLACE_OBJECTS=1 python -ISB - <<'PY'
from hashlib import sha256
from subprocess import check_output
import json
from pathlib import Path

source = "4b471a4bbe4b9bc45810c945ae1138991cbd08ea"
path = "docs/evidence/r4-25/native-plan.json"
def read(name):
    return check_output(["git", "cat-file", "blob", source + ":" + name])

plan = read(path)
if plan != Path(path).read_bytes():
    raise SystemExit("registration changed")
files = json.loads(plan)["sources"]
for name, expected in files.items():
    if sha256(read(name)).hexdigest() != expected:
        raise SystemExit(name)
print(len(files), "registered source files match")
PY
python -ISB scripts/aetheros_native_score.py verify
```
