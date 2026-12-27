# R4-25　24 道新缺陷与六项独立交付

**固定分母下，三组均为 0/24。** C 组未达到至少 12/24 且相对 B 净增为正的目标。两道公开通过均来自规则回退，保留输入检出了两个错误。没有模型独胜，本次不能证明加入 Qwen3 8B 有修复增益。另见[原生任务](native.md)，两批互斥。

## 如何复核这次试验

- `5ba5d22` 在开发集判分前[登记 30 个缺陷的承诺](../r4-22/reserve.md)。仅使用已授权的本地六仓历史。父版、修复版与 24 个故意过宽的变体分别在隔离环境校准两次，覆盖 96 条公开输入和 155 条独立输入。
- `2ef9f12` [冻结主策略](../r4-24/decision.json)，`4a84de9` [锁定顺序与预算](protocol.md)。本机无 Coder 权重，该组缺测。未下载模型。生成仅用父版本、问题描述和公开复现材料。每题每组一次。E 组不计入。
- `64ad811` [统一封存](frozen.json)后才揭晓[判定材料](controls.json)。`ddafa1a` 发布[完整成绩](report.json)和[许可](LICENSES.md)。前后两片 37、39 次模型请求，回执齐全，未重试。不存在未运行项。生成与判定分进程，出题者知道上游实现，属于模型侧盲测。小函数的选择偏差及预训练重叠均可能影响结论。
- 独立重判得到相同摘要。另用本地提交复查单父关系、谱系和函数字节，重新执行 72 份校准程序。另用原始模型回执和真实容器重跑 F01–F24 的公开探测与候选执行，封存摘要一致，未向生成模型重复发请求。每题至少三条公开反例、一条公开不变样例，保留输入含应改变和应保持的行为。24 个错误变体全部通过公开样例，全部被保留样例拒绝。判分还要求定位到冻结的目标函数。改动另一处也能解决问题的情况不在此判分范围。

## 主结果

| 组别 | 正确定位 | 公开通过 | 独立通过 | 模型 / 规则独立通过 | 规则执行 |
| --- | ---: | ---: | ---: | ---: | ---: |
| A 词法与规则 | 17/24 | 2/24 | 0/24 | 0 / 0 | 80 |
| B 混合检索与规则 | 18/24 | 2/24 | 0/24 | 0 / 0 | 88 |
| C 同 B 检索加模型与回退 | 18/24 | 2/24 | 0/24 | 0 / 0 | 78 |

三组两两比较的结果相同。双胜 0，各自独胜均 0，双败 24。C 与 B 净增 0 题。同仓内部每组均为全败。三组各自的独立通过率 95% Wilson 描述区间均为 0%–13.8%。同仓样本相关，不能据此宣称总体成功率为零或各策略等效。

- C 在 20 题发出了 76 次模型请求，其中 20 次诊断、56 次编辑。实际执行 12/56 次编辑（21.43%），涉及 9/24 题。9 题首次执行失败，其中 8 题有剩余轮次，0 题由模型挽回，0 题由规则挽回。
- 输入 27,797、输出 1,315，合计 29,112 token。累计模型耗时 532.561 秒。有请求的 20 题中，单题累计推理时间 p50 为 26.558 秒，p95 为 37.851 秒。总计时按每题三组共用的计时器求和为 1,166.982 秒，含索引查询、规则、探测和读取。使用父版向量缓存，单列的开发集冷启动测试与本批次存在并行 CPU 负载。此处不估算生产吞吐量。
- 44 次编辑未执行，分别为内容无变化 14 次、改变受保护操作 12 次、重复语法树 9 次、未绑定局部变量 6 次，以及未知属性、新增调用、签名不匹配各 1 次。保护规则拒绝与误拦不是同一指标。

| 仓库 | 正确定位 / 题数 | 执行 / 编辑请求 | 公开通过 | 独立通过 | token |
| --- | ---: | ---: | ---: | ---: | ---: |
| boltons | 5/7 | 2/17 | 1 | 0 | 8,634 |
| click | 3/5 | 5/9 | 0 | 0 | 4,910 |
| humanize | 2/2 | 2/5 | 0 | 0 | 2,908 |
| more-itertools | 3/5 | 1/10 | 1 | 0 | 5,699 |
| packaging | 2/2 | 2/6 | 0 | 0 | 2,914 |
| python-dotenv | 3/3 | 0/9 | 0 | 0 | 4,047 |

## 两次公开误通过

- **F09** 的规则修改修正了空范围行为，但遇到非法组合时会返回空列表或抛出除零异常，预期为 `ValueError`。
- **F21** 的规则修改处理了常规结尾，仍在分割次数受限时继续分组，某些末尾分隔符还会多产生一个空组。

## 揭晓后的编辑器诊断

