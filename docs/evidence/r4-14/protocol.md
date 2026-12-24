# R4-14 · 如何复核与离线复跑

## 范围

用 [12 个不同的历史修复](tasks.json) 检查给定 Python 函数后的自动编辑。选择前检查了此前 R4 证据中的完整提交号，这批父提交和修复提交均未命中。三个仓库以前已用过。G01、G02 来自 academic-research-skills，G03 来自 AutoResearchClaw，G04–G12 来自 ComfyUI。每个修复由同一 Git 仓库的第一父提交复现，使用本机对象，禁止按需联网获取。

维护评测的人查看过上游改动，按已知症状编写问题、输入、替身和一组适用于本批问题的规则。协议在第一次模型请求前冻结。独立性指候选决策不接触保留输入和对应的预期输出。规则开发与出题没有人员隔离，不能把这批结果当作未见缺陷上的泛化证明，也无法排除模型预训练见过上游代码。

- 只截取函数，移除外层缩进和装饰器。两版用同一个[驱动](../../../aetheros/history/fourteen_cases.py)执行，比较 JSON 观察值或异常类别。输入在每次执行时重建，使用只读、断网的固定 Docker 测试环境。
- G01 用假缓存记录调用，G02 比较触发标志和匹配项，G03 比较告警类别。G04–G12 使用对象、设备或张量替身，观察返回值、调用顺序、随机种子、切片、分块参数和采样阶数。没有访问外部服务，没有实际跑显卡内核、音视频生成或完整仓库回归。
- 每题按输入顺序取前两个行为差异和首个不变输入，剩余输入均为保留检查。36 条公开输入、97 条保留输入。每题至少有一条能区分历史两版的保留输入。用例来自同一代码驱动，改变参数的用例之间存在相关性。不能把用例数当作缺陷数。
- 例题说明、目标函数、操作符和模型配置见[冻结记录](plan.json)与[源码](../../../aetheros/history/fourteen.py)。记录包含可公开复核的历史两版观察结果。请求中只有问题、原始函数片段、热点语句、首个失败样例和可用谓词信息。模型进程不挂载题库或测试结果。

## 候选的产生与选择

1. 用公开输入运行父版本，记录函数内部的执行行、异常类型和返回事件。语句按 Ochiai 分数排序，分子是覆盖该语句的失败用例数，分母是失败用例总数与覆盖用例总数之积的平方根。相同用例反复执行同一语句只计一次。并列时先考虑异常与退出，最后按行号排序。行号相对截取的函数，从 1 开始。
2. 两组使用同一份文本、同一输出结构，各自生成一次单行替换，允许替换为多行。CPU 12 线程，4096 上下文，最多输出 96 token，关闭显式思考。每组独立加载模型，题目间不传对话。按 Qwen3 8B、DeepSeek-R1 32B 顺序运行，未随机交错，系统负载与缓存会影响延迟。
3. 模型提案先经编辑校验。另一路用[语法树规则](../../../aetheros/history/fourteen_search.py)生成边界偏移、条件化简、空集合处理、布尔返回、能力检测等变体，使用静态编译和受限模板。它们与模型自由编辑有不同的约束。只在断网临时副本中测试。不会把候选写回真实项目。
4. 每题每组最多执行四份不同候选。模型提案通过静态检查后先试，否则从规则候选开始。对比实际返回值、预期值和原版，记录新修复与新回归。排除已经尝试的等价语法树和相同位置、相同变换的假设。发生回归或零改善的位置降低优先级。模型不进行第二次推理，调整由搜索器根据反馈完成。
5. 有候选时至少比较两份，出现公开全过后停止扩展。仅在已执行且公开全过的候选中选择变更行数最少的一份，同分按尝试顺序。规则组使用相同预算和排序，关闭模型。公开失败计入分母。全部决策封存后，每组每题只对选中的一份候选判保留检查，失败后不再换候选。
6. 直接贡献按最终通过且选中来源为模型的题数统计。模型与规则可能独立得到同一改法，净增益另按与规则组逐题比较的新增与损失统计。执行反馈恢复只计模型补丁已经执行且失败、后续候选通过保留检查的题目。静态拒绝不算执行失败。

