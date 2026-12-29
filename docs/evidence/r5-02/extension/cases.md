# 补充盲测逐题复盘

[独立计分](report.json) · [变更测试](native.json) · [逐轮对照](../report.html) · [补充组登记](protocol.md)

本页的编号仅指补充组。新增提示列列出 R5-02.2 启用提示调整的轮次。两组都重新向本地模型请求回复。独立通过要求入口正确，且公开样例与保留样例全部通过。上游测试只核对修复提交中变更的测试，结果另列。“均未通过”包括无提案、缺少依赖、无效回执和测试失败，具体状态见[原始记录](native.json)。

| 任务与提交 | 仓库与函数 | R5-02.1 执行 / 请求 | R5-02.2 执行 / 请求 | 新增提示 | 独立通过 | 上游通过 | 观察 |
| --- | --- | ---: | ---: | --- | --- | --- | --- |
| [F01 · 2b8d5cdd](https://github.com/more-itertools/more-itertools/commit/2b8d5cddce4ea01f88a973551cd50479cf5fa45f) | more-itertools · `bucket._get_values` | 0/3 | 0/3 | 1、2、3 | 均未通过 | 均未通过 | 两版都没消除读取缺失键时的写入。新版两轮原样返回，最后一轮引用尚未赋值的局部变量。 |
| [F02 · 458b0ae5](https://github.com/pypa/packaging/commit/458b0ae53e5a4261df851657d147e590b4546eb2) | packaging · `_Validator._invalid_metadata` | 3/3 | 3/3 | 2、3 | 均未通过 | 均未通过 | 两版都再次格式化已经拼好的消息。更换字段值无法保留用户数据中的字面花括号。 |
| [F03 · 2ecf547b](https://github.com/mahmoud/boltons/commit/2ecf547be07e4458fa6b22129d208402392317c9) | boltons · `ExceptionCauseMixin._get_trace_str` | 3/3 | 3/3 | 无 | 均未通过 | 均未通过 | 把缺失的堆栈替换为空列表，仍未返回约定的空字符串。三次执行的公开结果都与原版一致。 |
| [F04 · ecb99836](https://github.com/pallets/click/commit/ecb99836a44367bad62960045d586e31e4a95766) | click · `_make_cached_stream_func` | 0/3 | 0/3 | 无 | 均未通过 | 均未通过 | 原样返回或重复被拒的改法。没有生成在流缺失时跳过包装器的有效改动。 |
| [F05 · 82ca37d9](https://github.com/pypa/packaging/commit/82ca37d936dfcfa4d64f57d52d0a24ccfbf1be61) | packaging · `sys_tags` | 1/1 | 2/3 | 1、2、3 | 仅原版通过 | 均未通过 | 旧版首轮把 warn 传给 generic_tags，全部独立输入通过。新版先重复原句，随后改解释器分支，破坏已有行为。完整测试文件缺少依赖。 |
| [F06 · 7847d432](https://github.com/more-itertools/more-itertools/commit/7847d4324a581da8d0919734a8e50b2a6573b780) | more-itertools · `value_chain` | 无请求 | 无请求 | 无 | 均未通过 | 均未通过 | 未确认可以复现迭代中途异常被吞掉的入口，两版均未向模型请求编辑。 |
| [F07 · 25a88794](https://github.com/pallets/click/commit/25a88794c10bb35e62802171af6346f9791da0f7) | click · `Parameter.type_cast_value` | 3/3 | 3/3 | 2、3 | 均未通过 | 均未通过 | 改了传给转换器的默认值，未区分固定个数参数的缺省和可重复参数的空序列。 |
| [F08 · f1034b07](https://github.com/mahmoud/boltons/commit/f1034b07ddf71f4d9285134a47a4ade16fe40789) | boltons · `JSONLIterator._align_to_newline` | 0/3 | 0/3 | 3 | 均未通过 | 均未通过 | 首轮编译失败，后两轮包含原句和被拒的编辑。没有可执行的文件尾停止条件。 |
| [F09 · d9adeb4e](https://github.com/more-itertools/more-itertools/commit/d9adeb4e3142c78dc18ab00bdd397a57fbcb1874) | more-itertools · `nth_combination` | 1/1 | 1/1 | 无 | 均未通过 | 均未通过 | 直接抛出 IndexError 通过了公开例。负数大小也走到该分支，应保留 ValueError，保留输入和上游测试均失败。 |
| [F10 · e7331924](https://github.com/more-itertools/more-itertools/commit/e733192454b73bbea8645e4dcbee95b13eba714c) | more-itertools · `is_sorted` | 2/3 | 3/3 | 2、3 | 均未通过 | 均未通过 | 仅切换比较符仍会触发类型异常。新版随后用对象身份排除并列，无法代替基于小于关系的排序判断。 |
| [F11 · 349abfad](https://github.com/pypa/packaging/commit/349abfad0688f42eb835ed8a10380d6cbf6940e7) | packaging · `DependencyGroupResolver._parse_group` | 3/3 | 3/3 | 1、2、3 | 均未通过 | 均未通过 | 新版围绕组名加检查，三轮公开行为不变。错误条目仍可能被记为已解析，重复查询问题未消除。 |
| [F12 · db961430](https://github.com/pallets/click/commit/db961430e23f2879b8da6ccbb6824947ca878d5a) | click · `Parameter.resolve_envvar_value` | 无请求 | 无请求 | 无 | 均未通过 | 均未通过 | 未确认处理空环境变量的入口，无法检验保留非空值和默认值的逻辑。两版均未编辑。 |
| [F13 · ae21ed2a](https://github.com/mahmoud/boltons/commit/ae21ed2a78064ca1090db069e3f755aa1853b885) | boltons · `ParsedException.from_string` | 1/3 | 3/3 | 1、2、3 | 均未通过 | 均未通过 | 旧版试图补齐缺失的行，新版转向输入解码。两者都未正确处理缺少源码行时连续出现的堆栈帧。 |
| [F14 · a716c52b](https://github.com/pypa/packaging/commit/a716c52b5f3ca9b4a512f538b80ced8ee01b2775) | packaging · `_Validator._process_dynamic` | 3/3 | 3/3 | 2、3 | 均未通过 | 均未通过 | 两版都调整字段合法性判断，首轮均引入回归。错误提示仍未准确指出列表中出错的那个字段。 |
| [F15 · 0d526279](https://github.com/more-itertools/more-itertools/commit/0d5262795d9deed97ccc2a3449d34890bde5c511) | more-itertools · `strictly_n` | 2/3 | 1/3 | 1、2、3 | 均未通过 | 均未通过 | 新版首轮触发表达式结构保护，第二轮输出不变，末轮未取得完整回执。无法确认短输入只触发一次回调。 |
| [F16 · c892a378](https://github.com/more-itertools/more-itertools/commit/c892a37828bac987ce08cb8cf6dad97c5a8dae1e) | more-itertools · `distinct_permutations` | 1/3 | 1/1 | 1 | 仅新版通过 | 均未通过 | 新版借助 len(iterable) 处理等长排列，首轮通过给定列表输入。上游使用迭代器，原始回执无法确认。[另行诊断](../diagnostics.md)发现 16 个子用例全部抛出 TypeError。 |

补充 F12 使用的 Click 许可文本与其余两题不同，见 [LICENSE.click.rst](LICENSE.click.rst)。其他上游授权文本见[已有许可清单](../../r4-25/LICENSES.md)。
