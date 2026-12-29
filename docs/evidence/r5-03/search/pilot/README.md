# 已知失败的回归检查

这部分记录的是开发过程。所有样例都已公开，定位来自之前的试验。它们能说明某个机制在什么条件下起作用，不能计入新题成功率。

## 那份通过检查的错误补丁

使用[当时的表达式编辑器](https://github.com/volcano-code/AetherOS/tree/e1484f146f286d7cd5dda4e3992e5b49fbc34db8)对挑出的 8 道旧题各运行一次。第一次启动由于临时目录中的运行文件不可读而在模型就绪前停止，没有收到回复。修正运行文件权限后在新目录完成八题，共 16 次 Qwen3 8B 请求，11,569 Token，累计模型耗时 457.656 秒。

20 次编辑中执行了 10 次。其中模型自由编写 16 次、执行 6 次，规则 4 次、执行 4 次。4 份补丁通过当时的公开和保留输入，3 份由规则提出，1 份由模型编写。3 份在早先一次执行失败后通过。[八题记录](records.json)中的 `p` 指最初 24 题，`s` 指补充 16 题。

模型编写的 s10 修改了 more-itertools 的 `is_sorted`。启用严格排序后，修改允许绕过调用方传入的 `key`。原有 7 个保留输入没有暴露这个问题。事后加上取负数的排序键，分别测试升序、降序、反向和重复值。

| 输入 | 反向 | 严格 | 父版与上游修复 | 候选 |
|---|---|---|---|---|
| 3、2、1 | 否 | 是 | 真 | 假 |
| 1、2、3 | 否 | 是 | 假 | 真 |
| 1、2、3 | 是 | 是 | 真 | 假 |
| 1、2、2 | 否 | 否 | 假 | 假 |

新版对可识别的可选回调检查调用条件。重新编译同一份答案时，校验器返回 `lost_callback`。回归测试覆盖这次绕过回调的改动，无法证明任意重写都保留了行为。原记录未改分。

## 在四个已知失败上重新执行新规则

固定旧定位，不重新搜索，不运行模型。只在公开执行全部通过后检查原有保留输入。[回执和补丁](regressions.json)保留所有尝试。

| 任务 | 失败机制 | 新结果 |
|---|---|---|
| p17 · more-itertools · `_sample_counted` | 异常退出跳过严格模式的数量检查 | 在返回前复用数量约束，保留 7/7 |
| s04 · click · `_make_cached_stream_func` | 闭包取得空流后仍访问缓存 | 在闭包内提前返回，保留 8/8 |
| F05 · packaging · `compatible_tags` | 生成器被外层循环的第一次遍历耗尽 | 在外层循环前保存元素，保留 7/7 |
| F07 · boltons · `backoff_iter` | 两处身份判断引起相同类型的异常 | 首次修改使三个输入的异常从函数内第 43 行移到第 46 行。后续候选仍失败，未进入保留检查 |

## 如何复核

在仓库根目录运行。第一组只需标准库。第二组使用[六份本地 Git 历史](../../replay.md)和既有执行镜像，省略 `--execute` 可以仅重建调用并校验回执。

```bash
python -ISB scripts/aetheros_causal_diagnostics.py
python -ISB scripts/aetheros_causal_regressions.py
python -ISB scripts/aetheros_causal_regressions.py --roots "${roots[@]}" --execute
```

旧编辑器的请求只能用当时的源码重建。将当前审计脚本和已存回执放进单独的历史归档，使用同一组本地绝对路径。复核程序不会生成新的模型回答。

```bash
old=$(mktemp -d)
git archive e1484f146f286d7cd5dda4e3992e5b49fbc34db8 aetheros scripts docs/evidence | tar -xf - -C "$old"
mkdir -p "$old/docs/evidence/r5-03/search/pilot"
cp docs/evidence/r5-03/search/pilot/records.json "$old/docs/evidence/r5-03/search/pilot/"
cp scripts/aetheros_causal_diagnostics.py "$old/scripts/"
(cd "$old" && python -ISB scripts/aetheros_causal_diagnostics.py --replay-pilot "${roots[@]}" --execute)
```
