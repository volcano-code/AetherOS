# R4-16 · 生成模型在相同定位结果上多修复了几题？

2026-12-24。**Qwen3 8B 加规则通过 2/6，规则生成通过 0/6，观察到净增益 33.33 个百分点。** 两题均为模型直接生成，规则独胜 0 题，双方失败 4 题。6 个目标函数都定位正确。样本覆盖 2 个仓库，其中 5 题来自 ComfyUI。

**比较的关键限制**是本轮 6 个函数都没有匹配现有变异规则，规则组生成了 0 个候选。两组共享静态检索、神经重排和公开定位。实验证明模型在这批规则未覆盖的缺陷上补上了两个修复。更完整的规则库能否达到同样结果仍需验证。样本小且人工筛选，不能外推到整仓修复率，也不能与 R4-15 不同题目的 0/6 直接比较。

## 证据链

- [协议](protocol.md)与策略在 `1284cbb` 冻结，然后从本机公开 Git 历史中选择未在 R4-13 至 15 计分的新提交和新函数。出题者看过历史差异，根据症状编写英文 Issue 和隔离适配器。模型与检索器不知道目标路径、标注行、标准补丁和保留样例。适配器由宿主选择，用于调用探测函数。没有第三方双盲或预训练去污染保证。
- [题单](tasks.json)与[父版、修复版行为及分割](plan.json)在 `bc9c790` 锁定。64 个不同题内输入，18 个公开，46 个保留。每题至少三个输入能区分两版。早期仓库的语法警告来自原始文件，未改写上游源码。
- [两组原始回执](frozen.json)在 `b6addef` 封存。全批仅运行一次，所有逐题文件一致，模型正常退出并清理。先重放检索、工具、生成和公开执行，再独立检查目标身份与隐藏输出。[主报告](report.json)在 `c92ec74` 记录。未产出合格补丁的题直接计失败，只有两份进入隐藏判题。
- 生成模型 16 次请求，6,044 token，请求耗时合计 429.106 秒。BGE-M3 编码合计 75.614 秒。包含共享主机上的负载影响，排除单独的部署检查、合成联调和事后分析。没有付费 API 调用。

| 题目与上游记录 | 模型组判定 | 复盘 |
| --- | --- | --- |
| C01 [AutoResearchClaw · JSON 返回类型](https://github.com/aiming-lab/AutoResearchClaw/commit/a9b38d7207ed4c18a97a22e07cb54471e386097c) | 失败 | 三个解析出口需要协同，两次输出均超过 96 token。 |
| C02 [ComfyUI · Flux 可选输入](https://github.com/Comfy-Org/ComfyUI/commit/3a56201da58c24d7b8048b200ef01e285b5f2b8a) | 通过 7/7 保留样例 | 检查 KeyError 上下文，用字典安全读取缺失字段，保留零值等有效输入。 |
| C03 [ComfyUI · 版本前缀](https://github.com/Comfy-Org/ComfyUI/commit/e1630391d6d190c3dd9ef4609f0c84af72be54af) | 通过 7/7 保留样例 | 比较执行路径，为版本正则增加可选的 v，保持捕获组顺序。 |
| C04 [ComfyUI · 空扩展名筛选](https://github.com/Comfy-Org/ComfyUI/commit/8d04978298d8bb2bcb969608a994fe4ef39be3ee) | 失败 | 既有策略保护整个 lambda，修改被拒。再次提交等价语法树，未执行。 |
| C05 [ComfyUI · 缓存列表别名](https://github.com/Comfy-Org/ComfyUI/commit/d200fa131420a8871633b7321664db419aab2712) | 失败 | 首次截断，第二次没有产生有效变更。缓存由可变列表替身模拟。 |
| C06 [ComfyUI · 未知目录](https://github.com/Comfy-Org/ComfyUI/commit/2260802d90c41f1475a7bf2960aa018dc25f1001) | 失败 | 两次改动均破坏分支结构，无法编译。文件存在性由内存规则模拟。 |

## 单独的事后分析

C04 的首次原始回复保留原成员判断，增加对空集合的判断。主实验结束后，[独立检查脚本](../../../scripts/aetheros_predicate_review.py)仅允许对原 filter 谓词增加同一参数的空值分支，移除该分支后的语法树必须与原函数一致。复用原始回复，无新增推理。[复核结果](predicate-review.json)为 3/3 公开和 7/7 保留样例。这个结论来自已知失败题，未开启工作台自动放行，主实验仍计失败。

## 工作台和本地模型

[配置与复现](workbench.md) · [离线加载回执](readiness.json) · [合成联调记录](invoice.json)

本机无编程专用权重。仅使用已有 Qwen3 8B，未下载或调用任何云端模型。已实现对已有 Qwen2.5-Coder、Qwen3-Coder 的清单绑定、只读加载、结构化就绪检查和工作台注册，专用权重实测待补。双文件合成发票任务中，真实模型先只修复调用方，收到错误结果后联动修改两个函数。3 轮 722 token，4 次 MCP 操作，脚本批准后两个断网副本的测试由 0/2 到 2/2。只证明这条链路可执行，未计入开源样本。两道盲测成功题均是单函数修复。

![使用真实合成联调回执重放订单和费用两个文件的改动](workbench.png)

## 离线复验

从源码根目录运行。check 只验文件摘要与汇总。replay 需要有题单对应 Git 对象的 ComfyUI 和 AutoResearchClaw 本地根目录，重建决策与回执。verify 另需本机固定镜像和 BGE-M3，会在断网容器重新执行两版控制、编码、探测、候选和判题。只对信任来源执行。上述模式均不重新请求生成模型。reproduce 需固定 Qwen3 8B 和只读 MCP，使用新的 --output 路径。

```bash
python -IB scripts/aetheros_sixteen.py check
python -IB scripts/aetheros_sixteen.py replay "$COMFY" "$CLAW"
python -IB scripts/aetheros_sixteen.py verify "$COMFY" "$CLAW"
python -IB scripts/aetheros_predicate_review.py "$COMFY" "$CLAW"
python -B -m unittest discover -s tests -p test_sixteen.py
```
