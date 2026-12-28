# 双文件库存工单实测

本次使用本机 Qwen3 8B、BGE-M3 和只读 MCP，在本地浏览器操作真实工作台。工单和仓库为合成示例。脚本提交了问题、批准公开测试、批准独立验收并下载交付包。没有真人试用，也未计入 24 题的模型评测。

## 交给模型的原始问题

> add_units should add the incoming quantity to current stock. It subtracts the incoming quantity instead. Also the adjust helper should return its input unchanged, but doubles it. Fix both functions and keep their signatures.

问题明确指出两个函数与预期行为，模型需要选中主函数并实际提交两个位置的修改。这个例子验证端到端流程，定位难度低。

## 工作台实际返回

两次只读调用，首次编辑生成两个替换操作。诊断与编辑合计 429 token，模型耗时 23.019 秒。浏览器的 `compose`、`test`、`accept`、`bundle` 均返回 HTTP 200。交付包保存候选摘要与两次验收结果，不包含完整模型对话。

```diff
--- a/helper.py
+++ b/helper.py
@@ -1,2 +1,2 @@
 def adjust(extra):
-    return extra * 2
+    return extra
--- a/stock.py
+++ b/stock.py
@@ -3,4 +3,4 @@
 def add_units(current, extra):
     base = current
     quantity = adjust(extra)
-    return base - quantity
+    return base + quantity
```

1 项公开测试、2 项独立测试全部通过。[交付包](bundle.json)已在临时副本中应用、复跑、回滚，并确认原工作区的未提交内容保留。[复验回执](replay.json)来自按原提交重建的第二次复跑。另有[预先编写的编辑演练](../smoke.json)检验了每个单文件修改都不足以修复本题。

## 复核

在源码根目录执行。第一条仅核验本地记录与摘要，第二条需要已准备的断网测试镜像，不调用模型。最后一条仅创建同一父提交，可按[本地工作台配置](../../r4-26/local.md)准备 `tests/test_stock.py` 验收，选择“多处协同编辑”再提交上面的问题。

```bash
python -ISB scripts/aetheros_delivery.py audit \
  --bundle docs/evidence/r5-01/workbench/bundle.json \
  --receipt docs/evidence/r5-01/workbench/replay.json \
  --expected 70d6cef692affa612989ceff133ae352e0894e3146a97de762c539ffafb471ac
python -IB scripts/aetheros_atomic_smoke.py --replay-model
python -IB scripts/aetheros_atomic_smoke.py --create "$(mktemp -d)/fixture"
```
