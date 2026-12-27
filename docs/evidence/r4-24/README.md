# R4-24　冻结一条主策略，单列尚未取得的模型证据

## 部署与结论

- 实际就绪的生成基线为 `qwen3:8b-q4_K_M`。本机 Ollama 0.13.4 的无网容器完成固定加法检查，37 个输入 token，11 个输出 token。容器已退出并清理。再次从本地逐字节计算清单和全部五个对象的 SHA-256，包括配置、GGUF 权重、模板、许可与参数，共 5,225,388,164 字节。见 [脱敏就绪证据](readiness.json)。
- 实测时物理内存 60.43 GiB，可用 44.43 GiB，容器上限 30 GiB。权重所在文件系统空余 11.05 GiB，工作树所在文件系统空余 6.35 GiB。这是一次环境读数。
- 6 个已登记标签中没有受支持的 Qwen2.5-Coder 或 Qwen3-Coder。**24B 未测**。没有使用其他模型替代，也没有下载权重。Coder 的成绩为缺失值。未将视觉模型、其他聊天模型或对照流程测试计为专用编程模型实测。
- [冻结决定](decision.json) 选 C 作为后续唯一主策略。开发集先比独立通过数，再比较丢失的既有成功数、总 token 和推理耗时。策略、模型、输入池、工具、代码和预算在生成前固定。主策略冻结提交为 `2ef9f12`。

## 同一组已公开的 12 题

下表数据来自 [R4-22 独立判题](../r4-22/report.json)。沿用这一次试验进行选择，未把它算成一次新增复现。所有尝试都计入分母。

| 策略 | 独立通过 | 模型 / 规则来源 | 模型请求 | 已执行编辑 / 编辑请求 | 总 token | 模型累计秒 |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| A 词法与规则 | 1/12 | 0 / 1 | 0 | — | 0 | — |
| B 混合检索与相同规则 | 1/12 | 0 / 1 | 0 | — | 0 | — |
| 原有语句策略 | 3/12 | 2 / 1 | 40 | 6/29 | 35,080 | 1,002.945 |
| 受限表达式编辑 | 5/12 | 5 / 0 | 34 | 11/23 | 13,547 | 208.946 |
| C 增加执行反馈与替代方案 | 10/12 | 10 / 0 | 29 | 14/18 | 11,579 | 212.798 |

C 保留了之前通过的 5 题。相对 B，双方通过 1 题，仅 C 通过 9 题，仅 B 通过 0 题，双方失败 2 题。4 次模型纠错成功均使用受限字段。模型来源包含模型在允许选项内做出选择的情形，不能等同于任意长补丁的生成能力。

独立测试、检索和人工等待不在模型累计耗时内。表达式策略和 C 相比，后者请求和 token 更少，累计推理耗时多 3.852 秒。环境负载会影响计时。不同模型的分词器与吞吐量可能不同，后续若有实际配对，需分开看时间和各自报告的 token。

## 预算与核验

每题每组 1 次机会，最多 8 处探测、6 个候选执行。模型有 1 次诊断和最多 3 次编辑，每次输出上限 384 token。温度 0，种子 42，上下文 4,096，纯 CPU。规则回退计入候选总量。每个模型每个分片 12 题，最多 48 个请求。追踪到公开通过即封存。受控实验和用户入口的独立验收分开。

```bash
python scripts/aetheros_model_gate.py verify
python scripts/aetheros_study_grade.py verify
```

这些命令检验已记录的证据。要在自己的机器重新确认权重，先只读列出本机内容，再给出已安装的标签和精确清单摘要。输出使用新的私有目录。下例变量均由本机操作者设置。

```bash
python scripts/aetheros_deploy_local.py
python scripts/aetheros_deploy_local.py --model qwen3:8b-q4_K_M \
  --manifest-sha256 500a1f067a9f782620b40bee6f7b0c89e17ae61f686b92c24933e4ca4b2b8b41 \
  --output "$PRIVATE/q8.json"
python scripts/aetheros_model_gate.py capture --ready "$PRIVATE/q8.json" --evidence "$PRIVATE/audit"
```

## 可选的未来双模型实测

仅在本机已有获授权的专用模型时，用相同部署工具为它创建独立就绪回执。使用已公开的 12 道开发任务，另开目录。初始输入、规则观察、位置、工具链、上下文和执行预算必须一致。两个模型可依据各自的编辑和反馈选择后续动作。所有生成和封存完成后才允许进入判题。

```bash
roots=("$CLIP" "$ACADEMIC_RESEARCH_SKILLS" "$AUTORESEARCHCLAW" "$COMFYUI")
python scripts/aetheros_model_pair.py run --folder "$PRIVATE/pair" \
  --roots "${roots[@]}" --q8-ready "$PRIVATE/q8.json" --coder-ready "$PRIVATE/coder.json"
python scripts/aetheros_model_pair.py grade --folder "$PRIVATE/pair" --roots "${roots[@]}"
python scripts/aetheros_model_pair.py verify --folder "$PRIVATE/pair" --roots "${roots[@]}"
```

双模型工具的本轮验证范围包括本机回执拒绝错配、单次请求账本、公开轨迹与模型响应回放、条件变化拒绝和四种配对结果的夹具测试。没有 Coder 运行回执，不能声称已完成两侧真实执行。后补该比较不得把已揭晓的 F 组继续称为新盲测。
