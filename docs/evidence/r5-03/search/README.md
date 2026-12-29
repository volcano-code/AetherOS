# R5-03.4　五个仓库的第二组独立验证

**表达式编辑与纠错通过 1/10，上一版模型选取或重写与纯规则各通过 0/10。** 唯一通过的修改由 Qwen3 8B 在首稿写出。新版有五道题在执行失败后继续尝试，没有通过纠错多修好一题。样本不足以断言模型能稳定优于规则。

[逐题记录](cases.md) · [补丁差异](../patches.md) · [交互页](../report.html) · [复算步骤](../replay.md) · [预登记协议](protocol.md)

## 比较条件

从本地 Git 历史选取十道真实修复，涉及 boltons、click、more-itertools、packaging 和 python-dotenv。七个修复提交同时修改了测试。研究者根据上游行为写出描述、调用适配器、40 个公开输入与 77 个保留输入，为每题另写一个只能满足公开输入的错误版本。父版、修复版和错误版在准入时均核验两次。

三组共用 BGE-M3 混合检索和原版公开探测。十题共探测 80 次，九题有函数重现问题。八题确认位置且命中登记目标，均有可编辑语句。另两题仍在分母里。原始判分记录的 `reproduced` 要求位置已经选定，因此 F10 的一次匹配需从探测明细单独统计。

| 策略 | 公开通过 | 保留通过 | 执行 / 编辑 | 编写执行 / 编写请求 | 实际请求 | token | 模型秒数 |
|---|---:|---:|---:|---:|---:|---:|---:|
| 表达式编辑与纠错 | 1 | 1 | 10/22 | 7/19 | 19 | 14,064 | 692.3 |
| 上一版模型选取或重写 | 0 | 0 | 8/24 | 7/23 | 24 | 17,761 | 852.5 |
| 纯规则 | 0 | 0 | 4/4 | — | 0 | 0 | 0 |

每题最多三次编辑，静态拒绝也消耗机会。新版的十次执行里有三次来自规则。纯规则仅三题有可用候选。两种带模型的策略共实际请求 43 次、31,825 token，累计模型耗时约 1,545 秒。各组之间未复用模型回复，首个公开通过的结果随即封存。比较涉及提示、候选来源与校验方式等多处差异。

## 逐题复盘

下表记录新版在十道题上的实际表现。函数标签和上游改动在判分后用于复盘。

