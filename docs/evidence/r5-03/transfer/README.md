# R5-03.5.2　追加诊断在新缺陷上的效果

**独立组 C 通过 0/10。** 带模型的完整策略命中六题，三题执行过补丁，一题减少了失败输入，没有题通过全部公开输入。追加的六次模型编辑有两次成功执行。纯规则也没有通过。两条路径都没有满足临时分支探测的条件，本组不能据此判断分支探测本身是否有效。

[预登记协议](protocol.md) · [逐题日志](cases.md) · [交互页](../report.html) · [复算方法](../replay.md)

[揭晓后的复核](review/README.md)在沿用这批记录的条件下找到了三份能通过保留检查的修复。该结果不回填独立评测。

## 怎样避免用结果选择补丁

| Git 记录 | 这时确定了什么 |
|---|---|
| [冻结策略](https://github.com/volcano-code/AetherOS/commit/0deedb1de1590d3e224838c8008bb37f2c508772) | 确定检索范围、模型、五条路径、允许的追加动作和停止条件 |
| [登记题目](https://github.com/volcano-code/AetherOS/commit/f2566bd19764cf5e68f7c82cb8f90f0d03838660) | 确定十个公开问题、轮换顺序和保留材料的摘要 |
| [封存所有作答](https://github.com/volcano-code/AetherOS/commit/c3ba20301e00423862703257675d0bbba208cefd) | 恢复每条路径的定位、模型回复、拒绝、执行和停止记录 |
| [独立判分](https://github.com/volcano-code/AetherOS/commit/a72dd375e68e9123a4f397cf3a62c88e232a794a) | 公开保留材料，复核所有位置和提交状态 |

本组从四个仓库选题，四题来自 boltons，四题来自 packaging，另两题来自 click 和 more-itertools。六个修复提交同时修改了测试。登记前有一道候选的函数默认值依赖无法在提取环境还原的模块常量，未纳入。登记后没有更换题目或重试。

40 个公开输入和 72 个保留输入分别在父版、修复版和故意遗漏边界的错误实现上两次核验。推理使用父版源码、问题描述和公开调用。未提供上游修改、保留输入和负对照。题目由知道上游修改的研究者编写，调用适配器简化了部分依赖。与前几组相比，题目和变更类型也有所不同。

## 结果与成本

| 策略 | 正确定位 | 至少执行一次 | 执行 / 编辑 | 模型编写执行 / 编写 | 公开全过 | 保留全过 | 本路径请求 | token | 模型秒数 |
|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| 模型与追加诊断 | 6 | 3 | 7/24 | 5/22 | 0 | 0 | 22 | 21,220 | 699.6 |
| 模型原三轮 | 6 | 3 | 5/18 | 3/16 | 0 | 0 | 16 | 15,688 | 522.1 |
| 纯规则与追加诊断 | 6 | 2 | 6/6 | — | 0 | 0 | 0 | 0 | 0 |
| 纯规则原三轮 | 6 | 2 | 6/6 | — | 0 | 0 | 0 | 0 | 0 |
| 模型选取或重写 | 6 | 2 | 4/18 | 0/14 | 0 | 0 | 18 | 16,953 | 617.7 |

每行分母均为十题。检索共享 80 次父版探测。追加路径各自继承前三轮，复用的 16 次模型请求只计一次。实际调用本地 Qwen3 8B 共 **40 次、38,173 token、1,317.3 秒**，其中追加 6 次、5,532 token、177.5 秒。耗时仅统计模型请求。上游测试要求先有正式提交，本组没有提交，不能解释为十份补丁都在上游测试中失败。

## 失败发生在哪里

以下为完整模型路径。每个编号的链接指向对应的上游修复，供判分后的人工对照。

| 题目 | 执行 / 编辑 | 直接观察与待查原因 |
|---|---:|---|
| [F01 · boltons](https://github.com/mahmoud/boltons/commit/2adfa2778d6451dc4ce7f7e7544db2c56b516dd0) | 2/4 | 初稿把裁剪比例上限改为 0.5，修好两个输入。恰好为 0.5 时仍被允许，后续两次重复了相同效果或语法。 |
| [F02 · packaging](https://github.com/pypa/packaging/commit/ddf54e1c7eed60406de14615556650633e84799c) | 0/4 | URL 后消费空白时没有再次检查结束标记。模型反复改写较早的 URL 读取，未产生可执行的新修改。 |
| [F03 · click](https://github.com/pallets/click/commit/be2c42b570cf702cb33f2cc4e26e8e69fba5ad9e) | 0/0 | 八次定位探测没有覆盖 `make_str`。编码缺省时的转换发生在检索候选之外。 |
| [F04 · boltons](https://github.com/mahmoud/boltons/commit/b96b5313855f65ca3c9d0436f15d7cda258bbb4a) | 2/4 | 分块长度进入切片时记录到 `float`。异常出现在使用长度的位置，真正值得检查的是此前对整数的除法。 |
| [F05 · packaging](https://github.com/pypa/packaging/commit/c5f1db976c89074e5f18f15b04cfa21132161a73) | 0/0 | 检索集中在版本比较和过滤函数，遗漏使用这些函数的环境标记入口 `_eval_op`。 |
| [F06 · more-itertools](https://github.com/more-itertools/more-itertools/commit/51e201a6699da1191987c63874031e52aa631d5c) | 0/4 | 三次编写都尝试修改受保护的调用，最后一次重复先前的拒绝。极小数相减时的精度丢失仍然存在。 |
| [F07 · boltons](https://github.com/mahmoud/boltons/commit/6505c6b5565275d484e0e3907a471944441f0c57) | 0/0 | 目标方法重现了四个公开输入。三个同名方法未探测，系统按协议保留歧义。 |
| [F08 · packaging](https://github.com/pypa/packaging/commit/34ec49f0b75990bae4db75769b49508bf8791513) | 0/4 | 模型首稿在构造版本对象前区分字符串和已解析对象。校验器认为异常处理后的局部变量可能未赋值，候选没有运行。 |
| [F09 · boltons](https://github.com/mahmoud/boltons/commit/4a446fae0289e466449f5a996b49d8b5439d4433) | 0/0 | 差集和对称差集两个方法都重现公开结果。仅凭现有调用无法唯一确认目标。 |
| [F10 · packaging](https://github.com/pypa/packaging/commit/27c7d9b0523f11735ba5b51b134237fb99c7cb3b) | 3/4 | 修改平台列表没有减少失败，修改版本长度条件又破坏了正常输入。稳定 ABI 的产出条件仍未修好。 |

[公开任务](public.json) · [封存回执](frozen.json) · [准入与保留材料](controls.json) · [判分](report.json) · [上游核验](native.json)