## 本地复核

下列命令从项目根目录运行。复算计数只需 Python 3.12 或 3.13 及项目代码。核实发布摘要不能替代第三方签名。

```bash
python -IB scripts/aetheros_fourteen.py recount
```

逐题复盘需要本机三个 Git 仓库的对象。参数顺序固定为 ComfyUI、AutoResearchClaw、academic-research-skills。复验还需要固定的测试镜像。它会重跑父版、修复版、公开轨迹、候选筛选和保留判题。不需要模型权重。

```bash
python -IB scripts/aetheros_fourteen.py explain --repos "$COMFY" "$CLAW" "$SKILLS" --task G01 --arm r32
python -IB scripts/aetheros_fourteen.py verify --repos "$COMFY" "$CLAW" "$SKILLS"
```

重新推理时需要本机已固定的 Ollama 二进制、CPU 库、镜像与两套基准权重。新目录必须尚不存在。下列命令不会下载权重。第一次输出的 seal 绑定该轮计划、模型决策与规则对照。第二次核对 seal 后再判题。旧题复跑只用于验证。

```bash
python -IB scripts/aetheros_fourteen.py preflight
python -IB scripts/aetheros_fourteen.py repeat --repos "$COMFY" "$CLAW" "$SKILLS" --output "$NEW"
python -IB scripts/aetheros_fourteen.py grade --repos "$COMFY" "$CLAW" "$SKILLS" --output "$NEW" --seal "$SEAL"
```

## 可选编程专用模型

用 `--coder` 添加第三组。只接受本地 Ollama 布局的 `qwen2.5-coder` 或 `qwen3-coder` 标签和清单文件的 64 位小写 SHA256。模型目录下应有 manifests 和 blobs。预检检查清单、层文件与大小，载入时在断网进程内重新核验权重层摘要。需要与现有运行时、结构化输出、关闭思考和 30 GiB 内存限制兼容。未安装相应权重时停止，不回退到其他模型。实际兼容性仍待验证。

```bash
python -IB scripts/aetheros_fourteen.py preflight --coder "$TAG" "$PIN" --model-root "$LOCAL_MODELS"
python -IB scripts/aetheros_fourteen.py repeat --repos "$COMFY" "$CLAW" "$SKILLS" --output "$NEW" \
  --coder "$TAG" "$PIN" --model-root "$LOCAL_MODELS"
```

## 在自己的 Git 项目中试用

仅支持已审查、可独立执行的顶层同步函数，输入为 JSON 位置参数，结果为 JSON 值。默认从关键词检索的前五个匹配项中选首个受支持函数。可用 `--symbol` 在其中指定。样例必须至少有一条通过和一条失败。报告包含输入、测试结果、代码差异和调用回执，请保存在私有目录。

例如，若 `order_levels(levels)` 原先直接返回 `max(levels)`，将以下内容存为示例文件。

```json
[
  {"args":[[]],"expected":null},
  {"args":[[3,2,1]],"expected":3},
  {"args":[[-4]],"expected":-4}
]
```

```bash
python -IB scripts/aetheros_local_search.py --repo "$REPO" \
  --issue "order_levels must return None on empty levels" \
  --examples "$EXAMPLES" --output "$REPORT" --model grammar
```

可选 `--model q8`、`--model r32`，或将模型参数换成 `--coder "$TAG" "$PIN" --model-root "$LOCAL_MODELS"`。输出路径需为新文件。只读 MCP 提供代码证据，公开样例在隔离容器内运行，输出差异前再检查完整模块。状态 `needs_review` 表示等待审阅，尚未运行用户项目的完整测试。此入口不自动提交、应用或发布用户补丁。
