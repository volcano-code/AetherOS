# R5-08 逐题结果

双验通过要求独立保留输入和上游测试同时通过。未提交的格子给出公开阶段停止原因。链接指向本次历史修复。

| 缺陷 | 入口 | 纯规则 | Qwen3 8B | DeepSeek-R1 32B |
|---|---|---|---|---|
| [H13 · humanize](https://github.com/python-humanize/humanize/commit/03863fed6c2ba02cfd13d5b1e0b161f680c7b966) | `intcomma` | ineffective_output | ineffective_output | 保留通过 / collection_error |
| [H3 · humanize](https://github.com/python-humanize/humanize/commit/08cf2c3026cfd7c553e397e1d91ea069eb2a4978) | `fractional` | no_candidate | static_rejection | static_rejection |
| [H12 · humanize](https://github.com/python-humanize/humanize/commit/b1ee6875820839a59f1b6f4a5fedc7cad8883834) | `metric` | no_candidate | 保留通过 / collection_error | static_rejection |
| [H16 · humanize](https://github.com/python-humanize/humanize/commit/2f179b6b5c1e2eb88240e3ec42ff9edeb946ea65) | `apnumber` | no_candidate | wrong_result | ineffective_output |
| [M5 · more-itertools](https://github.com/more-itertools/more-itertools/commit/67fcf640477c78605580f5ee703a54c73c1e7a8a) | `bucket.__init__` | **双验通过** | static_rejection | static_rejection |
| [M15 · more-itertools](https://github.com/more-itertools/more-itertools/commit/db4630bc3175d6a884fb07092c645417c9e62d49) | `windowed` | ineffective_output | 保留通过 / invalid_receipt | ineffective_output |
| [M17 · more-itertools](https://github.com/more-itertools/more-itertools/commit/fb89af02fdb706f74a65f2390d446df6943d3f8b) | `repeat_each` | no_candidate | ineffective_output | static_rejection |
| [M18 · more-itertools](https://github.com/more-itertools/more-itertools/commit/2e81a562fbaccc996c19c069090a53f52ec894fe) | `split_before` | no_candidate | ineffective_output | ineffective_output |
| [M22 · more-itertools](https://github.com/more-itertools/more-itertools/commit/62411c1618493f94b16901746c34e72ad415061e) | `spy` | no_candidate | runtime_error | runtime_error |
| [B4 · boltons](https://github.com/mahmoud/boltons/commit/4aa77cddb5d06def130df6f09aefab4018fa487c) | `split_iter` | no_candidate | static_rejection | static_rejection |

## 同题配对

每项只计一组通过、另一组失败的题。双侧精确符号检验只使用这些差异题。没有差异时记为 1。小样本中 p 值大不能证明两者等效。

| 模型对纯规则 | 验收条件 | 仅模型通过 | 仅规则通过 | 双侧 p |
|---|---|---:|---:|---:|
| Qwen3 8B | 保留 | 2 | 1 | 1.0000 |
| Qwen3 8B | 双验 | 0 | 1 | 1.0000 |
| DeepSeek-R1 32B | 保留 | 1 | 1 | 1.0000 |
| DeepSeek-R1 32B | 双验 | 0 | 1 | 1.0000 |
