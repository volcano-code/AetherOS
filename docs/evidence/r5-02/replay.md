# R5-02 复算与重放

以下命令均从源码根目录运行。只复核已封存的推理，不调用生成模型或付费服务。使用本地 Python 3.12 或 3.13。正式推理使用 Python 3.12。

## 先复算成绩

下载 [report.html](report.html) 后可单独用浏览器打开。页面不执行脚本，可以切换“新缺陷盲测”“补充盲测”和“开发集回归”，按结果筛选。上游链接指向 GitHub。三组编号都从 F01 开始，核对时需带上组名。

以下命令只需要标准库。第一条分别读取两批盲测的策略、预登记、执行、控制组和判题记录。它逐条排除定位探测，核对每份模型回执，用公开执行轨迹和原始保留输出独立计算分子，再与项目的计分器结果比较。例如布尔值 `false` 与整数 `0` 判为不同。最后另外显示每次拿掉一个仓库后的执行率，便于了解题目构成的影响。这项描述性检查不改变 24 题主成绩。

```bash
python -ISB docs/evidence/r5-02/recount.py
python -ISB scripts/aetheros_reliable.py verify --scope blind
python -ISB scripts/aetheros_reliable_dev.py verify
python -ISB scripts/aetheros_reliable_native.py verify
python -ISB scripts/aetheros_confirmation.py verify
python -ISB scripts/aetheros_reliable_diagnostics.py verify
python -ISB scripts/aetheros_reliable_smoke.py
python -ISB scripts/aetheros_reliable_report.py --check
(cd docs/evidence/r5-02 && sha256sum -c SHA256SUMS)
```

[独立复算脚本](recount.py)不导入项目代码，也不运行任何模型输出。它逐轮核对模型版本、预算、用量、执行和停止位置，重新比较实际值、原结果和期望值，核对每题的失败类型、首轮通过、执行后纠正、输出不变和回归次数。项目内的复算还检查策略文件、轮次、候选选择、去重与判题记录。两种复算都以已保存的观测为依据。文件摘要用于和已知提交比对，无法单凭摘要确认某次推理的发生或观测本身是否正确。

## 用已有 Git 对象核对请求和补丁

在 Bash 中把 `HISTORY` 设为已有本地历史库的上级目录。下例使用裸仓库。普通仓库也可以传入同名目录，省略 `.git`。以下步骤会读取父提交，核对真实变更，逐次重建提示和响应，按原顺序重新生成补丁并核对记录。向量分数及公开与独立观测沿用封存数据。开发回归使用原定位，不补发缺失请求。

```bash
export GIT_ALLOW_PROTOCOL=file GIT_NO_LAZY_FETCH=1 GIT_TERMINAL_PROMPT=0
roots=("$HISTORY"/{boltons,click,humanize,more-itertools,packaging,python-dotenv}.git)
python -IB scripts/aetheros_reliable.py replay --scope blind --roots "${roots[@]}"
python -IB scripts/aetheros_reliable_dev.py replay --roots "${roots[@]}"
python -IB scripts/aetheros_confirmation.py replay --roots "${roots[@]}"
```

## 重新执行测试

需要本机已有的固定镜像与 Docker，仍在断网容器中执行。盲测的 `--execute` 会重新运行定位探测、候选公开输入、三组校准和合格提交的保留输入。开发组重跑已封存的新策略候选，旧策略用归档数据。第三条使用各仓库原始模块和上游变更测试，见[补充协议](native-protocol.md)。第四条为独立的库存演示。第五条复核补充组，同时重跑该组的上游变更测试。最后一条只复查[三个未确认的上游结果](diagnostics.md)，不会更新任何一个批次的分数。

```bash
python -IB scripts/aetheros_reliable.py replay --scope blind --execute --roots "${roots[@]}"
python -IB scripts/aetheros_reliable_dev.py replay --execute --roots "${roots[@]}"
python -IB scripts/aetheros_reliable_native.py replay --roots "${roots[@]}"
python -IB scripts/aetheros_reliable_smoke.py --execute
python -IB scripts/aetheros_confirmation.py replay --execute --roots "${roots[@]}"
python -IB scripts/aetheros_reliable_diagnostics.py replay --roots "${roots[@]}"
```

## 从头复核检索及旧题排除

若本机已有所需 BGE-M3 权重与向量镜像，可给盲测重放加 `--cache`，指定仓库外尚不存在的缓存文件。要另行重建旧题排除清单，还需要本项目 R5-01 的 Git 历史和八份历史来源。目录名须与登记匹配。下面以 `LEGACY` 为这些本地副本的上级目录，以 `PRIVATE` 为本机私有工作目录。缺少这些对象时，用前面相应级别的复核即可。

```bash
older=("$LEGACY"/{ComfyUI,academic-research-skills,hermes-agent,AutoResearchClaw,alembic,RoboGrammar,colmap,CLIP})
python -IB scripts/aetheros_reliable.py replay --scope blind --execute \
  --roots "${roots[@]}" --prior-roots "${older[@]}" --cache "$PRIVATE/r5-02-check.sqlite"
python -IB scripts/aetheros_confirmation.py replay --execute \
  --roots "${roots[@]}" --prior-roots "${older[@]}" --cache "$PRIVATE/r5-02-confirm.sqlite"
```

全套测试可用 `python -B -m unittest discover -s tests -p 'test_r5*.py'`。浏览器断言需要 Playwright 和以 `AETHEROS_TEST_CHROMIUM` 指定的已有 Chromium。工作台依赖与本机试用见[库存演示](workbench/README.md)。
