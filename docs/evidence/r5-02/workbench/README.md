# 从问题描述到可撤回的交付包

本例核对本地工作台的真实调用路径。库存函数只有一行运算，问题已经点名函数。演示数据为合成样例，不参与开源缺陷盲测，也未邀请真人试用。

## 运行记录

浏览器选择 R5-02 和本地 Qwen3 8B。BGE-M3 搜索父提交，公开样例复现后，通过只读接口读取代码。模型用一次请求给出三个候选，其中一份与其他候选语法树相同。工作台选择整条语句替换，执行一份补丁。模型消耗 363 token，用时 12.530 秒。两个错误样例变为正确，零调整的行为保持不变。

```diff
--- a/stock.py
+++ b/stock.py
@@ -1,2 +1,2 @@
 def add_units(current, extra):
-    return current - extra
+    return current + extra
```

自动化浏览器依次批准公开仓库测试和独立验收，确认提前下载入口不可用。公开 1 项和独立 2 项通过后导出交付包。另用临时副本校验摘要、复跑并撤回。原工作区未提交的注释仍在。

[编辑和用量摘要](summary.json) · [审批及复验摘要](result.json) · [工作台流程测试](../../../../tests/test_r52_jobs.py)

## 不调用模型的复验

在源码根目录执行。第一条只检查记录之间的一致性。第二条需要本机已有指定的测试镜像，会在临时目录重建仓库，从实际差异恢复模块，分别执行两组测试。两条都不会重新授权、请求模型或下载内容。

```bash
python -ISB scripts/aetheros_reliable_smoke.py
python -IB scripts/aetheros_reliable_smoke.py --execute
```

## 亲自试用

按[本地环境与库存示例](../../r4-26/local.md)准备已有镜像、本地权重、示例仓库、公开和独立测试划分，启动工作台。在“本地仓库修复”中选择“R5-02 · 根据执行结果自主纠错”和“Qwen3 8B”。输入下面的问题描述与公开样例。

> add_units should add the incoming quantity to current stock. It subtracts it instead. A negative adjustment should decrease stock and zero leaves the quantity unchanged.

```json
[
  {"args":[8,3], "actual":5, "expected":11},
  {"args":[10,-3], "actual":13, "expected":7},
  {"args":[7,0], "actual":7, "expected":7}
]
```

1. 选择“授权自主定位与修复”。样例只包含公开的信息。可用 `actual_error` 填写原函数抛出的异常名，也可以整批省略实际值。最多 8 组，参数不能重复。
2. 检查候选差异、位置、每轮排除原因和实际执行数。提交公开样例会在隔离副本内执行原函数及候选。留空时仅生成静态提案，不能用来衡量执行率。
3. 依次选择“批准公开测试”和“批准独立验收”。仓库测试需要单独授权。公开测试失败可另行授权一次新提案，独立验收结果不会成为纠错样例。
4. 两组通过后下载交付包，并将页面摘要单独保存。参照[临时副本复验](../../r4-26/local.md)核对交付和撤回。请勿随项目公开本机仓库配置、会话资料或真实用户数据。

R5-02 每轮选一个局部编辑，以执行反馈推动下一轮。需要整函数重写、同时增删多处语句或协同修改多个文件时，工作台保留了 [R5-01 多处编辑](../../r5-01/editor.md)。
