# 24 道新题逐题复盘

[逐轮对照和实际反例](report.html) · [判题结果](blind/report.json) · [上游回归结果](blind/native.json) · [上游许可](../r4-25/LICENSES.md)

两版共用同一定位。执行数按收到所有公开输入观测的请求计算。下表中的独立判题与上游测试为 R5-02.1 的结果。R5-01 在 F05 通过公开输入，未通过保留输入，其余题目无提交。每行链接均对应该任务的真实修复提交。

| 任务及上游提交 | 目标函数 | 旧版执行 / 请求 | 新版执行 / 请求 | 独立判题 | 上游测试 | 新版行为 |
| --- | --- | ---: | ---: | --- | --- | --- |
| [F01 · e6ce1b0f](https://github.com/more-itertools/more-itertools/commit/e6ce1b0f65a57c459fc5004ad84158447b65b0ac) | more-itertools · `peekable._get_slice` | 0/3 | 2/3 | 末轮拦截 | 无提交 | 两次在切片起止值小于零时直接返回 0，错误输出相同，未解决迭代器消费范围。 |
| [F02 · f898d8f8](https://github.com/mahmoud/boltons/commit/f898d8f81aa85a3a7c3b187b5d45b329bc471a72) | boltons · `get_all_subclasses` | 0/3 | 0/3 | 末轮拦截 | 无提交 | 持续改写抛错语句，引用未绑定的局部变量。再次提交相同提案时被拦截。 |
| [F03 · 0d01686f](https://github.com/pallets/click/commit/0d01686fe6be5c335f50098a06b7e847a2753452) | click · `EchoingStdin._echo` | 0/3 | 1/3 | 公开未过 | 无提交 | 提前返回修复了三组重复回显输入，也关掉了正常回显。稳定例失败。 |
| [F04 · cf2cdf09](https://github.com/pypa/packaging/commit/cf2cdf099375f7e208168cd2d8880699aeef0583) | packaging · `_is_threaded_cpython` | 0/3 | 2/3 | 末轮拦截 | 无提交 | 两个提案在公开输入上的输出都和原版相同，没有识别后续 ABI 中的自由线程标志。 |
| [F05 · 4e79787a](https://github.com/pypa/packaging/commit/4e79787a31c99348649bb0dafee2a5078d3595be) | packaging · `generic_tags` | 1/1 | 1/1 | 保留未过 | 缺少依赖 | 两版都通过了显式空平台列表的样例。新版把未指定平台也当成了空列表，两个保留输入失败。 |
| [F06 · 11a662df](https://github.com/pallets/click/commit/11a662df615c302e50a5d387df0803cbe2398d43) | click · `_length_hint` | 0/3 | 0/3 | 末轮拦截 | 无提交 | 首轮替换控制头不合规。其余候选涉及新增调用、受保护操作或未绑定名称，均未执行。 |
| [F07 · 8177b933](https://github.com/mahmoud/boltons/commit/8177b933b418d91c7280909690f45589fbe004d2) | boltons · `OrderedMultiDict.addlist` | 无请求 | 无请求 | 未定位 | 无提交 | 检索到的入口没有复现空列表产生多余键的行为，未发起模型请求。 |
| [F08 · d992be0d](https://github.com/more-itertools/more-itertools/commit/d992be0de9383ddcaae3a24866a2d96b52132b07) | more-itertools · `_windowed_running_max` | 0/3 | 2/3 | 公开未过 | 无提交 | 修改窗口淘汰条件，两次都破坏了正常输入，仍未解决相等元素的先后顺序。 |
| [F09 · 3fe7b949](https://github.com/mahmoud/boltons/commit/3fe7b949a2307002c3e4dbecb858372f77f6bb78) | boltons · `BarrelList.del_slice` | 0/3 | 2/3 | 公开未过 | 无提交 | 更换异常文案没有改变输出。把起始下标替换为结束下标后出现新异常。 |
| [F10 · 1b00eeff](https://github.com/pypa/packaging/commit/1b00eeffc6bec070c10e7e6ecf03c03f9789eed2) | packaging · `_get_payload` | 0/3 | 0/1 | 执行未确认 | 无提交 | 尝试允许断言接受列表，未拿到完整轨迹，按协议立即停止。没有证据确认具体中断原因。 |
| [F11 · 06f31819](https://github.com/more-itertools/more-itertools/commit/06f31819121eb0620d3165fda73a44cbf71b140d) | more-itertools · `nth_combination_with_replacement` | 1/3 | 3/3 | 公开未过 | 无提交 | 最后一轮修复了三个差异中的两个，剩余输入仍有异常。 |
| [F12 · c2933658](https://github.com/pallets/click/commit/c2933658a64464bbb518eb723c239c1ab6196aa2) | click · `pass_obj` | 0/3 | 2/3 | 末轮拦截 | 无提交 | 改动装饰器的返回包装，没有修正传给回调的参数。两次执行输出均未改变。 |
| [F13 · bb7b2df4](https://github.com/pallets/click/commit/bb7b2df4d67bcd02a044d21c5ee3c7acb51f5d88) | click · `Option.get_help_record` | 1/3 | 2/3 | 公开未过 | 无提交 | 改变帮助文本返回分支，两次都破坏了原来的正常例。 |
| [F14 · adeda34b](https://github.com/more-itertools/more-itertools/commit/adeda34bd11ff636f5f19238cf422a73e1455483) | more-itertools · `exactly_n` | 0/3 | 2/2 | 通过 | 通过 | 第一轮在切片之后才检查负数，异常仍会发生。第二轮改用短路求值，先检查计数，独立和上游检查均通过。 |
| [F15 · 0a85b41e](https://github.com/pypa/packaging/commit/0a85b41e24c9b55b83f05ae696d73e8294a5b094) | packaging · `_format_marker` | 0/3 | 2/3 | 公开未过 | 无提交 | 更改递归调用参数没有改善公开结果。随后改外层括号条件，引入了回归。 |
| [F16 · 73e22c90](https://github.com/mahmoud/boltons/commit/73e22c90de25aaae3e6aed57f7438ffe57349339) | boltons · `Stats._calc_pearson_type` | 1/3 | 2/2 | 通过 | 通过 | 首轮给分母设下限，分类依旧错误。随后针对零分母提前返回，独立和上游检查均通过。 |
| [F17 · ae37eb38](https://github.com/more-itertools/more-itertools/commit/ae37eb38a1d3958d764ff3ec43107116dfe29135) | more-itertools · `_sample_counted` | 0/3 | 0/3 | 末轮拦截 | 无提交 | 原样复制、回复格式错误、修改受保护的调用，三轮都没有产生可执行编辑。 |
| [F18 · 7c138a65](https://github.com/pallets/click/commit/7c138a659ecf4501c86938c482c75fe851cd570c) | click · `get_completion_script` | 0/3 | 2/3 | 公开未过 | 无提交 | 最后一轮修好两个名称，仍未覆盖全部需要处理的标点。 |
| [F19 · 4fd19ce0](https://github.com/pallets/click/commit/4fd19ce097576072020084a61b6172bfb9b07f26) | click · `OptionParser._process_args_for_options` | 0/3 | 2/3 | 公开未过 | 无提交 | 改变读取参数的方法引入异常。改成只读队首后，输出与原版一致。 |
| [F20 · c5b253b2](https://github.com/pypa/packaging/commit/c5b253b24ba5d4c242a73ff19b02ef0833ba5859) | packaging · `parse_tag` | 0/3 | 1/3 | 末轮拦截 | 无提交 | 检查分隔符数量没有识别压缩标签里的空成员。后两轮未能执行。 |
| [F21 · 6da1c50d](https://github.com/pypa/packaging/commit/6da1c50d1354284da3b1cfe3ba6cf495162421ee) | packaging · `Requirement._iter_parts` | 0/3 | 1/1 | 通过 | 通过 | 在直接引用的分隔符前补上空格。首轮通过公开、独立以及上游的 48 个参数化样例。 |
| [F22 · f3b90dbd](https://github.com/mahmoud/boltons/commit/f3b90dbdc8ed04b66166343a3c18fd7aaeb2c272) | boltons · `_norm_args_notimplemented` | 无请求 | 无请求 | 未定位 | 无提交 | 候选入口均未确认能复现操作数归一化和反向运算的行为，未发起模型请求。 |
| [F23 · 14208cf6](https://github.com/mahmoud/boltons/commit/14208cf6e3d5a125b5554394d8a695c2921fd2f8) | boltons · `FunctionBuilder.remove_arg` | 0/3 | 1/3 | 末轮拦截 | 无提交 | 只改实参名的读取，仍然没有删除仅限关键字的参数。 |
| [F24 · 82080967](https://github.com/more-itertools/more-itertools/commit/82080967e4eaf89c448fc033cdb9fdc0ee9bdd2f) | more-itertools · `zip_broadcast` | 0/3 | 2/2 | 保留未过 | 通过 | 第二轮修正了上游空输入样例。三个仅传标量的保留例却反复产出相同元组，独立判题拦下。 |