[独立静态诊断](diagnosis.json)直接提供正确函数和已公开的参考版本。比较目标声明和函数体，忽略装饰器、文档字符串和格式差异。按语法树对齐，枚举一到三个互不重叠的现有表达式锚点，用参考节点的 `ast.unparse` 文本尝试正常解码和校验。不把参考版本送入生成器，不计作新尝试或修复成功。

- 18 份参考改法无法由此次直接替换枚举覆盖，其中可以含语句增删、嵌套结构及当前不开放的表达式位置。
- 4 份能对齐但校验未过。F11 被调用签名检查拦下，F12、F13 命中副作用保护，F20 需要新增调用。直接移除这些检查可能让不合适的补丁进入执行。
- F06 和 F18 两份参考改法可直接表达。前者选择了调用方，后者定位正确但没有产生相符的修改。语法树对齐仅检查这套具体写法，不能视为正确补丁空间的理论上界。

## 逐题复盘

每行均计为独立失败。执行数仅指模型编辑，规则另计。点击提交编号可核对修复来源。

| 题 | 上游修复 | 目标 | 请求 | 执行 / 编辑 | token | 模型秒 | 停止原因 |
| --- | --- | --- | ---: | ---: | ---: | ---: | --- |
| F01 | [cf186b5d](https://github.com/more-itertools/more-itertools/commit/cf186b5de4797602fef76c3391da2d110b88a954) | `product_index` | 4 | 1/3 | 1595 | 28.049 | 迭代器输入，修改仍未通过公开样例，重复同一语法树 |
| F02 | [d0a284fc](https://github.com/mahmoud/boltons/commit/d0a284fc7ef1aebceb54798600d73be4eeb76ed8) | `_get_real_index` | 0 | 0/0 | 0 | 0.000 | 负索引越界，多个位置无法区分 |
| F03 | [40a7b47c](https://github.com/mahmoud/boltons/commit/40a7b47c6e8235a1b2a4600d0ceec4f7ea0f9bb0) | `as_list` | 3 | 0/2 | 772 | 15.939 | 位序列前导零，重复提交未变化的表达式 |
| F04 | [9b3392a8](https://github.com/mahmoud/boltons/commit/9b3392a81398d5d12a9faed9102678244cb15d79) | `chunked_iter` | 4 | 0/3 | 1693 | 25.659 | 字节分块，选中外层 chunked |
| F05 | [962b310e](https://github.com/mahmoud/boltons/commit/962b310e5dff65399f6bac4c532077b843447839) | `get_defaults_dict` | 4 | 1/3 | 1341 | 30.464 | 仅限关键字的参数默认值，修改后行为仍错 |
| F06 | [49a4b3c9](https://github.com/more-itertools/more-itertools/commit/49a4b3c94b0d71cc4576df3df9ca90197b5ec9fc) | `_chunked_even_online` | 3 | 0/2 | 1295 | 27.130 | 流式均分，选中调用方 chunked_even |
| F07 | [fa52d723](https://github.com/pypa/packaging/commit/fa52d7237a74effdadd4ad2627d4ca413234cac2) | `_path_name` | 4 | 1/3 | 1602 | 24.465 | 混合路径分隔符，仍有公开失败，重复相同修改 |
| F08 | [4b1686fc](https://github.com/theskumar/python-dotenv/commit/4b1686fcef0f54b424a68e9386f3f5377b1df796) | `parse_line` | 4 | 0/3 | 1281 | 25.986 | export 前缀，三次引用未绑定的变量 |
| F09 | [6270b5e3](https://github.com/mahmoud/boltons/commit/6270b5e35ed902859df6188970eec5bee5ab73d1) | `chunk_ranges` | 4 | 1/3 | 1895 | 29.592 | 空范围，规则公开通过，独立测试发现非法输入处理错误 |
| F10 | [cd0a3a87](https://github.com/more-itertools/more-itertools/commit/cd0a3a87d231033db06a3c222fe893025e398a86) | `iterate` | 0 | 0/0 | 0 | 0.000 | 生成器结束异常，未找到能复现的位置 |
| F11 | [17f0780d](https://github.com/python-humanize/humanize/commit/17f0780d015b3c13c5c442191c654ce241e81fc5) | `naturaltime` | 4 | 2/3 | 2058 | 37.851 | 月份参数，执行两次均未解决全部失败 |
| F12 | [073d2342](https://github.com/more-itertools/more-itertools/commit/073d23421b60e05a99872e7b174902f4aa151f31) | `nth_product` | 3 | 0/2 | 1085 | 29.281 | 重复使用一次性迭代器，操作保护拒绝 |
| F13 | [cde0a3f6](https://github.com/python-humanize/humanize/commit/cde0a3f63700768c16220e06e9c477e602ccfefd) | `_ngettext` | 3 | 0/2 | 850 | 17.270 | 浮点数量的复数翻译，操作保护拒绝 |
| F14 | [f74b7e5a](https://github.com/mahmoud/boltons/commit/f74b7e5a7d6cc985d47540c4437a072da6803851) | `default_exit` | 4 | 0/3 | 1389 | 19.854 | 集合重建，三轮均没有实际变化 |
| F15 | [8780a763](https://github.com/pallets/click/commit/8780a763aab11f69258acccbcb9d0d97e92ebadb) | `format_eta` | 4 | 3/3 | 2055 | 46.994 | 剩余时间估计，三次执行仍有错误 |
| F16 | [f15f425b](https://github.com/pallets/click/commit/f15f425bc11a69a4dc856d43d25e223dcc15f0f2) | `_parse_decls` | 4 | 1/3 | 1746 | 31.160 | 多个长别名，修改未解决取值顺序 |
| F17 | [1a4d8c1b](https://github.com/pallets/click/commit/1a4d8c1bb1e8f8e214ede7223bd2c05dc2ce006a) | `get_metavar` | 0 | 0/0 | 0 | 0.000 | 隐藏候选值，同名函数无法区分 |
| F18 | [314effac](https://github.com/pypa/packaging/commit/314effac7413d08926fff93f1570897a55dd07f5) | `_parse_local_version` | 4 | 1/3 | 1312 | 21.133 | 本地版本规范化，未知属性及失败改法重复 |
| F19 | [65da5cc5](https://github.com/pallets/click/commit/65da5cc5c4b2e75037811c76d73f742e7ef033c5) | `is_incomplete_argument` | 4 | 1/3 | 1109 | 16.311 | 命令行补全，未修正必填选项的误识别 |
| F20 | [1e6c7950](https://github.com/mahmoud/boltons/commit/1e6c79503e0926a64618b840d009aab58e176abb) | `dt_to_timestamp` | 4 | 0/3 | 1544 | 27.209 | 无时区时间戳，前两次无变化，最后一次新增调用 |
| F21 | [9245cd04](https://github.com/more-itertools/more-itertools/commit/9245cd04c043d0d646497934df72549943d5f868) | `split_after` | 4 | 0/3 | 1724 | 31.654 | 按条件分组，规则公开通过，独立测试发现尾组与计数错误 |
| F22 | [6712bc8a](https://github.com/theskumar/python-dotenv/commit/6712bc8a12db1e8d3f09b7bf7d3c25338992e422) | `resolve_nested_variables` | 4 | 0/3 | 1457 | 25.689 | 变量插值顺序，尝试改变受保护操作 |
| F23 | [0f20511f](https://github.com/pallets/click/commit/0f20511f41e8d99acd074b063cadaa0b9f8aecf0) | `unpack_args` | 0 | 0/0 | 0 | 0.000 | 星号后的固定参数，未定位 |
| F24 | [70d0c19c](https://github.com/theskumar/python-dotenv/commit/70d0c19cfae688dc333f753f880a8062b43b9333) | `parse_key` | 4 | 0/3 | 1309 | 20.871 | 纯注释行，三次引用未绑定的变量 |

## 本地复核

前四条仅需检出源码及归档，使用 Python 3.12 或 3.13 标准库。原始模型没有重跑。检查版本、输入、记录完整性和统计口径时不需容器。

```bash
python -IB scripts/aetheros_study.py verify docs/evidence/r4-25
python -IB scripts/aetheros_blind.py verify
python -IB scripts/aetheros_blind.py verify --task F09
python -IB scripts/aetheros_editor_diagnosis.py verify
```

补充复验要求六个受信任的本地仓库，以项目名或项目名加 `.git` 命名，且持有登记的完整对象。以下命令均不调用生成模型。replay 验证模型请求与封存响应、公共轨迹、补丁和已有独立观测。regrade 会在固定隔离容器中重新判定已提交的候选，calibrate 重跑控制组。最后一条使用已有 BGE-M3 权重和隔离容器实际执行公开探测。向量缓存放在仓库外。两版 Python 均按封存时的 3.12 语法树格式重建纠错回执，所有摘要必须逐项一致。`--execute` 重跑公开探测，`--cache` 用本机 BGE-M3 核对检索结果。

```bash
roots=("$GIT_ROOT"/{humanize,python-dotenv,click,packaging,more-itertools,boltons}.git)
python -IB scripts/aetheros_blind.py replay --roots "${roots[@]}"
python -IB scripts/aetheros_blind.py regrade --roots "${roots[@]}"
python -IB scripts/aetheros_blind.py calibrate --roots "${roots[@]}"
python -IB scripts/aetheros_editor_diagnosis.py replay --roots "${roots[@]}"
python -IB scripts/aetheros_blind.py replay --execute \
  --cache "$PRIVATE/check.sqlite" --roots "${roots[@]}"
```

原生任务的校准、审批和下载复验单列。后续可用这些公开样本做回归与定位诊断，再次运行不能称为新的盲测。
