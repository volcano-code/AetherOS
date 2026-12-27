# R4-23　从问题描述到可撤回的交付包

**两仓各完成一例交付，另用同一道人为造错的 humanize 任务验证了一次重新提案。** 所有输入都是已公开的开发样板。两份样板只有一个触发缺陷的公开测试，保留部分检查回归。三次交付覆盖两个不同缺陷。未邀请真人，审批为本机脚本按测试流程执行。

## 三分钟核验

在项目根目录运行。第一条核验三份交付、两份反例回执和两次异常退出。第二条只看指定交付。

```bash
python scripts/aetheros_delivery.py report
D=docs/evidence/r4-23/deliveries/humanize
python scripts/aetheros_delivery.py audit \
  --bundle "$D/bundle.json" --receipt "$D/replay.json" \
  --expected aaaa0569cbce0cbcfee18d3047a0b77c9c86a6c1428089b207bc7018e466f647
```

`audit` 只检查历史回执的内部一致性。它重新计算审批范围，核对测试节点、独立分区、运行身份、容器退出和撤回结果。摘要没有签名，使用者应从可信的审核屏幕或固定提交取得 `--expected`。要验证补丁本身和当前运行环境，请执行下文的 `rehearse`。

| 开发样板 | 人工输入和模型编辑 | 公开原版 → 候选 | 保留原版 → 候选 | 模型请求 / token | 新副本 |
| --- | --- | ---: | ---: | ---: | --- |
| [humanize](deliveries/humanize/bundle.json) | 原始描述。Qwen3 8B 选择函数，首编译失败后填写条件与返回值 | 0/1 → 1/1 | 7/7 → 7/7 | 3 / 1,147 | [复跑](deliveries/humanize/replay.json) · [撤回](deliveries/humanize/restored.json) |
| [humanize 纠错](deliveries/humanize-feedback/bundle.json) | 人工提交错误前置条件，公开测试失败后授权模型重新提案 | 0/1 → 1/1 | 7/7 → 7/7 | 3 / 1,253 | [复跑](deliveries/humanize-feedback/replay.json) · [撤回](deliveries/humanize-feedback/restored.json) |
| [python-dotenv](deliveries/python-dotenv/bundle.json) | 补充用户执行的 `dotenv get` 命令。模型未获得文件名或行号，最后一轮在存在性判断与放弃之间选择 | 0/1 → 1/1 | 44/44 → 44/44 | 4 / 1,493 | [复跑](deliveries/python-dotenv/replay.json) · [撤回](deliveries/python-dotenv/restored.json) |

- humanize 保持正常列表分支，遇到空列表立即返回空字符串。另一份人工反例把单元素也算作空列表，公开项通过，独立检查失败 1/7。系统拒绝导出。纠错演练还提交了一个永远不成立的长度判断，失败后旧提案作废，新提案分别重新批准执行和验收。
- python-dotenv 区分已设置的空字符串和缺失的环境变量。模型先尝试改写输出及退出调用，被保护规则拒绝。系统找到包围该调用的条件，只允许修改原有变量的判断。最后一次编辑由模型确认受限选项，编辑器生成源码。单凭本次结果无法断言模型能自由写出等效补丁。
- 原始 [11 次开发记录](record.json) 包含 7 次没有生成合格提案的尝试、1 次拦截和 3 份通过交付。先后试用了不同策略和问题描述。humanize 的输入与错误反馈均保留首次编译失败。python-dotenv 的失败依次涉及定位到读取函数或列表命令、保护副作用、变量作用域和候选条件方向。不要用这 11 次尝试估计新题成功率。
- 原始授权令牌、提示词、模型原文、测试参数、绝对路径和凭据存储均不随包发布。交付包包含补丁、文件前后摘要、父版和测试版本、依赖标识、审批范围、测试名与参数摘要。每次测试在独立无网容器中完成。两份原始工作树均有一处未提交编辑及一个未跟踪文件。复核了 Git 元数据以外所有常规文件的相对路径与内容，分别为 87、44 个。演练从允许的 Git Python 源文件新建临时副本，测试资源另行固定。撤回后逐字节比对源快照，关闭临时目录。

## 用本机的 Git 对象做新复验

需要本机 Docker、已具备两个相邻 Git 对象的可信仓库、固定的 pytest 镜像和依赖。离线测试不安装依赖。下例变量由操作者设置，`HUMANIZE` 为本地 humanize 仓库目录，`H_DEPS` 为按摘要固定的私有测试包，格式为 `文件路径::sha256:摘要`。输出路径须尚未存在。

```bash
PARENT=013969a1f7eef437f3c5e13dbd76b5466008fab8
TESTS=0a06a3d4a12113cd5f3d0df0cfbb3e27d92499eb
D=docs/evidence/r4-23/deliveries/humanize
python scripts/aetheros_delivery.py rehearse \
  --repository "$HUMANIZE::$PARENT" --test-dependency "$H_DEPS" \
  --bundle "$D/bundle.json" \
  --expected aaaa0569cbce0cbcfee18d3047a0b77c9c86a6c1428089b207bc7018e466f647 \
  --output "$PRIVATE/rehearsal.json"
```

重新登记一份自己的验收配置时使用下例。默认把第一个失败节点设为公开复现，余下的节点留给独立验收。也可在生成前用 `--public` 指定从零开始的有序位置。参考版本只为校准和提供测试，不会交给生成模型。

```bash
python scripts/aetheros_delivery.py prepare \
  --repository "$HUMANIZE::$PARENT" --test-revision "$TESTS" \
  --test-dependency "$H_DEPS" --suite tests/test_lists.py \
  --output "$PRIVATE/check.json"
```

把输出中的 `pin` 作为工作台的 `--delivery-contract`，同时传入相同的 `--repository` 和 `--test-dependency`。在「仓库原生测试」模式填写描述，依次查看差异、批准公开测试、批准独立验收和下载交付包。没有注册独立检查的仓库只能显示仓库测试结果。发现公开失败时可另行授权重提一次，独立失败或结果未知时停止。

### 运行边界

- 由 `scripts/aetheros_native_deps.py` 使用本机纯 Python 分发包的 RECORD 建立私有包。humanize 使用 freezegun 1.5.5、python-dateutil 2.9.0.post0、six 1.17.0 及父版翻译目录。python-dotenv 的测试使用 IPython 8.30.0 等 16 个发行包和 click 的固定父版。具体版本、源清单和镜像见各包的 `package.contract.plan` 和 `package.contract.parent.image`。
- 仅支持固定的 Python 快照、受支持的 pytest 文件或测试类、受控依赖和受限编辑。独立检查与公开检查共享收集过程，但在单独容器内运行互不重叠的测试节点。无法保证未覆盖的行为。只对可信项目启用。
- 停止请求绑定正在运行的授权。短暂等待当前推理、容器或嵌入批次结束后清理，后续步骤不再执行。实测在 392 像素浏览器中取消索引，没有生成 token。另一项合成测试在修复后故意延迟 45 秒，约 30.4 秒被终止，清理已确认，无法重测、继续验收或导出。
- 上游许可随样板保存，参见 [humanize](deliveries/H1-LICENSE.txt) 和 [python-dotenv](deliveries/D1-LICENSE.txt)。本地模型、Docker 镜像、第三方测试包与用户目录不在交付包内。
