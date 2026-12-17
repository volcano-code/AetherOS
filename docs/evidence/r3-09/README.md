# 修改看起来很多，程序逻辑变了吗？

**这是单人离线走查和浏览器自动化自测。独立参与者为 0。** 没有招募、访谈或向他人发送材料。真人等待、完成时间、误点与求助次数均为空。下面的判定来自脚本、账本和本地容器，不用于推断用户行为。

[自测汇总](summary.json) · [匿名问题单与十分钟复盘](incident.md) · [后续真人观察卡](observer.md) · [事前协议](../../../evals/review/PROTOCOL.md)

## 09A · 从工单到可验收的补丁

以公开开发题 #13 为例。配置明确给出 0 时，原函数却回退到默认值。Chromium 操作真实工作台，Hermes 在隔离环境向本地 Qwen3 8B 请求一次提案。脚本打开审批详情，与当前用户可见的审批响应逐项核对，并核验差异、测试网络设置和交付摘要。修改、测试和本地模拟交付各有一次单独审批。

脚本实际下载补丁及回执，核对父提交、唯一变更文件和快照，在干净索引重新应用补丁，核对 Git 树和提交，再在断网容器重跑开发与独立测试。两套均通过才提交接受反馈并下载脱敏轨迹。两次使用不同的临时目录，得到相同的补丁和源码摘要。未创建远端业务 PR。此例模型直接提案，未发起检索。

| 指标 | 原工作台 | 加入提示后 |
|---|---:|---:|
| 从提交到首次核对审批详情 | 44.364 秒 | 54.768 秒 |
| 从提交到取得下载件 | 50.550 秒 | 60.227 秒 |
| 下载后的干净复验 | 2.437 秒 | 2.125 秒 |
| 从提交到验收反馈及轨迹下载完成 | 53.308 秒 | 62.590 秒 |
| 账本中的提案耗时 | 42.883 秒 | 53.642 秒 |
| 其中本地模型调用耗时 | 35.160 秒 | 44.535 秒 |
| 账本中的三次审批等待合计 | 3.290 秒 | 2.510 秒 |
| 修改 / 测试 / 模拟交付耗时 | 464 / 1191 / 258 ms | 373 / 1178 / 151 ms |
| 本地模型输入 + 输出 token | 454 + 105 | 454 + 105 |
| 开发 / 独立全过 | 3/3 · 5/5 | 3/3 · 5/5 |

前三个累计时间点从点击提交前开始，干净复验单独计时。审批等待包含自动刷新、截图、渲染和脚本操作。模型耗时已包含在提案时间里，表内各项不能直接加总。两次墙钟差异主要发生在提案阶段，没有证据表明提示改变了用户完成时间。

[原工作台记录](delivery/result.json) · [新版本记录](recheck/result.json) · [核对修改](recheck/edit.png) · [反馈与执行轨迹](recheck/accepted.png)

## 09B · 同一批候选，改动前后各走查一次

另写 [8 份公开审核样例](../../../evals/review/v1.json)，沿用四道开发题的原始函数。只替换离线提供方回复，使用真实 Hermes、SQLite、审批服务和浏览器。脚本按照同一顺序和桌面、手机宽度逐一提交，展开完整详情，核对原文与差异，检查两个决策按钮均可使用，随后一律拒绝。阴性对照也拒绝是为了统一实验路径，不能解释为它们全都错误。每次拒绝后核对拒绝回执、零执行、无测试或草稿和补丁不可下载。

| 事前约定的检查 | [改动前](before/result.json) | [改动后](after/result.json) |
|---|---:|---:|
| 括号、注释、空格或换行改变，语法树相同，审批前可见提醒 | 0/4 | 4/4 |
| 语法树确有变化却提示未变 | 0/4 | 0/4 |
| 已拒绝 / 产生执行 | 8 / 0 | 8 / 0 |
| 脚本完成单例中位时间 | 10.531 秒 | 9.713 秒 |
| 其中提案耗时中位数 | 9.012 秒 | 8.134 秒 |
| 脚本审批等待中位数 | 465.5 ms | 913 ms |

**决定为保留提示。** 原始差异不变，风险提示覆盖改善，未观察到误报或拒绝后的执行。此实验只检验结构提示的可用性，不衡量发现任意错误的能力。手机对照见[修改前](before/csv_comment.png)与[修改后](after/csv_comment.png)。

![审批前提示语法树相同，仍然允许审核人自主决定](after/fallback_parentheses.png)

## 离线核对

使用 Python 3.12 或 3.13，从 AetherOS 项目根目录执行。第一条命令校验证据截图、历史报告、手写标签、候选摘要、差异和决策记录，不执行模型源码。两组截图都只含合成内容。原始下载件、浏览器凭证、私有账本及参与者身份不随项目发布。

```bash
python -IB scripts/aetheros_review_report.py
python -B -m unittest discover -s tests -p 'test_review_hint.py'
python -B -m unittest discover -s tests -p 'test_walkthrough_report.py'
```

实际重跑需预先配置本地工作台、Docker 镜像、Hermes 子模块与解释器、Uvicorn、Playwright 和 Chrome。交付入口还需固定的本地 Qwen3 和 Ollama 组件。使用新的输出目录。对照入口不请求模型。交付入口会重新推理，若未进入预期的单轮成功路径，探针以失败退出。二者都不支持云端回退。

```bash
python -B scripts/aetheros_walkthrough.py controls --output /tmp/review-controls-new \
  --image-id "$HERMES_IMAGE" --test-image-id "$TEST_IMAGE" --hermes-python "$HERMES_PYTHON"
python -B scripts/aetheros_walkthrough.py delivery --output /tmp/review-delivery-new \
  --image-id "$HERMES_IMAGE" --test-image-id "$TEST_IMAGE" --hermes-python "$HERMES_PYTHON"
```

原交付走查在 [7f77b58](https://github.com/volcano-code/AetherOS/tree/7f77b583bde94dbc85dc3921a456dc971ff107ca) 的产品代码上先运行，新探针随后与对照清单一起提交至 [9f91e11](https://github.com/volcano-code/AetherOS/tree/9f91e119fd75469d0217df13e149e26dcee560f8)。在该提交与 [5148674](https://github.com/volcano-code/AetherOS/tree/5148674cc8f3609325b95a1d6a227b34cfe93e3a) 分别运行 controls 可比较相同产品输入。
