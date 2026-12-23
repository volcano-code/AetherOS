# R4-10 · 从失败反馈到可复验的代码修复

本轮在本机使用 Qwen3 8B Q4_K_M，付费 API 调用为零。目标是每组 10 题中至少有 4 题通过独立验收。下面分别报告两次冻结的结果。主批是原始检索条件下的评测，补充批在观察主批定位失败后设计，用另 10 个新缺陷检验带执行线索的策略。没有在原题上重试择优。

| 指标 | 主批 T01–T10 | 补充批 U01–U10 |
| --- | ---: | ---: |
| 独立验收通过 | 1/10（10%） | 1/10（10%） |
| 模型首改 / 模型二次修改 / 规则辅助通过 | 0 / 1 / 0 | 1 / 0 / 0 |
| 命中目标函数 | 4/10 | 10/10 |
| 进入公开执行 / 进入独立判题 | 5 / 1 | 9 / 2 |
| 首改执行失败后反馈 / 最终通过 | 2 / 0 | 1 / 0 |
| 模型多处联合修改进入执行的题数 | 0 | 2 |
| 本地模型回执 / MCP 操作 / 候选公开执行 | 22 / 25 / 32 | 19 / 25 / 83 |
| 输入 / 输出 Token | ≥11,833 / ≥1,453 | 13,813 / 1,626 |
| 模型总 Token | ≥13,286 | 15,439 |
| 检索编码或轨迹采集耗时 | 371.686 秒 | 12.838 秒 |
| 各题生成耗时合计 | ≥725.846 秒 | 1542.804 秒 |
| 其中模型推理合计 | ≥660.985 秒 | 1379.049 秒 |
| 独立判题及复验执行合计 | 6.003 秒 | 6.484 秒 |

生成耗时按题累加，包含模型、MCP、补丁处理与候选公开执行。模型会话启动和清理、准入、检索编码或轨迹采集、判题另计。并行任务的累计秒数可能超过实际等待时间。两组均未达到 40%。

## 成功如何判定

每组各有 7 道 ComfyUI、3 道 AutoResearchClaw 历史缺陷。逐题锁定父提交、修复提交、文件摘要、许可及测试夹具。两组共 20 个不同修复提交，目标函数无交叉。主批及补充批分别包含 30/47/63 和 30/46/62 个公开、回归、独立样例。每题三类输入互斥，父版在每一类中有对有错，修复版每类全过。共 120 份准入执行回执。

1. 代理只看到问题、父版代码和公开行为。宿主持有修复版与判题数据，负责权限检查。在评测进程内逻辑隔离，公开仓库中已发布的历史修复、评测脚本和答案不能再作为后续盲测材料。
2. 每题只运行一条轨迹。模型和受限算子都能提交候选，首个公开全过候选立即停止搜索。无候选、越界、校验失败、运行中断均保留在分母。一次轨迹可能包含多个候选，成功率按题计算。
3. 整组生成记录封存后才运行候选的回归与独立判题。两套均通过才在干净临时 Git 索引重新应用补丁，要求树一致且两套重测结果相同。失败用例不回传。模型独立修复按最终补丁来源计数。执行后纠错要求首个模型候选实际运行、公开失败且后续发起纠错。
4. 真实上游代码通过本机 Git 对象提取。测试使用定向复现、输入夹具和部分依赖替身，覆盖指定函数行为。没有运行上游完整 CI、依赖真实 GPU 或合并到上游。每题只允许在单文件的一个完整函数内编辑。没有跨文件联改或生产级自动交付的结论。

## 两个冻结策略

