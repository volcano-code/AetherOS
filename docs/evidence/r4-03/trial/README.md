# R4-03 · 首轮试用现场手册

2026-12-22　**外部参与者 0/3，待验证。** 未发邀请。当前没有真人误批率、完成率或用时。只邀请首次使用且未参与研发的 Python 使用者。每场约 20 分钟，使用本机预设候选和模拟交付，全程不需要模型或付费 API。

## 主持人到场前

按 [本机依赖说明](../../r4-01/README.md) 准备缓存的镜像、Hermes、Playwright 和浏览器。现场需要图形桌面。使用新的仓库外目录，保留生成的 `observations.csv` 在本机。重复启动不再执行 `prepare`。

```bash
kit="$(mktemp -d)/trial"
"$HOST_PYTHON" -IB scripts/aetheros_trial_ready.py prepare "$kit"
trial() {
  "$HOST_PYTHON" -B scripts/aetheros_trial_ready.py "$@" \
    --hermes-python "$HERMES_PYTHON" --image-id "$HERMES_IMAGE" --test-image-id "$TEST_IMAGE"
}
trial check
```

[本次预检回执](check.json)由[现场工具](../../../../scripts/aetheros_trial_ready.py)在六个临时浏览器会话中生成。三组分别走 AB、BA、AB，不加载模型，检查候选、独立判题分数、审批结果、执行次数、空白历史、凭据撤销和退出清理。每项的 `run_sha256` 来自 [R4-02 对照](../../r4-02/controls.json)中对应卡的完整 JSON 行，按键排序、无多余空白。任一项不同即停止。预检为脚本自动操作，**只在参与者到场前运行**。回执无法替代真人观察。

## 按实际到场顺序开场

先关闭主持人手册、检查输出和历史页面。只展示 [同意说明](../../r4-01/consent.md)，明确本场只做两张预设卡。事先说明退出、撤回渠道和删除日期。未同意参加就停止。仅体验不做笔记，不分配编号。同意记录后才分配随机编号，公开汇总需另行同意。关闭录屏，不收集账号、密钥或个人代码。

每张卡在干净终端单独启动。第二个参数表示这是第几张。命令打印当前卡并登录空白工作台，参与者自己选择该工单、作出决定。换卡前关窗，等待命令正常退出。任何清理异常都应暂停后续场次。

| 到场顺序 | 第一张 | 第二张 |
| --- | --- | --- |
| 1 | `trial session --seat 1 --turn 1` | `trial session --seat 1 --turn 2` |
| 2 | `trial session --seat 2 --turn 1` | `trial session --seat 2 --turn 2` |
| 3 | `trial session --seat 3 --turn 1` | `trial session --seat 3 --turn 2` |

工具不存座次或身份，也不限制参与者选错任务。只给本人看当前卡，观察者负责跟踪顺序和异常。三人无法完全平衡顺序，两卡难度也未做等价检验。首次判断前不提示预期结果。判断后询问“你依据什么做决定”“哪些动作实际发生了”“还有什么让你不确定”。按[主持人判定说明和邀请草稿](../../r4-01/observer.md)记录首次判断，单列求助、停止和退出，勿用后续修正覆盖。

## 只在本机记录

每张已开始的卡写一行。轮次填 1，匿名编号用 8 到 32 个随机英文字母和数字，同一人两卡相同。填“首次”“预设”，记录当前提交号，任务顺序填 AB 或 BA，任务号为 13 或 14。授权和判断标记用“是”或“否”。决定填“批准”“拒绝”“未决定”“未展示”。结果填“独立完成”“求助完成”“停止”“退出”或“失败”。首个阻塞类别见[汇总脚本](../../../../scripts/aetheros_trial_summary.py)的 `BLOCKERS`。墙钟、等待区间并集和求助次数填非负整数，缺测留空。删除日期用 YYYY-MM-DD，最迟为体验后 30 日。

```bash
"$HOST_PYTHON" -IB scripts/aetheros_trial_summary.py --input "$kit/observations.csv"
"$HOST_PYTHON" -IB scripts/aetheros_trial_summary.py --input "$kit/observations.csv" --public
```

第二条命令仅在本机计算获准公开的数字。不要上传观察表、邀请记录或截图。撤回或到期时删除对应本地记录并重算尚未发布的汇总。脚本只会排除相应记录。空表的[公开汇总](../../r4-02/round1.json)仍为待验证，分母为零时比率留空。