| 题目及上游提交 | 执行 / 编辑 | 观察与需要验证的原因 |
|---|---:|---|
| [F01 · more-itertools](https://github.com/more-itertools/more-itertools/commit/1f0053e0d9663cb5a30061e4cbe9d4bade5b40e2) | 0/0 | 浮点滑窗在大值离开时损失精度。命中了若干滑窗函数，实际维护均值的内部函数未进前八。 |
| [F02 · packaging](https://github.com/pypa/packaging/commit/524b701c6e30fc4da9355117367273f591c6de72) | 1/3 | 非法版本应转换为文件名异常。修改分隔符计数破坏了有效输入，另一份草稿试图在表达式内直接使用 `raise`。需要在调用边界处理异常。 |
| [F03 · click](https://github.com/pallets/click/commit/43d1bcf2011cd6b8a8004550ab9d86f7a51c61f1) | 0/3 | 系统在 Windows 条件提前返回，解包流的循环没有执行。模型在条件中提前访问流类型，触发受保护操作限制，随后重复被拒。 |
| [F04 · boltons](https://github.com/mahmoud/boltons/commit/a13bfb16fbf4f53ae23fb20cdafb69547fae8a02) | 1/1 | 空样本做分位数索引会越界。模型保留概率检查，根据样本是否为空选择正常计算或实例缺省值。下方另列真实包复核。 |
| [F05 · python-dotenv](https://github.com/theskumar/python-dotenv/commit/26ff5b74c676dbed391eb535ad2a591ecf98d3c6) | 2/3 | 实例配置与同名形参可能不一致。两次执行都没有改变可见结果，最后重复已生成的语法树。复查发现适配器给实例设置了同名属性，父版类中没有对应的初始化。直接改读实例属性可能只在适配器上生效。 |
| [F06 · packaging](https://github.com/pypa/packaging/commit/37b023285c27bc51940f33e50c1ebf692acf92c5) | 1/3 | 输入里的平台版本与 ABI 版本不同。修改下游输出没有纠正读取哪个配置项的问题。另两轮遇到语法错误或名称未定义。 |
| [F07 · click](https://github.com/pallets/click/commit/6d64ca5d0eab6df9a66e1c732dc52d1b68a41ae4) | 2/3 | 路径工厂需要与字符串和字节转换分开处理。两次有效编辑都没有产生所需的路径对象。 |
| [F08 · more-itertools](https://github.com/more-itertools/more-itertools/commit/449dee231ef258f8c1793793410da7524d4bd757) | 0/3 | 不可哈希元素不能用集合去重。三次回复分别遇到截断、编译失败和无效修改。还需保持分组与重复元素的语义。 |
| [F09 · packaging](https://github.com/pypa/packaging/commit/c96bae148fd4cfc609a8b6894fce7b69220855ea) | 3/3 | 有标记而无数字时应按零处理。放宽分支后，缺省数字仍进入整数转换。修改条件时需要检查新路径的参数约束。 |
| [F10 · click](https://github.com/pallets/click/commit/ce3ddd22ac5463f2b9db38815a93c76b99c00f62) | 0/0 | 第一个函数重现全部公开结果，仍有四个同名位置未探测。现有证据无法消除歧义，系统停止，未发起模型请求。 |

## F04 在真实包中的表现

模型在 `Stats.get_quantile` 最后一次返回前判断 `self.data`。概率不合法时，仍由原分支抛出 `ValueError`。样本为空时直接返回 `self.default`。公开 4/4、保留 9/9，包括返回 0、`None` 和 `False` 的区别，以及非空样本的插值与非法概率。

**判分后**，[包级复核](../../../../scripts/aetheros_causal_package.py)用封存回复重建完整模块，核对文件和补丁摘要。随后在三个版本中各自导入真实的 `boltons.statsutils.Stats`，检查模块位置，直接调用方法。此处没有使用原来的简化调用适配器。两套测试分开收集、执行和记录。

| 检查 | 父版 | 模型补丁 | 上游修复版 |
|---|---:|---:|---:|
| 同一批 13 个输入，直接调用包的接口 | 6/13 | 13/13 | 13/13 |
| 原有 `tests/test_statsutils.py` | 1/1 | 1/1 | 1/1 |

[六份执行回执](package.json)说明这批输入上的结果可以在完整类上重现。该历史提交没有随修复变更的测试，原有测试也没有重现缺陷。因此正式的“保留与上游变更测试均通过”仍为 0/10。复用的 13 个输入没有新增独立样本。

## 揭晓后的开发复盘

[查看七个失败位置的诊断与完整包对照](followup.md)。额外规则恢复了三道题的公开行为，其中两道通过原保留输入。版本解析与文件名解析还各有一组五版对照，用来检查是否漏掉调用方或另一入口。这里的额外输入、诊断和修改均不计入本页成绩。

## 证据次序与限制

[先冻结代码及协议](https://github.com/volcano-code/AetherOS/commit/13edded51ea7ac9f5b55731cadb14859d0175626)，再[登记问题、顺序和答案摘要](https://github.com/volcano-code/AetherOS/commit/718e3f1ea13212f166a5b56ff77e92333ce04b2d)。推理目录只放父版所需代码与公开资料，先[封存十题](https://github.com/volcano-code/AetherOS/commit/c2ae30bee7cb0a2aa2c6f9b28096be4611579e78)，再[核对保留材料并评分](https://github.com/volcano-code/AetherOS/commit/145e4da985067bc2a1cc6af9895dd9ddd449509c)。

任务与[独立组 A](../holdout/README.md)和历史回归分开。问题由知道上游修复的人手工选择，部分调用环境经过简化，无法排除预训练重合。成绩只描述登记样本上的表现。另见[已知题开发试验](pilot/README.md)和[只读补丁预览](preview/README.md)。
