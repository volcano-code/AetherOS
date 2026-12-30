# AetherOS

**面向 Python 项目维护者的本地代码修复工作台** · Hermes + Qwen3 8B + 只读 MCP

一份修复空列表异常的补丁，把单元素列表也清空了。它通过了公开测试。AetherOS 在单独授权的保留检查里发现回归，阻止导出。换一份候选，维护者可以查看差异、分别批准两组断网测试、下载交付包，再在新副本中复跑和撤回。

**[R5-10 · 自动复现、语句编辑与执行反馈](docs/evidence/r5-10/README.md)**　六仓 17 道新历史题，复现并定位 16 道。协同与纯规则冻结环境各严格通过 1 题，补验后各通过 2 题，未证明稳定增益。另有六份已知普通工单在隐藏实际输出后全部复现。

**[R5-09 · Issue 定位与多候选协同修复](docs/evidence/r5-09/README.md)**　六仓十题，复现并定位 9 题。协同与纯规则各通过严格验收 2 题，模型独立通过 0 题。补齐本地依赖后协同多通过 1 题，暂未证明稳定增益。

**[R5-08 · 执行证据与本地模型对照](docs/evidence/r5-08/README.md)**　10 道新历史缺陷，已给定待修函数。Qwen3 8B 编辑执行 7/10，DeepSeek-R1 32B 为 5/10。补充上游复核后，两个模型和纯规则各修复 1 题。编程专用模型因缺少权重待测。

**[R5-07 · 动态变量追踪与反事实验证](docs/evidence/r5-07/README.md)**　可选用局部变量快照、分支试验与失败补丁纠错。开发集模型编辑执行 12/21，纯规则与规则加模型两组均有 9/40 题同时通过保留和上游测试，尚无严格净增益。

**[R5-06 · 语义编辑与跨文件审批](docs/evidence/r5-06/README.md)**　可选用本地 Qwen3 8B 结合执行路径和变量依赖生成协同补丁。已披露开发集自由编辑执行 38/69，保留与上游测试同时通过 2/40，尚未证明相对规则的修复增益。

**[R5-05 · 从问题描述到执行定位](docs/evidence/r5-05/README.md)**　支持中文或英文输入输出、Python 堆栈、简单 pytest 断言和跨文件调用关系。已披露的六份普通问题单从定位 4 题到 6 题。尚无真实用户未知工单验证。

**[R5-04 · 统一工作台、单题与批量评测](docs/evidence/r5-04/README.md)**　使用 `scripts/aetheros_workbench.py repair` 启动本地审批。六份已披露问题单在三入口回放一致。packaging 与 boltons 两份已知修复完成脚本审批、原包分区验收、交付与临时副本回滚。

**[R5-03 · 根因分析和多轮修复](docs/evidence/r5-03/README.md)** · [工作台试用](docs/evidence/r5-03/workbench/README.md) · [执行路径回放](docs/evidence/r5-03/report.html) · [普通问题单对照](docs/evidence/r5-03/direct/README.md) · [候选差异](docs/evidence/r5-03/patches.md) · [本地预览](docs/evidence/r5-03/search/preview/README.md) · [离线复核](docs/evidence/r5-03/replay.md)

Agent 现在会对照成功和失败路径，追踪赋值、分支、调用与异常，把执行反例带入下一轮编辑。已知 40 题上，直接编辑通过 6 题，模型选取或重写与纯规则各通过 13 题。三组全新历史缺陷各十题，带模型策略分别通过 **0、1、0** 题，纯规则各通过 0 题。这三组中唯一通过的是模型在首稿修好的 [boltons 空样本分位数问题](docs/evidence/r5-03/search/README.md)。这三组都没有在执行失败后修好题目。[揭晓后的 C 组回归](docs/evidence/r5-03/transfer/review/README.md)补上类型、赋值与边界检查，模型与规则通过 3/10，纯规则通过 1/10。全部验证离线完成，未调用付费 API。

另用[六份普通问题单](docs/evidence/r5-03/direct/README.md)测试最新的本地预览入口。模型路径通过 **1/6**，纯规则为 **0/6**。两边都正确定位四题。模型首稿修复的 packaging 平台名称问题，在原包通过 12/12 个输入。上游测试缺少依赖，补充检查单列。该组只能说明有具体成功案例，尚未验证稳定的多轮修复增益。

**[R5-02 · 模型编辑和自主纠错](docs/evidence/r5-02/README.md)** · [工作台试用](docs/evidence/r5-02/workbench/README.md) · [逐题复盘](docs/evidence/r5-02/cases.md) · [离线对照页](docs/evidence/r5-02/report.html) · [复核方法](docs/evidence/r5-02/replay.md)

在四个仓库的 24 道新缺陷上，本地 Qwen3 8B 使用相同定位和三轮预算，取得完整执行记录的请求从 4/64 提升到 **32/57（56.14%）**，低于 60% 的目标。独立通过从 0/24 提升到 **3/24**，其中两题依靠执行反馈修正。共有 4 题通过相应的上游变更测试，其中一题在额外边界输入上仍有回归。未调用付费 API。

在单独登记的[补充 16 题](docs/evidence/r5-02/extension/README.md)上，变量作用域提示把完整执行率从 23/38 提至 **26/38（68.42%）**。两版各独立通过 1 题。新版通过的补丁在[另行复核的迭代器输入](docs/evidence/r5-02/diagnostics.md)上失败，实验选项保留供对照。两批独立计分。

**[R5-01 · 多处协同编辑](docs/evidence/r5-01/README.md)** · [操作指南](docs/evidence/r5-01/editor.md) · [双文件真实模型演练](docs/evidence/r5-01/workbench/README.md) · [离线逐题查看](docs/evidence/r5-01/report.html)

在 24 道已揭晓的开发题上，参考补丁可表达数从 2 提升至 20。固定原定位结果，完整编辑执行 13/55 次，单表达式补充实验执行 6/20 次。原入口保留输入分别通过 2/24 和 1/24。下方的 R4 候选包只回放此前版本。

