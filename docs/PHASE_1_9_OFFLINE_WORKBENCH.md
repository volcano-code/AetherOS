# Phase 1.9 · 离线修复工作台

在浏览器选择一个样例 Issue，审阅完整代码差异，分别批准修改和测试，最后决定是否创建本地模拟草稿 PR。可以随时拒绝或申请取消。刷新后重新登录，能回到原任务，查看每轮结果和历史审批回执。

![配置题第二轮待审批的差异与第一轮失败原因](evidence/phase1-9-round-2.png)

**演示范围**　使用固定版本的 Hermes AIAgent、真实注册表编辑进程、断网 Docker 开发测试和本地 Git 对象。当前可选择[十个公开开发题](PHASE_1_8_BATCH_EVALUATION.md)，Issue 和模型回复均已预设。GitHub 接口由进程内的本地测试服务模拟。任务不会访问外部模型或远端仓库。不能由这组结果推算真实模型修复率、账单或线上交付成功率。

## 一条命令启动

在 Linux 源码仓库根目录运行。先确认本机已具备以下环境。

- Python 3.12 以上，已安装项目的 `web` 可选依赖。命令中的 `python` 指向这个环境。
- Git、已检出且干净的固定版 `vendor/hermes` 子模块，以及能使用本机 `/var/run/docker.sock` 的 Docker。
- 与[上一阶段](PHASE_1_7B_OFFLINE_REPAIR.md#离线复现)相同的运行目录。下文 `run` 指向这个目录，内有 `model.id`、`test.id` 和已安装注册表依赖的 `registry/bin/python`。两个 ID 都是完整的本地镜像 SHA-256。镜像准备方法见[环境说明](PHASE_1_7A_MODEL_ADMISSION.md#本地复现)。以下演示不会下载依赖或镜像。
- 先选一个仓库外的私有目录作为 `home`，目录不存在时可用下方命令创建。首次使用的 `state` 子目录需由程序新建。

```bash
set -eu
: "${run:?Set run to the provisioned runtime directory}"
home="$HOME/.local/state/aetheros-demo"
mkdir -p -m 700 "$home"
python scripts/aetheros_workbench.py demo --data-dir "$home/state" \
  --image-id "$(cat "$run/model.id")" --test-image-id "$(cat "$run/test.id")" \
  --hermes-python "$run/registry/bin/python"
```

1. 打开 [http://127.0.0.1:8765](http://127.0.0.1:8765)。从终端提示的私有文件复制凭据，粘贴到登录框。只在此回环地址使用，勿放入 URL、截图或工单。可用 `--port` 指定其他非特权端口。
2. 使用结束按 Ctrl+C。程序等待正在执行的动作结算，撤销本次凭据并删除临时凭据文件。快捷启动模式下，重新运行同一命令会签发新凭据并恢复原任务。需要保留相同的镜像 ID、注册表解释器路径和状态目录。
3. **浏览器退出**清除页面内存中的凭据和视图。服务端凭据有效期一小时，页面刷新需要重新登录。关闭浏览器不会停止后台任务。提交、每轮修改、测试及交付均有独立记录，只有已批准的动作可以执行。

## 三分钟现场演示

| 用时 | 操作 | 可以核对的证据 |
| --- | --- | --- |
| 0–30 秒 | 在新建任务中选择 #13「修复配置覆盖时丢失的零值」，提交后刷新并重新登录 | 原任务编号不变。任务列表、详情和执行轨迹来自同一份账本 |
| 30–70 秒 | 阅读 `solution.py` 的差异，批准修改。查看冻结快照、测试命令与网络策略，单独批准开发测试 | 首轮开发测试失败，显示配置中的 0 被覆盖。修改成功和测试通过分别记录 |
| 70–115 秒 | 查看第二轮差异。展开首轮审批记录，再分别批准第二轮修改和测试 | 两轮从同一父版本开始，回执和快照各自独立。新的实现保留 0 与 False |
| 115–150 秒 | 核对交付计划后批准模拟交付，展开每轮执行证据 | 共五次独立决定。展示本地草稿提交、测试证据摘要与模拟请求数。没有真实用量或价格时显示「未提供」 |
| 150–180 秒 | 新建 #14，在代码审查时拒绝 | 任务停在「已拒绝」，没有后续测试或交付。也可新建任务后申请取消，观察终态 |

- **#14 分页游标**　改为批准修改与测试，可直接进入首轮模拟交付。
- **#15 时区排序**　批准两轮修改和测试，均会触发开发断言失败。第二轮结束后显示次数耗尽，无第三次请求或交付。
- **#16 至 #22**　新增 CSV、标签、金额、重开次数、查询编码、工时分摊和依赖图题。#17 可演示开发测试漏检。工作台不读取独立判题的结果。
- **独立判题**　工作台只展示开发测试和审批证据。独立判题在冻结候选后另行运行，见[判题报告说明](PHASE_1_7B_OFFLINE_REPAIR.md)。独立期望值不参与修复反馈。

## 分进程操作与恢复

需要演示「审批时执行器停机」时，改用下面的命令。在三个终端中使用相同的 `home` 和运行环境。先初始化全新的状态目录，再启动服务与执行器。启动脚本位于源码树，单独安装 wheel 不含演示脚本和 Hermes 子模块。

```bash
# 一次性初始化
python scripts/aetheros_workbench.py init --data-dir "$home/manual" \
  --token-file "$home/operator.token" --image-id "$(cat "$run/model.id")" \
  --test-image-id "$(cat "$run/test.id")" --hermes-python "$run/registry/bin/python"

# 终端 A，只监听 127.0.0.1
python scripts/aetheros_workbench.py serve --data-dir "$home/manual" --port 8765

# 终端 B，负责领取任务、生成候选、执行获批动作和汇总结果
python scripts/aetheros_workbench.py worker --data-dir "$home/manual"
```

在等待修改审批时停止终端 B，点击批准。页面显示决定已经记录。再次运行终端 B 的命令，后续步骤才会推进。手动模式由操作员管理凭据生命周期。初始化输出含凭据编号，撤销时将其赋给 `credential_id`。下方续签使用新的文件名，程序拒绝覆盖已有文件。

```bash
python -m aetheros.approvals.cli revoke --data-dir "$home/manual" --credential-id "$credential_id"
python -m aetheros.approvals.cli issue --data-dir "$home/manual" \
  --owner demo:operator --token-file "$home/operator-new.token"
```

## 权限与恢复边界

- [Web 控制面](../aetheros/approvals/web.py)默认仍提供原有审批应用。仅在显式注入共享同一凭据服务的[工作队列](../aetheros/workbench/queue.py)后开启任务入口。登录身份决定所有者。写请求验证精确 Origin，所有 API 使用 Bearer 认证。凭据不进入 URL、Cookie 或浏览器存储。
- 任务只接受固定仓库 `fixture/issue-export`、整数 Issue 编号和规范 UUID 请求键。同一用户以相同键重复提交相同内容得到原任务，变更内容返回 409。无权访问的任务和审批返回 404。凭据在读取期间被撤销时，响应也会被拒绝。
- [本机配置](../aetheros/workbench/host.py)只为预设的合成副本建立持久授权，允许修改 `solution.py`，开发测试文件只读。每轮有独立副本和会话。浏览器无法设置路径、命令、工作区、镜像、模型路由或其他用户身份。工作台针对单机受信宿主，两个进程共享宿主账号和私有状态。进程分离不提供操作系统级的用户隔离。
- [执行器](../aetheros/workbench/worker.py)用目录锁串行处理步骤，按账本版本领取工作。一次执行完成后、队列进度写入前崩溃，重启会先检查原始凭证。已确认的结果可以恢复，未确认的动作保持待核实。旧回执只读。取消与领取竞争时按账本顺序处理，已经开始的操作仍需结算，取消不会回滚既有编辑或提交。
- 单份状态目录最多接收 200 个任务，每个任务最多两轮、五项审批。状态目录含明文代码、审批和私有证据，不能加入版本库或作为报告上传。停止相关进程后按本机留存策略归档或清理整份状态。工作台不自动清理历史。模拟分支和 PR 索引只驻留在进程内，本地 Git 对象和账本记录可以在重启后核验。

| HTTP 路径 | 用途 |
| --- | --- |
| `GET /api/workflows` | 获准样例及本人的任务列表 |
| `POST /api/workflows` | 提交 `request_id`、`repository` 和 `issue_number` |
| `GET /api/workflows/{id}` | 读取状态、轮次、失败原因、用量和历史 |
| `GET /api/workflows/{id}/events` | 按时间顺序读取有界事件。可用 `X-Events-After` 跳过已读条数，取值 0 到 50 |
| `POST /api/workflows/{id}/cancel` | 用空 JSON 对象提交取消请求 |
| `GET /api/reviews/{id}` | 读取当前审批或历史回执对应的实际差异 |
| `POST /api/reviews/{id}/decision` | 绑定当前请求与两个摘要，记录批准或拒绝。此接口不执行动作 |

## 故障排查

| 现象 | 处理 |
| --- | --- |
| 登录失败或页面返回 401 | 检查凭据是否过期或已撤销。按启动模式重新登录，保留原状态目录 |
| 长时间等待执行 | 确认执行器在运行，两个进程指向同一目录。检查本机 Docker 权限、完整镜像 ID 和固定 Hermes 版本 |
| 审批过期、材料缺失或超预算 | 审批有效期 30 分钟。查看阻断原因，检查时钟、目录权限、候选与证据完整性。不要手改账本、替换副本或复用旧许可 |
| 显示「结果待核实」 | 保存任务 ID、最后状态和摘要。由宿主核对原始任务、效果事件与本地 Git 对象。不要盲目重复提交 |
| 无法新建任务 | 检查请求键冲突与任务总数。达到 200 个任务时为新的演示创建另一份私有状态目录，保留原账本 |

## 自动验收

先准备可用的 Playwright 和本地 Chromium。已有 Playwright 配套浏览器时省略 `--chromium-executable`。探针在新建临时目录中运行，验收失败返回非零。它会直接读取本地 Git 对象，核对唯一父提交、变更文件列表和两份实际源文件内容。

```bash
out=$(mktemp -d)
python scripts/aetheros_workbench_probe.py \
  --image-id "$(cat "$run/model.id")" --test-image-id "$(cat "$run/test.id")" \
  --hermes-python "$run/registry/bin/python" --chromium-executable /usr/bin/google-chrome \
  --output "$out/workbench.json" --screenshots "$out/workbench-ui"
python -m unittest discover -s tests -p 'test_workbench*.py' -v
```

[浏览器探针](../scripts/aetheros_workbench_probe.py)覆盖五个任务、十三次认证决定、一次 Web 服务重启与一次执行器重启。报告保留版本、轮次、证据摘要和截图哈希。异常路径另由[执行器测试](../tests/test_workbench_worker.py)和[命令接口测试](../tests/test_workbench_api.py)覆盖，包括并发撤销、丢失响应、审批过期、超预算和执行期间取消。真实模型推理、在线 GitHub 产品写入、保留集评测与跨主机部署仍需单独验收。