- [主批协议](plan.json) 绑定 [准入清单](catalog.json)、[BGE-M3 索引回执](retrieval.json)、运行镜像、模型与代码摘要。5 个父版模块中结合静态检索与向量检索取前 12 个候选。模型用结构化排名选函数，经只读 MCP 取证。协议最多 3 次模型调用、每次 512 个输出 token，最多 2 个模型候选和 8 个算子候选。
- [补充批协议](transfer/plan.json) 在公开复现容器中记录父版行和异常事件，不记录局部变量。按失败路径覆盖、异常与静态检索排序。复现输出有差异时丢弃轨迹并回退静态检索。复现环境只加载目标模块和夹具，所以路径提供了很强的文件提示。补充批同时更换编辑表示和搜索预算，最多 2 次模型调用、16 个算子候选。按题隔离模型会话，部分位置并行调度，按编号封存。两批的差值无法归因于单一改动。
- [结构化输出](../../../aetheros/history/ten_model.py) 同时使用解码约束与宿主校验。拒绝截断、非法枚举、未知字段和超预算编辑。[控制流分析](../../../aetheros/history/ten_patch.py) 关联条件、循环、异常处理、模式匹配和提前退出，保留最多 12 个出口与 12 个分支的摘要。主批按行区间提交，补充批按[唯一文本锚点](../../../aetheros/history/path_patch.py)定位。同一原文件上最多 4 个不重叠的修改区间，统一编译、校验作用域、限制新调用和副作用。该检查不能证明语义等价。
- [反馈循环](../../../aetheros/history/path_agent.py) 把原始代码、错误原因和已执行时的实际/期望值送入下一轮。模型须引用真实失败行号，宿主按 AST 去重。重复假设不消耗新的执行额度。[备选变换](../../../aetheros/history/path_search.py) 只可用公开证据指导搜索。实验脚本授权的候选在断网容器运行。本轮提供实验命令和只读交互报告，已有工作台的默认修复策略保持不变。
- [旧题开发记录](development.json) 使用 R4-09 的 K1/K2 既有定位，在两题上均由规则辅助通过，均不计入本轮成绩。

## 主批逐题复盘

[封存的轨迹](frozen.json) · [判题及用量](report.json) · [完整性摘要](SHA256SUMS)