**[下载 R4.26.0-rc1 离线回放](https://github.com/volcano-code/AetherOS/raw/cd21210f4bc7697bce9fb82efb4b5ef72a7a894c/releases/candidates/AetherOS-R4.26.0-rc1.zip)** · [校验值](releases/candidates/AetherOS-R4.26.0-rc1.zip.sha256) · [90 秒演示](docs/evidence/r4-26/DEMO.mp4) · [自己运行工作台](docs/evidence/r4-26/local.md) · [结项证据](docs/evidence/r4-26/README.md)

[![审批演练中，人工反例通过公开测试，但保留检查只有六项通过，系统拦截交付](docs/evidence/r4-26/rejected.png)](docs/evidence/r4-26/START.md)

解压并打开 `index.html` 即可比较两份候选。用 Python 3.12 或 3.13 在解压目录运行 `python -IB replay.py`，或在完整源码根目录运行 `python -ISB scripts/aetheros_closeout.py --published`。两者均只读历史证据，不调用模型。候选包不含权重和服务端。

| 评估范围 | 结果 | 解读 |
| --- | --- | --- |
| [固定开发集](docs/evidence/r4-22/README.md) | Qwen3 8B 加规则回退 10/12，混合检索加规则 1/12 | 包括 4 次模型执行失败后用受限编辑挽回。题目已用于开发 |
| [六仓新缺陷](docs/evidence/r4-25/README.md) | 词法规则、混合规则、模型加回退均为 **0/24** | 两次公开通过均为规则回退，均未通过保留检查。未观察到模型增益 |
| [独立工作台实测](docs/evidence/r4-25/native.md) | 6/6 复现，1/6 形成提案，**0/6 交付** | 只将两个[已复验的历史样板](docs/evidence/r4-23/README.md)用于演示 |
| [真人试用](docs/evidence/r4-26/trial/README.md)与[专用模型](docs/evidence/r4-24/README.md) | 两项均未测 | 脚本不计入真人，缺少本地 Coder 权重 |

优先试用「词法检索 + 规则」的无模型库存示例。模型修复仍为实验功能，需要逐份审核。当前交付为研发分支上的回放候选包，未正式发版。

**面试材料**　[AI 应用开发](docs/evidence/r4-26/APPLICATION.md)（[单页 PDF](docs/evidence/r4-26/APPLICATION.pdf)）· [Agent 开发](docs/evidence/r4-26/AGENT.md)（[单页 PDF](docs/evidence/r4-26/AGENT.pdf)）· [10 分钟技术追问与四次模拟](docs/evidence/r4-26/INTERVIEW.md)

## R3 历史演示 · 退款工单与 Git 交付

维护者提交一笔被拒的退款工单。模型查询政策、读取原文、提交候选。工作台展示引用与差异，维护者可拒绝，也可依次批准编辑、断网测试和交付。东区样例第一轮仍按 168 小时判断，第二轮改按当地日期计算。冻结后独立检查从 5/6 到 6/6。审批由脚本模拟，补丁交付到本地 Git。真人试用 0 人。

**[下载 R3.0.0 离线包](https://github.com/volcano-code/AetherOS/raw/e46adeb61de26dd978b41add9d51623ed0c97a63/releases/AetherOS-R3.0.0.zip)** ·
[校验文件](releases/AetherOS-R3.0.0.zip.sha256) ·
[发布演练与回滚](releases/README.md) ·
[实测源码 6f506a7](https://github.com/volcano-code/AetherOS/tree/6f506a75785e986740b7932d586428fc8c363d8f) ·
[本轮下载复验回执](docs/evidence/r3-10/delivery.json)

| 方向 | 90 秒实测回放 | 简历、现场讲解、失败复盘与追问 |
| --- | --- | --- |
| AI 应用开发 | [从工单到验收](docs/evidence/r3-10/application.mp4) | [为什么改了文本却没有修好](docs/evidence/r3-10/application.md) · [PDF](docs/evidence/r3-10/application.pdf) |
| Agent 开发 | [动作选择与预算](docs/evidence/r3-10/agent.mp4) | [为什么第二轮还算错金额](docs/evidence/r3-10/agent.md) · [PDF](docs/evidence/r3-10/agent.pdf) |

解压后打开 `index.html`，或在解压目录运行 `python -IB replay.py`（Python 3.12/3.13 标准库）。8 对合成任务关闭自主工具选择，固定注入 BM25 引用后独立全过从 0/8 到 5/8，仍有 3 题失败。此命令复算历史计数，不发起模型调用。[复算口径](docs/evidence/r3-10/README.md)

AetherOS uses Hermes as its sole agent runtime. The workbench separates proposals from authorized edits, isolated tests and delivery. The release kit replays recorded local runs and synthetic controls offline.

## R4 · 仓库接入、执行反馈与独立验收

[R4-26 · 用户试用、发布候选与求职演示](docs/evidence/r4-26/README.md) ·
[R4-25 · 24 题模型侧盲测](docs/evidence/r4-25/README.md) ·
[R4-24 · 模型就绪与冻结](docs/evidence/r4-24/README.md) ·
[R4-23 · 两仓交付和冷暖启动](docs/evidence/r4-23/README.md) ·
[R4-22 · 失败反馈和重新审批](docs/evidence/r4-22/README.md)

[R4-21 · 全仓函数定位与原生测试复现](docs/evidence/r4-21/README.md) · [离线逐题看板](docs/evidence/r4-21/report.html) · [工作台操作](docs/evidence/r4-21/workbench.md)

固定 12 道开发题上，定位正确从 **10/12 提升至 11/12**。12 个目标均进入前八。E08 从漏召回升至第 5，E02 的两个同名函数都匹配公开现象，系统请求补充样例并计一次失败。通过工作台在 humanize 和 python-dotenv 复现 4 个历史缺陷。humanize 整目录仍缺 `benchmark` 夹具。定位成绩和上游参考修复均不计入自主修复率。

使用 `python -IB scripts/aetheros_twentyone.py check` 复算定位结果，`python -IB scripts/aetheros_twentyone.py check-product` 核对工作台与仓库测试记录。两条命令均不需要模型。

[R4-20 · 表达式精准编辑与校验反馈](docs/evidence/r4-20/README.md) · [离线逐轮看板](docs/evidence/r4-20/report.html) · 固定 12 道开发题，旧版、主组、填空组和约束组独立通过数依次为 **2、2、4、5**。约束组模型编辑执行率为 **13/23（56.52%）**，其中 11 次在全部公开样例上正常返回。5 题均由模型首次编辑修好，执行后继续纠错尚未挽回失败题。各组分开计分，结论限于已公开的受控开发集。

运行 `python -IB scripts/aetheros_twenty.py check` 可以离线核对 R4-20 归档、分母、逐题结果与该阶段的默认策略，无需本地模型。

[R4-19 · 工作台与评测共用策略、指标复核和任务池](docs/evidence/r4-19/README.md) · 7 组固定输入和 1 组合成仓库本地模型联调中，两条入口的决策一致。已将 R4-18 的 12 题冻结为开发集，复算独立通过 **2/12**。新登记 41 项静态候选，受控题按仓库配额仍缺至少 5 项，正式准入 0 题。本轮没有新盲测成绩。

[R4-18 · 完整语句编辑与跨仓库盲测](docs/evidence/r4-18/README.md) · 四个仓库共 12 题。Qwen3 8B 加规则通过 **2/12**，其中模型首改和规则回退各 1 题。两个规则基线均通过 1/12。未达到 50% 目标，缺少本地编程专用权重，双模型对照待测。

[R4-17 · 长补丁、纠错与三组离线盲测](docs/evidence/r4-17/README.md) · 跨历史查重后 10 道新题，三组均定位 9 题。纯规则和 BGE-M3 加规则各执行 42 个候选，均通过 0 题。Qwen3 8B 直接修复 2 题，**20%**，未达到 50% 目标。

[R4-16 · 跨文件定位、协同编辑与独立盲测](docs/evidence/r4-16/README.md) · 6 个新缺陷全部定位，Qwen3 8B 直接修复 2 个。当前规则组未生成候选，增益只适用于该对照。[本地部署与试用](docs/evidence/r4-16/workbench.md)

[R4-15 · 从 Issue 自主定位、工具调用与配对盲测](docs/evidence/r4-15/README.md) · 3 个仓库的 6 个新缺陷中正确定位 3 个，纯规则与 Qwen3 8B 加规则均通过 0/6。工作台支持样例驱动的自主修复和独立审批。

[R4-14 · 失败轨迹、补丁择优与双模型对照](docs/evidence/r4-14/README.md) · 给定目标函数后，两组模型加搜索均通过 11/12。关闭模型也通过同样的 11 题。[本地 Git 试用与复核](docs/evidence/r4-14/protocol.md)

[R4-13 · 20 个历史函数的编辑评测与逐题复盘](docs/evidence/r4-13/README.md) · Qwen3 8B 在给定函数和公开样例后通过 4/20。第二轮未救回失败题，整仓自主修复率仍待验证。

[R4-12 · 在工作台修复本地 Git 仓库](docs/evidence/r4-12/README.md) ·
[浏览器审核截图](docs/evidence/r4-12/review.png) · [离线复验脚本](scripts/aetheros_projects_verify.py)

启动工作台时追加 `--repository /path/to/repo`，登录后选择「本地仓库修复」。选定已提交的 Python 快照与本机模型，输入 Issue 并确认函数，检查差异后可批准原版和候选的断网测试。原工作区保持不变。Qwen3 8B 与 DeepSeek-R1 32B 在同一合成库存样例均从 1/2 到 2/2。humanize 历史快照定位成功，8B 两次编辑均被校验器拦截。以上是工作台联调，不计入 R4-11。

[R4-11 · 同题双模型对照、编辑校验与执行纠错](docs/evidence/r4-11/README.md) ·
[逐题结果](docs/evidence/r4-11/report.json) · [独立复算](docs/evidence/r4-11/recount.py) ·
[离线交互报告](scripts/aetheros_eleven_html.py)

10 道新历史缺陷上，Qwen3 8B 通过 **0/10**，DeepSeek-R1 32B 通过 **1/10**，均未达到 40%。两组共享公开执行路径与初始提示。32B 为本机通用推理模型，首改修复了预取队列的空流等待问题。主评测中没有通过执行反馈改对的任务。观察失败后，换函数取证并排除重复无效字段的规则在开发回放中修复 V07，单独记录。全程离线，付费调用 0 次。

[R4-10 · 结构化编辑、执行反馈和 20 个新历史缺陷](docs/evidence/r4-10/README.md) ·
[主批](docs/evidence/r4-10/report.json) · [执行路径辅助批](docs/evidence/r4-10/transfer/report.json) ·
[独立复算](docs/evidence/r4-10/recount.py) · [离线交互报告](scripts/aetheros_ten_html.py)

两次冻结分别通过 **1/10**，均未达到 40%。主批保留 1 次中断。补充批利用单模块复现提供的文件线索命中 10/10 个目标函数，模型一次联改两处通过 1 题。另一个规则候选通过公开样例后被独立验收淘汰。真实任务中，首改执行失败后根据反馈修复成功的案例仍为 0。两批采用不同任务与策略，单独计分。全程本地推理，付费调用 0 次。

[R4-09 · 跨仓修复、执行反馈和工作台](docs/evidence/r4-09/README.md) ·
[冻结四题](docs/evidence/r4-09/report.json) · [两道新题](docs/evidence/r4-09/reserve/report.json) ·
[离线回放生成器](scripts/aetheros_repair_html.py) · [证据复验](scripts/aetheros_verify_r409.py) ·
[R4-08 · BGE-M3 与两版 Agent 的新题对照](docs/evidence/r4-08/README.md) ·
[逐步回执](docs/evidence/r4-08/frozen.json) · [离线复算](docs/evidence/r4-08/recount.py) · [交互报告生成器](docs/evidence/r4-08/render.py) ·
[R4-07 · 三道新缺陷与一次宿主误拒复盘](docs/evidence/r4-07/README.md) ·
[标准库复算](docs/evidence/r4-07/recount.py) · [生成交互报告](docs/evidence/r4-07/render.py) ·
[R4-06 · 三仓五题配对评测与逐题复盘](docs/evidence/r4-06/README.md) ·
[逐次用量复算](docs/evidence/r4-06/costs.py) · [生成离线交互页](docs/evidence/r4-06/view.py) ·
[R4-05 · 五题实验协议与单文件修复试点](docs/evidence/r4-05/README.md) ·
[离线复算脚本](docs/evidence/r4-05/replay.py) ·
[R4-04 · 六题准入表、错误对照与断网复验](docs/evidence/r4-04/README.md) ·
[自主定位与缺证停止实测](docs/evidence/r4-04/locate/README.md) ·
[R4-03 · 两个开源仓库的三次历史修复](docs/evidence/r4-03/README.md) ·
[三人试用现场手册](docs/evidence/r4-03/trial/README.md) ·
[R4-02 · OpenAI 真实多步修复验收与首轮走查](docs/evidence/r4-02/README.md) ·
[OpenAI 接入与退款 Agent 联调](docs/evidence/r4-openai/README.md) ·
[试用脚本、同意说明与独立复验](docs/evidence/r4-01/README.md) ·
[humanize #320 父版本与修复版](docs/evidence/r4-01/humanize.json)

R4-09 的 ComfyUI 和 AutoResearchClaw 四道历史缺陷在冻结规则下首次和最终修复均为 **0/4**。改进受限编辑与包装函数取证后，原题开发复验 4/4，三题沿用原首答。新策略独立评测的两道新题均定位到正确函数，修复 **0/2**。另在真实模块里人为引入回归，模型依据执行反例生成的替代补丁通过两轮判题。运行 `python -IB scripts/aetheros_repair_html.py --output r409.html` 可离线逐题查看。工作台增加「跨仓修复复盘」，本机推理需另行启用。

R4-08 在三道未用于前期评测的 ComfyUI 历史缺陷上，比较 R4-07 的多步 Agent 与加入本地 BGE-M3、行号编辑及定向纠错的新版。两组选中目标函数分别为 1/3 和 3/3，**正式修复为 0/3 和 1/3**。新版修复 #12882，回归 6/6、独立检查 7/7，重新应用后复验一致。旧版首答由新编辑器回放也得到同一候选，说明这一题的差异来自宿主编辑限制。两组没有在同一题都进入测试，样本不足以推断一般提升。运行 `python -IB docs/evidence/r4-08/render.py --html report.html --csv runs.csv` 可查看六次实测轨迹。

R4-07 在三道新的 ComfyUI 历史缺陷上比较了固定检索和混合检索 Agent。选中目标函数分别为 2/3 和 3/3，**冻结规则下两组修复均为 0/3**，没有候选进入测试。事后发现 Agent 在 #10362 的原始首答被误拒。单独核验已有递归调用的参数交换后，无需重新推理，原答通过回归 6/6、独立检查 9/9，并在新副本复验一致。该结果不计回原实验。运行 `python -IB docs/evidence/r4-07/render.py --html traces.html --csv positions.csv` 查看六个位置的取证、编辑与纠错。

R4-06 的主批次在首题编辑时中断，按协议封存，余下九个位置未运行。独立补充实验按原顺序各尝试一次，**固定检索 0/5，自主取证 0/5**。三次文件越界、两次主动停止、两次编辑被拒、三次中断，没有补丁进入测试，有效判题配对为 0/5。补充实验已确认 21 次本地调用、8,371 Token，三次启动缺少回执。可运行 `python -IB docs/evidence/r4-06/costs.py` 分批复算，或用 `python -IB docs/evidence/r4-06/view.py paired.html` 查看逐题对照。

R4-05 冻结了五道真实缺陷和两种取证策略。单独用 humanize #320 做端到端试点。初版两组都找对函数，又都原样复制了代码，宿主拒绝无效改动。调整通用编辑提示和字段顺序后，两组独立生成了相同的修复。经脚本审批，原生测试 20/20、独立检查 12/12，重新应用到新副本后结果一致。固定检索用 2 次本地推理，自主取证用 4 次。可运行 `python -IB docs/evidence/r4-05/replay.py` 复算。

R4-04 在 humanize、python-dotenv 和 Click 的六道历史缺陷上复现了父版本失败与上游修复通过。**5/6 满足单文件准入条件**，Click #3328 留作多文件对照。六份刻意构造的近似错误补丁均通过所选上游测试，独立检查逐一识别出错误。另用 humanize #320 做只读试点，本地 Qwen3 8B 自行搜索、按排名读取并定位到 `number.py` 的 `fractional`，移除目标后主动停止。

R4-03 用本地 Qwen3 8B 在 humanize 和 ComfyUI 的父版本上定位函数、提出受限编辑，再由宿主在临时 Git 索引中应用。只看函数名时 **0/3** 通过，增加检索证据后 **1/3** 通过。让两份未通过格式检查的回答各纠错一次，再修复宿主误拒后，**3/3** 通过独立判题和新副本复验。这是三道公开开发题的迭代过程，包含一个旧案例。六场浏览器预检均通过，外部参与者仍为 0/3。

R4-01 的 humanize 负带分数对照复验了上游修复（18/20 到 20/20），与上述 Agent 候选分开计数。

东区退款合成工单已完成真实 OpenAI 多步修复验收。模型经命令行检索、读取政策并提交补丁，共 3 次请求、1,619 个 token。经项目负责人批准，原补丁在临时工作区应用一次。断网开发检查从 2/4 提升到 **4/4**，新快照独立检查从 4/6 提升到 **6/6**。验收阶段没有新增模型调用。浏览器工作台仍使用本地模型，首轮外部真人试用 0/3。

## Review walkthrough · 审核自测与失败复盘

[走查记录与截图](docs/evidence/r3-09/README.md) ·
[十分钟故障复盘](docs/evidence/r3-09/incident.md) ·
[匿名观察模板](docs/evidence/r3-09/observer.md)

The workbench flags pending edits that change text while preserving the
Python syntax tree. Scripted browser checks flagged 4/4 such controls, with
0/4 false alerts on changed trees. All 16 pre/post denials stopped execution.
Two local Qwen3 walkthroughs separately verified the downloaded patch.
No human participants were involved. Replay with
`python -IB scripts/aetheros_review_report.py`.

## Paired repair study · 检索证据能否改善修复

[八对任务与失败分析](docs/evidence/r3-08/README.md) ·
[预登记协议](evals/pairs/v1/PROTOCOL.md) ·
[原始回复与事件链](docs/evidence/r3-08/frozen.json)

On eight synthetic policy-dependent repairs, the same local Qwen3 model passed
all independent checks on **0/8** with the issue and source alone and **5/8**
with fixed BM25 citations. All 16 slots ran once. Total tokens rose from
1,632 to 4,748. Three candidates still failed despite receiving the applicable
rule. This measures automatic evidence injection on this set. Tool choice was
disabled. Run `python -IB scripts/aetheros_pairs.py replay` to verify the report offline.

## Resumable workbench · 断线续传与故障演练

[浏览器录屏](docs/evidence/r3-07/browser.mp4) ·
[事件协议与恢复步骤](docs/evidence/r3-07/README.md) ·
[六条故障轨迹](docs/evidence/r3-07/faults.json)

A browser can resume an authenticated progress stream from the last rendered
snapshot. In a local Qwen3 run, the operator cut the stream, restarted the
worker at approval and denied the change. The task recorded one decision and
zero write dispatches. A separate fault matrix covers concurrent submissions,
cancellation, lost acknowledgements and owner isolation.

## Historical repair · ComfyUI 文件时间异常

[问题、提案、审批与干净检出复验](docs/evidence/r3-06/README.md) ·
[历史回执](docs/evidence/r3-06/report.json)

A local Hermes / Qwen3 turn proposed two timestamp expressions in a host-selected
function. The pinned parent matched 0/2 regression cases. The unedited patch
matched 2/2 plus 5/5 independent checks on a fresh checkout. This scoped replay
used assistant approvals and is scored separately from the ten-task batch.

## Local Qwen3 evaluation · 十题实测与调用链追踪

[逐题成绩和复算方法](docs/evidence/r3-05/README.md) ·
[用量、延迟与回执](docs/evidence/r3-05/report.json) ·
[冻结的模型候选](docs/evidence/r3-05/candidates.json)

On ten public single-file tasks, local Qwen3 passed all independent checks
on **8/10 first attempts and 8/10 final attempts**. There were 8 valid pairs.
A separately registered repeat went from **8/10 to 9/10** in 12 local calls
(7,247 tokens). Two tasks triggered repair. One recovered.
Unconfirmed outcomes remain in each denominator. Generation ran offline
with automatic fixture approvals. Independent grading began only after
the full batch was frozen. See the report for missing usage and failure cases.

[![Per-task independent results and timing breakdown](docs/evidence/r3-05/dashboard.png)](docs/evidence/r3-05/README.md)

## Tool loop · Qwen3 自主取证与两轮修复

[中文案例与离线复现](docs/evidence/r3-04/README.md) · [架构图](docs/evidence/r3-04/architecture.png) · [公开回执](docs/evidence/r3-04/workbench.json) · [失败记录](docs/evidence/r3-04/failed.json)

In the opt-in `--agent` workbench, local Qwen3 chooses native tools.
On a synthetic refund issue it searched via read-only MCP, read the merchant
policy and proposed a patch. A confirmed development failure triggered one
reviewed repair. The final patch passed four development checks and six
independent checks after clean Git reconstruction. A separate no-policy
case stopped without a patch. These are public demonstrations with browser
fixture approvals and local Git delivery. No paid API was used.

[![Review policy evidence beside the proposed fix](docs/evidence/r3-04/round-2-review.png)](docs/evidence/r3-04/README.md)

### Earlier single completion · 本地 Qwen3 经 Hermes 修复代码

[真实补丁、首个失败案例与复验方法](docs/evidence/r3-02/README.md) ·
[Browser evidence](docs/evidence/r3-02/workbench.json) ·
[Local model probes](docs/evidence/r3-02/probes.json)

The opt-in `--local-qwen` workbench runs Qwen3 8B without network access.
On public Issue #13 the approved patch passed 3 development and 5 independent
inputs after clean Git reconstruction. The browser fixture rejected #14
before any edit. The Issues are synthetic, approvals are automated in this
test and draft delivery stays local. These two examples do not estimate a
model success rate.

[![Review a Qwen3 candidate before editing](docs/evidence/r3-02/review.png)](docs/evidence/r3-02/README.md)

### Earlier scripted example · 代码修复的五次审批

**[三分钟看懂项目与实测结果](docs/evidence/phase1-9/README.md)** ·
[下载离线交互回放](docs/evidence/phase1-9/replay.html) ·
[架构图与面试复盘](docs/INTERVIEW_WALKTHROUGH_ZH.md) ·
[Verified source 8c92025](https://github.com/volcano-code/AetherOS/tree/8c920250fd8287b66fb09080bcad2612e0f39378)

Follow a configuration bug through two edits, two isolated tests and one
simulated draft delivery. Switch to the denial case to see one authenticated
receipt and zero dispatches. Hermes runs the agent with scripted replies.
AetherOS verifies the candidate, enforces separate decisions, coordinates
recovery and exports owner-scoped traces.

[![Replay of the first failing development test](docs/evidence/phase1-9/preview.png)](docs/evidence/phase1-9/README.md)

## Verify the offline evidence

From a clean Linux Git checkout with Python 3.12 or 3.13, run 22 recovery
and privacy checks and replay the public batch and retrieval experiment.
No model key, initialized submodule or Docker is needed. Save output
outside the checkout to keep the source check clean.

```bash
python -IB scripts/aetheros_release_checks.py --include-retrieval
python -IB scripts/aetheros_retrieval_diagnosis.py
```

The first command emits a v2 report with the original measurements'
commit IDs and the current checkout ID. Omit the flag for the original
v1 report. The second command shows why retaining only two citations
lost the free baggage allowance and why merging three candidate lists
still missed a loading bay limit. Both commands replay public evidence
without running a model or launching a new MCP session.

## Cross-file retrieval and Hermes MCP

[90 秒复盘两次漏检](docs/RETRIEVAL_DIAGNOSIS_ZH.md) ·
[检索交互演示](docs/evidence/r2-01/walkthrough.html) ·
[完整演示与复算版本 5d5f94f](https://github.com/volcano-code/AetherOS/tree/5d5f94fdd4d54829211076b8abbdb05a955a9ab5)

[Phase 1.10 · 中文实测与失败分析](docs/evidence/phase1-10/README.md) ·
[Interactive offline report](docs/evidence/phase1-10/report.html) ·
[Reproduction guide](docs/PHASE_1_10_RETRIEVAL_MCP.md)

Symbol search found all annotated evidence on 9 of 10 synthetic snapshots.
Only 11 of its 27 citations matched annotations. Direct calls and the two
read-only Hermes MCP tools agreed on all 106 paired results. This isolated
experiment measures retrieval and transport overhead. Model tools remain
disabled in the proposal workflow.

```bash
python -I scripts/aetheros_retrieval.py replay --input docs/evidence/phase1-10/comparison.json
```

### Retrieval ablation and held-out decision · 第二轮 04A / 04B

[消融与采纳决策](docs/evidence/r2-04/README.md) ·
[离线交互报告](docs/evidence/r2-04/report.html) ·
[冻结清单](docs/evidence/r2-04/freeze.json) ·
[保留集汇总](docs/evidence/r2-04/aggregate.json)

BM25 was the only challenger that qualified in the seven-way development
trial. BGE-M3 led on recall but exceeded the 200 ms warm P95 limit in that
batch. On a separate synthetic split, BM25 improved budgeted macro recall
from 35.4% to 70.8% against symbol search. Across 12 paired families it won
6, tied 4 and lost 2. Three of 24 queries regressed. The application default
is unchanged. Recompute the public experiment and verify the aggregate
decision offline with the standard library.

```bash
python -IB scripts/aetheros_retrieval_ablation.py verify
```

### Local BGE-M3 and hybrid retrieval · 第二轮 03A / 03B

[五种检索方法与两处退化](docs/evidence/r2-03/README.md) ·
[离线交互报告](docs/evidence/r2-03/report.html) ·
[Reproducible public run](docs/evidence/r2-03/comparison.json)

On the 24 public development queries, budgeted macro recall was 52.1% for
BGE-M3 alone, 39.6% for three-way reciprocal rank fusion and 35.4% for
symbol search. Each snapshot has only five candidates. The report separates
ranking losses from context truncation. Replay all 120 results with the
standard library and recorded vectors.

```bash
python -IB scripts/aetheros_retrieval_v2.py replay --input docs/evidence/r2-03/comparison.json
```

### Paired retrieval questions · 第二轮 02A / 02B

[数据与标注说明](docs/evidence/r2-02/README.md) ·
[离线题族浏览器](docs/evidence/r2-02/families.html) ·
[Evaluation protocol](evals/retrieval/v2/PROTOCOL.md)

The next retrieval study pairs two phrasings of each question across
12 public and 12 held-out families. Check the public data, evidence spans,
1,200-byte budgets and commitment without running a ranker or reading private files.

```bash
python -IB scripts/aetheros_retrieval_split.py check
```

## Reproduce the offline evaluation

[Phase 1.8 · 中文复现实验](docs/PHASE_1_8_BATCH_EVALUATION.md) ·
[Results and downloadable interactive report](docs/evidence/phase1-8/README.md) ·
[10 public task profiles](evals/v1/development.json) ·
[Commitment to 10 separate held-out tasks](evals/v1/holdout.lock.json)

A paired run keeps the same first proposal for both policies. Only a confirmed
development failure can start one repair. Independent grading waits until the
whole batch is frozen. Try the Unicode label task to see a change that passes
the development tests but fails independent examples. Replies are scripted.
Live inference and model quality on the held-out split remain unmeasured.

## Try the offline Issue workbench

[Start the workbench · 中文启动与三分钟演示](docs/PHASE_1_9_OFFLINE_WORKBENCH.md) ·
[Review the browser acceptance test](scripts/aetheros_workbench_probe.py)

Choose one of ten public Issues, inspect the full diff, approve an edit and its isolated
tests separately, then review a simulated draft PR. The browser records decisions.
By default the worker runs pinned Hermes with scripted replies, edits a
disposable copy and runs development tests in Docker. No API key is required.

![Round two highlights the replacement for solution.py and retains the first failed test](docs/evidence/phase1-9-round-2.png)

> **Phase 1.7b · one bounded repair** · [Run the offline workflow / 中文复现与判题说明](docs/PHASE_1_7B_OFFLINE_REPAIR.md).
> Three public Python defects exercise first-pass success, one repair and a failed second attempt.
> Each edit and test requires a new authenticated decision. Docker evaluates frozen
> candidates against independent examples. The provider and GitHub publication are simulated.

> **Phase 1.7a · offline proposal demo** · [Run the three scenarios / 中文演示](docs/PHASE_1_7A_MODEL_ADMISSION.md).
> A pinned Hermes AIAgent runs in a networkless container with a simulated provider.
> The approved fixture edit is tested in a separate container. A wrong path is
> rejected and a timed-out turn remains UNKNOWN. Live model quality is unmeasured.

> Phase 1.6 adds **durable capability admission and session pins** to the existing workspace and narrow Hermes registry paths. Restart reads the original owner-scoped authority; revocation and explicit migration are persisted, and old actions cannot regain authority through a later identical-manifest grant. Admission guards share the original execution transactions. [Implementation and scope](docs/PHASE_1_6_DURABLE_CAPABILITY_ADMISSION.md). The [Phase 1.5 authenticated workbench](docs/PHASE_1_5_AUTHENTICATED_APPROVALS.md) remains the decision interface for edit → tests → draft-PR reviews. Full-runtime tool admission, artifact encryption and lifecycle retention remain pending.

> The [delivery plan](docs/DELIVERY_PLAN_2026_12.md) and [roadmap](ROADMAP.md)
> distinguish the offline workbench and retrieval experiments from pending
> live-model evaluation. Hermes remains the runtime. Upstream v1.0.2 is a
> compatibility assessment candidate. See the
> [runtime decision](docs/adr/0006-evidence-led-runtime-evolution.md).

The earlier live product [draft PR #15](https://github.com/volcano-code/AetherOS/pull/15)
remains separate evidence: its delivery succeeded, its original acceptance report
retains a later observer failure, and a corrected read-only run matched the exact
approved PR. The 2026-12-05 partial attempt remains **UNKNOWN**.
[Historical outcomes](docs/PHASE_1_4_1_ISSUE_LINKED_DELIVERY.md#actual-run-evidence)
are preserved without replay or rewriting their results.

## Frozen project decisions

- Base runtime: Hermes Agent (the only Agent Runtime).
- Upstream reference: NousResearch/hermes-agent, pinned at f7e2898aaefc8f967dbf7345e3999a65672fe60e.
- Long-term scope: Full. Near-term delivery: one bounded Issue-to-draft-PR workflow.
- RSI mode: controlled Harness/Playbook optimization only.
- Agnes Harness: architectural reference only; no Agnes source, package, or runtime is imported.
- Architecture: extension-first; preserve Hermes prompt-cache, plugin, tool, and profile-isolation invariants.

## Core architecture

- Event Ledger: append-only task/effect streams, sequence checks, SHA-256 hash chain, deterministic replay, and task projections.
- Effect Kernel: durable intent, action-bound one-shot permit, dispatch-started, settlement, UNKNOWN outcome, and explicit reconciliation. Unknown effects are never automatically replayed.
- Authenticated Approvals: short-lived owner credentials, private exact review envelopes, owner-filtered browser review, and atomic service-decision/audit receipts without execution.
- Capability Governance: owner-scoped durable manifest trust, revocation and session pin generations; transactional admission for workspace and narrow registry dispatch. Declarations are not an OS sandbox.
- Two-level RSI contracts: session-scoped learning and declarative Playbook candidates requiring independent evaluation and human promotion; an evaluation worker and measured improvement remain planned.
- Hermes Adapter: a narrow integration boundary; AetherOS does not reimplement Hermes' Agent Loop or duplicate its conversation store.

## Repository layout

- aetheros/ledger: event records, SQLite store, integrity verification, replay, and projections.
- aetheros/effects: Effect Sandwich state machine, host-bound dispatch gateway, and one-shot permits.
- aetheros/capabilities: capability manifests, legacy in-memory admission and durable owner-scoped trust/pin histories.
- aetheros/approvals: credential administration, durable owner-scoped reviews, authenticated decisions, strict ASGI API and packaged browser workbench.
- aetheros/tasks: task domain state transitions, workspace review and recovery.
- aetheros/tasks/workspace_review_store.py: private, content-digested review artifact persistence.
- aetheros/tasks/workspace_recovery.py: restoration of exact WAITING_APPROVAL reviews and owner decisions.
- aetheros/tasks/workspace_lease.py: durable worker ownership, heartbeat and monotonic workspace epochs.
- aetheros/tasks/workspace_execution_recovery.py: fencing, observation and explicit reconciliation of interrupted executions.
- aetheros/tasks/test_execution.py: independent test approval, one-shot execution and durable result references.
- aetheros/tasks/github_delivery.py: separate draft-PR approval, tested-file binding, one-shot delivery and read-only observations.
- aetheros/tasks/github_issue.py: atomic task/Issue association, offline source readback and current-source verification.
- aetheros/integrations/github/issues.py: bounded read-only snapshots pinned to the exact repository and Issue identities.
- aetheros/delivery: private immutable delivery review and result artifacts.
- aetheros/testing: immutable source snapshots, restricted Docker unittest execution and private evidence.
- aetheros/workspaces/fencing.py: private permanent revocation gates checked at the actual file-write boundary.
- aetheros/harness: immutable, content-addressed Harness specifications.
- aetheros/rsi: baseline promotion gates and two-level Playbook evolution.
- aetheros/security: action-digest-bound approval contract.
- aetheros/integrations/hermes: isolated AIAgent subprocess adapter and narrow registry handler gateway.
- aetheros/integrations/github: fixed-repository HTTPS reads and create-only draft-PR delivery, without write retries.
- aetheros/workspaces: revision-checked replacement of explicitly allowed existing text files.
- tests: deterministic, network-free contract and failure-path tests.

## Development

Python 3.12+; the control-plane core and ASGI application use the standard library.
The optional `web` extra installs the pinned Uvicorn server. Development is
cloud-first: GitHub Actions runs the Python matrix, static checks, package build,
dependency audit, license inventory, SBOM generation and real Chromium approval
acceptance. See [Cloud Development](docs/CLOUD_DEVELOPMENT.md) and
[Release Gates](docs/RELEASE_GATES.md).

The pinned Hermes runtime targets Python 3.14 in its own environment. CI tests
the real registry seam separately on 3.14 with its minimal import dependency;
this does not run the complete Hermes runtime or upstream suite.

The separate Linux Docker CI job builds the isolated AIAgent image and exercises real containment, time/output limits,
and reviewed edit-to-test evidence. It requires cgroup v2 and default seccomp;
absence of the backend fails the probe. There is no unsandboxed test fallback.

Phase 1.6 implementation `e8ba613` passed [push CI](https://github.com/volcano-code/AetherOS/actions/runs/48006968830)
and [PR CI](https://github.com/volcano-code/AetherOS/actions/runs/48007043679), both
**9/9 jobs on attempt 1**, with **697 contracts per Python version**. Its new
real-Hermes durable admission probe passed **17 checks** across five process
scenarios, including one real edit and **zero consumer reauthorization events**.
The original Hermes 12/11/9/12, Chromium 13, Docker 24, authenticated-delivery 23
and HTTPS five-check gates also passed. Actual reports, scope distinctions and
verified archive/file digests are retained in
[Phase 1.6 verification](docs/PHASE_1_6_DURABLE_CAPABILITY_ADMISSION.md#verified-cloud-implementation).

The standard delivery probe now runs **23 checks** with authenticated approvals:
read-only Issue intake, three owner-authenticated decisions consumed by the
production services, an actual pinned-Hermes edit and actual Docker tests,
followed by explicitly simulated GitHub writes backed by independent Git objects.
It verifies that recording each approval changes no execution counter. Its
stale-Issue check sends no mutation, and a fresh process reads the original
source/results offline. This probe's credential/inbox calls are in process;
the separate real HTTP/Chromium job validates the browser boundary.

Implementation `6141deb` passed [push CI](https://github.com/volcano-code/AetherOS/actions/runs/47782146025)
and [PR CI](https://github.com/volcano-code/AetherOS/actions/runs/47782197694), each
with **9/9 successful jobs** and **629 contracts per Python version**. Actual
reports verified 13 browser checks, 23 authenticated Hermes/Docker delivery
checks, 24 Docker containment checks and Hermes 12/11/9/12 checks. The optional
server was included in the successful dependency audit and package checks.
[Phase 1.5 verification](docs/PHASE_1_5_AUTHENTICATED_APPROVALS.md#verification)
preserves the reports and their exact scope.

The refined UI at `445fd2d` also passed [push](https://github.com/volcano-code/AetherOS/actions/runs/47784203751)
and [PR](https://github.com/volcano-code/AetherOS/actions/runs/47784215164) CI,
both 9/9 jobs. Its 13 browser checks additionally verify complete expandable
technical details and accurate historical-decision wording. See the
[actual screenshot and immutable evidence](docs/PHASE_1_5_AUTHENTICATED_APPROVALS.md#reviewed-ui-follow-up).

Another CI job runs five production HTTPS checks with nine GET requests,
including Issue #13, using only Contents/Issues read permissions. The historical
Phase 1.4.1
[push run](https://github.com/volcano-code/AetherOS/actions/runs/47494865356)
and [PR run](https://github.com/volcano-code/AetherOS/actions/runs/47494891956)
passed all eight jobs: 566 contracts on each Python version, Hermes checks
12/11/9/12, Docker's five scenarios/24 checks, delivery's 20 checks and HTTPS's
five checks/nine GETs/zero writes.
Contract fixtures require the `git` executable; product GitHub object hashing
uses the Python standard library and does not invoke Git or a shell.

After the owner confirmed Actions PR-creation permission, the new
[2026-12-07 live run](https://github.com/volcano-code/AetherOS/actions/runs/47756967424)
used a fresh reviewed manifest, UUID, baseline and launch branch. Actual Docker
reproduced the historical Harness defect; the pinned Hermes worker changed only
`aetheros/harness/schema.py`; the same eight regressions then passed in Docker.
Both containers were confirmed terminated and removed. All five production
POSTs returned **201**, all ten journal events were recorded, and product
[draft PR #15](https://github.com/volcano-code/AetherOS/pull/15) was verified and
settled as `published` with effect `succeeded`.

The [original 2026-12-07 report](docs/evidence/phase1-4-1-live-acceptance-2026-12-07.json)
retains its overall `failed` result and later observation `unknown`: the
observer required `maintainer_can_modify` from a PR-list item, where GitHub
omits that detail-only field. The fix retrieves and fully verifies the PR
detail. A separate [read-only run](https://github.com/volcano-code/AetherOS/actions/runs/47758799616)
rebuilt the exact original plan and matched PR #15 using **23 GETs and zero
writes**; its [report](docs/evidence/phase1-4-1-observation-2026-12-07.json)
does not update historical settlement or access the private Ledger.

The product PR's [Cloud CI](https://github.com/volcano-code/AetherOS/actions/runs/47757130710)
passed all eight jobs on attempt 2, including 566 Python 3.12 contracts. The
observer fix `91b240b` passed [push CI](https://github.com/volcano-code/AetherOS/actions/runs/47758739431)
and [PR CI](https://github.com/volcano-code/AetherOS/actions/runs/47758746178),
each with all eight jobs successful and 570 contracts per Python version;
local contracts, Ruff and compilation also passed. The
[development PR #14](https://github.com/volcano-code/AetherOS/pull/14) and product
PR #15 remain open drafts and unmerged; the development PR is separate from
product connector evidence.

The historical [2026-12-05 run](https://github.com/volcano-code/AetherOS/actions/runs/47495055861)
and its [original report](docs/evidence/phase1-4-1-live-acceptance.json) are
preserved: four POSTs returned 201, the PR POST returned 403, and the partial
branch remains with UNKNOWN. Its permission-policy cause was not established
by that run. Neither historical attempt was rerun, and the later read-only
check did not create, repair or delete remote objects.

~~~bash
python -m compileall -q aetheros
python -m unittest discover -s tests -v
~~~

## Authenticated approval workbench

The browser workbench displays the exact original file changes, test command and
snapshot identity, or draft-PR title/body/diff and source/test evidence. Credentials
are issued and revoked by a trusted host; web requests derive the owner from the
credential and cannot choose an owner ID. The token stays in page memory and is
cleared on logout or page exit.

This synthetic example provides Alice and Bob reviews backed by the real
persistent services, with execution explicitly disabled:

```bash
python -m pip install '.[web]'
python scripts/aetheros_approval_demo.py init --data-dir /tmp/aetheros-approval-demo
python scripts/aetheros_approval_demo.py serve --data-dir /tmp/aetheros-approval-demo --port 8765
```

Open `http://127.0.0.1:8765` and enter the credential from the owner-only
`alice.token` file named by initialization. Restart `serve` with the same directory
to read back the decisions. The demo requires loopback HTTP explicitly; a real
host must provide its admitted services and an HTTPS origin. Full setup,
credential handoff, API contracts and remaining deployment work are in
[Phase 1.5](docs/PHASE_1_5_AUTHENTICATED_APPROVALS.md).

## Durable capability admission

Use `DurableCapabilityRegistry` with the consuming service's Ledger connection
and a private manifest artifact store outside the editable workspace. The host
reviews and pins authority deliberately; a restarted process reads it without
issuing new grants. Workspace actions bind the original grant and pin generation,
and the atomic claim/permit/consume gates reject changed or revoked authority.
The owner-facing approval receipt remains readable after later revocation.

Revoke-before-consume prevents a new dispatch. Work already consumed is in
flight, and its result or UNKNOWN record must still be retained. This is
distinct from the workspace's write-boundary fencing. The durable registry
covers existing workspace/registry consumers; test and GitHub policies retain
their own separate service gates. Capability administration remains a trusted
host API, and the browser demo keeps its synthetic in-memory setup.
See [Phase 1.6 usage and verification](docs/PHASE_1_6_DURABLE_CAPABILITY_ADMISSION.md).

## Repository relationship

Hermes is pinned as a Git submodule at vendor/hermes; clone with --recurse-submodules. The submodule retains its upstream Git history and MIT license. AetherOS original files remain separately licensed. See UPSTREAM.md, docs/HERMES_INTEGRATION.md, and THIRD_PARTY_NOTICES.md.

## Phase implementation notes

- [Phase 1.2.1: governed Hermes registry dispatch](docs/PHASE_1_2_1_DISPATCH_IMPLEMENTATION.md)
- [Phase 1.2.2: reviewed workspace worker](docs/PHASE_1_2_2_WORKSPACE_WORKER.md)
- [Phase 1.2.3: initial workspace review persistence](docs/PHASE_1_2_3_WORKSPACE_REVIEW_RECOVERY.md)
- [Phase 1.2.4: transactional workspace review workflow](docs/PHASE_1_2_4_DURABLE_WORKSPACE_WORKFLOW.md)
- [Phase 1.2.5: worker ownership, fencing and reconciliation](docs/PHASE_1_2_5_WORKER_OWNERSHIP.md)
- [Phase 1.3: isolated test execution and exact-revision evidence](docs/PHASE_1_3_ISOLATED_TEST_EXECUTION.md)
- [Phase 1.4: governed GitHub draft-PR delivery](docs/PHASE_1_4_GITHUB_DELIVERY.md)
- [Phase 1.4.1: Issue-linked delivery and one-shot live acceptance](docs/PHASE_1_4_1_ISSUE_LINKED_DELIVERY.md)
- [Phase 1.5: authenticated approval workbench](docs/PHASE_1_5_AUTHENTICATED_APPROVALS.md)
- [Phase 1.6: durable capability admission and session pins](docs/PHASE_1_6_DURABLE_CAPABILITY_ADMISSION.md)
- [Phase 1.7a offline proposal admission](docs/PHASE_1_7A_MODEL_ADMISSION.md)
- [Phase 1.7b offline repair and independent evaluation](docs/PHASE_1_7B_OFFLINE_REPAIR.md)
- [Phase 1.8 batch evaluation and private split](docs/PHASE_1_8_BATCH_EVALUATION.md)
- [Phase 1.9 offline Issue workbench](docs/PHASE_1_9_OFFLINE_WORKBENCH.md)
- [Phase 1.10 cross-file retrieval and read-only Hermes MCP](docs/PHASE_1_10_RETRIEVAL_MCP.md)

## Cloud CI artifacts

Each CI run publishes Python distributions and compliance reports, including the declared runtime dependency manifest, environment license inventory, dependency audit, and CycloneDX SBOM. See [CI Artifacts](docs/CI_ARTIFACTS.md).

## Architecture and roadmap

- [Work handoff — verified development state and continuation instructions (2026-12-12)](docs/AETHEROS_WORK_HANDOFF_2026_12_12.md)
- [Architecture](docs/ARCHITECTURE.md)
- [Architecture decisions](docs/adr/)
- [Roadmap](ROADMAP.md)
- [2026-12 delivery plan: real proposals, evaluation and application](docs/DELIVERY_PLAN_2026_12.md)
- [Hermes maintenance and upgrade decision](docs/adr/0006-evidence-led-runtime-evolution.md)
- [Release gates](docs/RELEASE_GATES.md)
- [Phase 0 gates](docs/PHASE_0.md)
- [Security model](SECURITY.md)
