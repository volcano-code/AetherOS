# R5-10 逐题验收

共 17 题。初步命中 16 题，父版实际输出完全一致 16 题，同时定位正确 16 题。未复现、未提交和环境阻塞均留在分母。

| 历史任务 | 命中函数 | 模型首轮 / 纠错 | 纯规则 | 协同 |
|---|---|---|---|---|
| [T01 · packaging](https://github.com/pypa/packaging/commit/9a11fba3d53215dc2ff08d8e9d0d5780c08fbe8f) | `未复现` | 未调用 | 0 次，未提交 | 0 次，未提交 |
| [T02 · packaging](https://github.com/pypa/packaging/commit/08bb047794f4e70b157dacef4538b3a6e3492743) | `_strip_auth_from_netloc` | new_call / new_call | 1 次，未提交 | 1 次，未提交 |
| [T03 · humanize](https://github.com/python-humanize/humanize/commit/318888db38ac12e5aaf3144546a11b8ebe60555d) | `_abs_timedelta` | duplicate_ast / duplicate_ast | 3 次，未提交 | 3 次，未提交 |
| [T04 · boltons](https://github.com/mahmoud/boltons/commit/ec1ff9f6728f5f857402b294c218be731c62af5f) | `_ComplementSet.__le__` | new_call / new_call | 1 次，未提交 | 1 次，未提交 |
| [T05 · boltons](https://github.com/mahmoud/boltons/commit/f9c4f30511b58c543bda7e4c04193fd480f68b24) | `BarrelList.sort` | protected_effect / protected_effect | 0 次，未提交 | 0 次，未提交 |
| [T06 · boltons](https://github.com/mahmoud/boltons/commit/64e64300246ff3e26cf8b0a63e9aaa6ec147b3b2) | `IndexedSet._get_apparent_index` | 未调用 | 规则 · 保留通过 · runner_failed | 规则 · 保留通过 · runner_failed |
| [T07 · click](https://github.com/pallets/click/commit/762c97eef7c1b3779678992f26a553a2a8c80793) | `Argument.make_metavar` | unchanged / unchanged | 2 次，未提交 | 2 次，未提交 |
| [T08 · click](https://github.com/pallets/click/commit/535559adbd7d5549d1d123e8c7f9a9e602f0cc3f) | `Parameter.consume_value` | 已执行 / duplicate_ast | 1 次，未提交 | 2 次，未提交 |
| [T09 · click](https://github.com/pallets/click/commit/851ce7fc58d5ee57e3910a12094d3df986bb0ff8) | `Context.__exit__` | protected_effect / protected_effect | 0 次，未提交 | 0 次，未提交 |
| [T10 · click](https://github.com/pallets/click/commit/aa89d5d1965cee90ab0d7864ddb218c1a81a5da1) | `Command.invoke` | module_drift / module_drift | 0 次，未提交 | 0 次，未提交 |
| [T11 · click](https://github.com/pallets/click/commit/a6af25df9c2e82e94c3aa15d579f9347881e5efb) | `Argument.__init__` | 未调用 | 规则 · **双验通过** | 规则 · **双验通过** |
| [T12 · click](https://github.com/pallets/click/commit/1a63c21678a0896ba440bc0fda6ef58e3574510a) | `HelpFormatter.write_usage` | protected_effect / protected_effect | 4 次，未提交 | 4 次，未提交 |
| [T13 · click](https://github.com/pallets/click/commit/589ca314ae8d200ff55263a2c49c8ae6341866f3) | `Command.format_help_text` | 已执行 | 2 次，未提交 | 模型 · 保留通过 · failed |
| [T14 · more-itertools](https://github.com/more-itertools/more-itertools/commit/c629214760c78c0a2235e896d335cccfb3a64466) | `numeric_range.__eq__` | 已执行 / duplicate_ast | 0 次，未提交 | 1 次，未提交 |
| [T15 · humanize](https://github.com/python-humanize/humanize/commit/6fdd7ac85b7e594541faaaa88a2c809c16537bea) | `activate` | 已执行 / duplicate_ast | 0 次，未提交 | 1 次，未提交 |
| [T16 · python-dotenv](https://github.com/theskumar/python-dotenv/commit/7b172fe24830bb8fd8cd943b73570e8cd6515ba1) | `parse_unquoted_value` | duplicate_ast / duplicate_ast | 2 次，未提交 | 2 次，未提交 |
| [T17 · python-dotenv](https://github.com/theskumar/python-dotenv/commit/40ed1b1bd09321286062ba20ae38535a224167ee) | `resolve_nested_variables` | 已执行 / duplicate_ast | 1 次，未提交 | 2 次，未提交 |

## 执行和纠错

qwen3:8b-q4_K_M 共 27 次请求，21,509 token，推理耗时 465.1 秒。14 题调用模型，5 题执行过模型补丁。

进入第二轮 13 题，其中 4 题的首个模型补丁完成了执行。两轮编辑内容完全相同 11 题。第二轮执行新补丁 0 题，公开通过 0 题，严格通过 0 题，其中执行失败后修复 0 题，首轮未执行而次轮恢复 0 题。

## 配对比较

| 判据 | 纯规则 | 协同 | 协同独胜 | 规则独胜 | 双侧精确 p |
|---|---:|---:|---:|---:|---:|
| 定位及保留输入 | 2 | 3 | 1 | 0 | 1.0000 |
| 再通过上游变更测试 | 1 | 1 | 0 | 0 | 1.0000 |

## 删除一个仓库后的严格通过率差值

每次从原样本排除整仓，重新计算协同减规则的百分点差值。此项用于检查结果是否依赖单一仓库。

| 仓库 | 题数 | 纯规则 | 协同 | 排除该仓后差值 |
|---|---:|---:|---:|---:|
| boltons | 3 | 0 | 0 | +0.0 |
| click | 7 | 1 | 1 | +0.0 |
| humanize | 2 | 0 | 0 | +0.0 |
| more-itertools | 1 | 0 | 0 | +0.0 |
| packaging | 2 | 0 | 0 | +0.0 |
| python-dotenv | 2 | 0 | 0 | +0.0 |

按仓库比较严格通过数，协同 0 胜 0 负，双侧精确符号检验 p=1.0000。平局不参与检验。样本为便利样本，仓库内题目可能相关。