| 题号 | 行为 | 最终证据 |
| --- | --- | --- |
| [T01](https://github.com/Comfy-Org/ComfyUI/commit/88df172790b8ed7b2e6ea7c0f0bd63ca3553921b) | 缓存键区分二进制与整数列表 | 目标未进入可选范围，选中另一段缓存签名逻辑，函数片段不完整 |
| [T02](https://github.com/Comfy-Org/ComfyUI/commit/b5bb83c964519b7574ce9229b2314e04c17592c0) | RGB 与 RGBA 对齐 | 定位正确，首改造成回归，第二次为重复 AST，备选未过 |
| [T03](https://github.com/Comfy-Org/ComfyUI/commit/36357bbcc3c515e37a742457a2b2ab4b7ccc17a8) | 兼容旧字典输出 | 选中结果属性，遗漏构造入口，执行后仍重复原编辑 |
| [T04](https://github.com/Comfy-Org/ComfyUI/commit/f5e66d5e47271253edad5c4eddd817b0d6a23340) | 不同通道数的图像批处理 | 选成拼接函数，超出写入范围 |
| [T05](https://github.com/Comfy-Org/ComfyUI/commit/c515bdf3710e77233e5b4baa24e038de8e86f56e) | 损坏或空的用户配置 | 选成模型文件缓存函数，超出写入范围 |
| [T06](https://github.com/Comfy-Org/ComfyUI/commit/cdc3b97dd5b8f3f7d4915ef9884e0432057cb1a0) | YAML 配置相对路径 | 定位正确，两次编辑无法编译，候选未覆盖完整行为 |
| [T07](https://github.com/Comfy-Org/ComfyUI/commit/26b73728053a786c429356fc02a7c98868d2ba02) | 噪声调度切分边界 | 选成基础调度函数，编辑未通过编译 |
| [T08](https://github.com/aiming-lab/AutoResearchClaw/commit/f8d5a9a66e408742c600ee0f2dd3341cae276722) | Azure 配置字段为空 | 首轮输出截断，模型二次生成空值兜底，公开 3/3、回归 5/5、独立 7/7，干净复验一致 |
| [T09](https://github.com/aiming-lab/AutoResearchClaw/commit/5dc7fcc859a1b4ecddd871aca552d4d22517b768) | 聊天记录序列化 | 选中消息构建函数，编辑请求发出后主进程退出，未收回执，计失败 |
| [T10](https://github.com/aiming-lab/AutoResearchClaw/commit/256f2f74ce160ca925f2686b84c53c8ded77cbb0) | 整数配置容错 | 定位正确，两轮编译失败，备选至多通过 2/3 公开样例 |

T09 的宿主进程退出码为 143，具体触发原因未确认。保留已完成的定位、读取与待处理请求摘要，核对后移除残留的隔离容器。仅为尚未启动的 T10 创建新会话。没有对 T09 重试、填充回复或估算丢失的 token。[中断审计](../../../aetheros/history/ten_interrupted.py) 在不改变主批策略的前提下重新生成待处理请求并核对摘要。主批总计发起 23 次本地请求，22 份完整回执，Token 与耗时仅报告已确认的下界。

## 补充批逐题复盘

[独立协议和准入](transfer/plan.json) · [执行路径和生成记录](transfer/frozen.json) · [判题及用量](transfer/report.json) · [完整性摘要](transfer/SHA256SUMS)

| 题号 | 行为 | 最终证据 |
| --- | --- | --- |
| [U01](https://github.com/Comfy-Org/ComfyUI/commit/95e1059661f7a1584b5f84a6ece72ed8d8992b73) | 语言模型元数据缺失 | 模型一次替换两处元数据取值，公开 3/3、回归 4/4、独立 5/5，干净复验一致 |
| [U02](https://github.com/Comfy-Org/ComfyUI/commit/204e65b8dcb2db2014f40e1b4c8def3a00150cde) | 分词结果兼容二元组 | 两次替换都未形成合法推导式，3 个备选也未过公开测试 |
| [U03](https://github.com/Comfy-Org/ComfyUI/commit/225c52f6a4fb4e4591ee1fa648bbb8d4266b324a) | SVG 类型注册 | 初次编辑格式非法，二次引入受限新调用，备选未修复 |
| [U04](https://github.com/Comfy-Org/ComfyUI/commit/0a7f8e11b6f280b1b574f5dd642e0b46b8f0e045) | 不同尺寸和通道的预览 | 宿主两次报局部变量未绑定。列表推导式的元素与绑定处同行，当前检查可能误拒。两个候选均未执行，不能断言放行就能修好 |
| [U05](https://github.com/Comfy-Org/ComfyUI/commit/f82314fcfcc4d83b307f30f06e77db44e95686cf) | 调度器相邻重复值 | 两次未能匹配原文锚点，16 个备选均失败 |
| [U06](https://github.com/Comfy-Org/ComfyUI/commit/831511a1eecbe271e302f2f2053f285f00614180) | 初始化污染共享配置 | 连续两次编译失败，未形成可执行备选 |
| [U07](https://github.com/Comfy-Org/ComfyUI/commit/2c80d9acb9a542fef843954370390369093b6ac4) | 模糊掩码重塑 | 两次无法编译，16 个备选未能修复 |
| [U08](https://github.com/aiming-lab/AutoResearchClaw/commit/67942487844b983a349216cbcc1536f448a8dbd9) | Markdown 标题提取 | 首改执行结果不变。第二轮指出失败样例 1，生成相同 AST，16 个备选均失败 |
| [U09](https://github.com/aiming-lab/AutoResearchClaw/commit/07de41996d77a512380e45cdcb933fc515330d29) | 系统启动器可用性 | 两次属性检查被拒。第 5 个规则候选把异常路径改成返回真，公开 3/3，但回归仅 3/5、独立仅 4/7。判失败，不再尝试 |
| [U10](https://github.com/aiming-lab/AutoResearchClaw/commit/5b66459c450b40e1af7b0cc75345db18b8256a6a) | 中断时临时文件描述符清理 | 两次候选均引入了未获允许的调用，9 个备选也没能解决重复关闭 |

## 结果解释与后续优先级

**两个成功案例分别验证了输出异常恢复和联合修改。** T08 发生在候选真正执行之前，U01 首次编辑即通过。两组均未出现模型首改执行失败后、根据测试反馈修复并通过独立验收的真实案例。合成反例测试验证了这条路径可以运行，真实收益尚未得到证明。

1. **先把反例变成不同的可执行修改。** T02、T03 和 U08 都引用了失败行，但纠错结果仍是同一棵 AST。下一轮应在开发集检查错误假设能否被反例排除，并要求候选说明该行输出会如何改变。T08 类型的输出截断恢复单独记录。
2. **修复编辑检查器的误拒并保留限制。** U04 的两个列表推导式把 `img` 的绑定与读取放在同一行（868），按行号判断先后会误拒。应先用合成测试检查推导式的局部作用域及求值顺序，再比较放行率和真实正确率。U03、U09、U10 涉及调用限制，不能根据单个样例直接扩大操作范围。
3. **防止规则对公开样例过拟合。** U09 将异常分支统一改为成功，遗漏真正异常。它说明公开通过不等于修复有效。补充批命中 10 个目标，实际只有 1 个独立通过，主要损失已落在编辑与验证环节。下一轮须使用另一组新提交，锁定相同的文件提示、候选预算与判题规则再比较。


## 离线复算与验收

从仓库根目录运行以下命令。第一组仅需 Python 3.12 或 3.13 标准库，依据原始回执核算通过数、调用次数、Token、耗时、重复执行标识、授权摘要与判题状态。两个 CSV 输出路径都须尚不存在。

```bash
python -IB docs/evidence/r4-10/recount.py --csv main.csv
python -IB docs/evidence/r4-10/recount.py --transfer --csv transfer.csv
```

第二组在完整检出中额外验证策略源码、清单摘要与第二套计分逻辑，并导出可在浏览器直接打开的本地报告。导出拒绝覆盖已有文件。

```bash
python -IB scripts/aetheros_ten_verify.py
python -IB scripts/aetheros_ten_verify.py --transfer
python -IB scripts/aetheros_ten_html.py --output R4-10.html
python -IB scripts/aetheros_ten_html.py --transfer --output R4-10-transfer.html
```

深度复验需要本机已有的两个 Git 仓库及对应历史对象。将 `OSS` 设为包含 `ComfyUI` 和 `AutoResearchClaw` 两个目录的父目录。缺失对象时不允许延迟拉取。带 `--repo` 重放检索与选择、模型请求指纹、MCP 证据、补丁及 Git 树。再加 `--execute` 要求 Docker 本地已有冻结的测试镜像，会重新运行准入、轨迹采集（补充批）、公开测试、候选验收与适用的干净复验。复验不重新推理，也不修改真实仓库。

```bash
export GIT_ALLOW_PROTOCOL='' GIT_NO_LAZY_FETCH=1 GIT_NO_REPLACE_OBJECTS=1
python -IB scripts/aetheros_ten_verify.py --repo "${OSS:?}" --execute
python -IB scripts/aetheros_ten_verify.py --transfer --repo "${OSS:?}" --execute
```

[主批采集命令](../../../scripts/aetheros_ten.py) 和 [补充批采集命令](../../../scripts/aetheros_transfer.py) 供研究实现及复现实验。历史主批因 T09 中断由[专用工具](../../../scripts/aetheros_ten_interrupted.py)封存及送判，已发布的数据请使用上面的验证命令。摘要用于在可信提交上检测变化，无法证明外部人员未见过上游修复或排除模型训练集重叠。所有成功率仅描述各自 10 题。
