# R5-09 逐题复核

次数统计实际完整执行的候选。双验要求目标位置正确、保留输入匹配且上游变更测试通过。链接指向历史修复。

| 任务 | 实际定位 | 纯规则 | 纯模型 | 协同 |
|---|---|---|---|---|
| [T01 · boltons](https://github.com/mahmoud/boltons/commit/c1c25da365cf14878cf5317147e7a09b5d124df5) | `未复现` | 0 次，未提交 | 0 次，未提交 | 0 次，未提交 |
| [T02 · python-dotenv](https://github.com/theskumar/python-dotenv/commit/bca6644d9aedbe287b792b756b3ae3d650cd0d3a) | `Reader.__init__` | 0 次，未提交 | 1 次，未提交 | 1 次，未提交 |
| [T03 · humanize](https://github.com/python-humanize/humanize/commit/e5a3976c5a053ae681ec388308d95065e4e35498) | `metric` | 3 次，未提交 | 1 次，未提交 | 3 次，未提交 |
| [T04 · click](https://github.com/pallets/click/commit/99ff511e9ce04a07feddf16c810af726ad6831d2) | `Argument._parse_decls` | 0 次，未提交 | 3 次，未提交 | 3 次，未提交 |
| [T05 · packaging](https://github.com/pypa/packaging/commit/45d15309ac4a2411196e800378f257ade132483d) | `_mac_binary_formats` | 3 次，未提交 | 3 次，未提交 | 3 次，未提交 |
| [T06 · packaging](https://github.com/pypa/packaging/commit/ae9d39c13b5f5485b6295eb100b08ef9c3dde852) | `is_valid_pylock_path` | 0 次，未提交 | 2 次，模型 · dependency_missing | 2 次，模型 · dependency_missing |
| [T07 · more-itertools](https://github.com/more-itertools/more-itertools/commit/be5793a55f58ee29521d8cbc9f14019f5833454e) | `partial_product` | 0 次，未提交 | 0 次，未提交 | 0 次，未提交 |
| [T08 · click](https://github.com/pallets/click/commit/579262766b1e57d8b2dcca0607e8e8f665950b00) | `make_default_short_help` | 3 次，未提交 | 2 次，未提交 | 3 次，未提交 |
| [T09 · click](https://github.com/pallets/click/commit/42ee8a1f6011e0f4a8a19c34a545f3eb7ae978fa) | `Command.collect_usage_pieces` | 2 次，规则 · 双验通过 | 2 次，未提交 | 3 次，规则 · 双验通过 |
| [T10 · click](https://github.com/pallets/click/commit/8d7f03dac8739afed890af0c0921965786c5e83c) | `Option.resolve_envvar_value` | 1 次，规则 · 双验通过 | 1 次，未提交 | 2 次，规则 · 双验通过 |

## 相对规则的逐题差异

胜负仅计一组通过的任务。双侧精确符号检验只使用差异题，样本不足以证明等效。

| 策略 | 条件 | 胜 | 负 | 双侧 p |
|---|---|---:|---:|---:|
| model | held | 1 | 2 | 1.0000 |
| model | strict | 0 | 2 | 0.5000 |
| hybrid | held | 1 | 0 | 1.0000 |
| hybrid | strict | 0 | 0 | 1.0000 |
