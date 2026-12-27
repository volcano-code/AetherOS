# R4.26.0-rc1　离线回放候选包

[下载固定版本](https://github.com/volcano-code/AetherOS/raw/cd21210f4bc7697bce9fb82efb4b5ef72a7a894c/releases/candidates/AetherOS-R4.26.0-rc1.zip) · [SHA-256](candidates/AetherOS-R4.26.0-rc1.zip.sha256) · [构建清单](candidates/AetherOS-R4.26.0-rc1.zip.json) · [操作说明](../docs/evidence/r4-26/START.md) · [工作台实测](../docs/evidence/r4-26/README.md)

分支 `offline/r4-01-trial-humanize`。源码构建点 [3d226e4e99](https://github.com/volcano-code/AetherOS/tree/3d226e4e99f70442a523b4d5309ba92c41556082)，候选包提交 [cd21210f4b](https://github.com/volcano-code/AetherOS/tree/cd21210f4bc7697bce9fb82efb4b5ef72a7a894c)。候选文件大小 52,412 字节，SHA-256 为 `1992f436ccf37675f25cfbc28a4bc65082e1de7ff0b6d840499d0affb0f4c5f0`。此版本仅用于离线演示与复算，尚未合并主分支或正式发版。

## 先核验再打开

在可信来源获取版本与校验值，把 ZIP 和同名 `.sha256` 文件放在同一目录，在空目录内解压。以下命令使用 Python 3.12 或 3.13 标准库。

```bash
sha256sum -c AetherOS-R4.26.0-rc1.zip.sha256
dest=$(mktemp -d)
python -ISB -m zipfile -e AetherOS-R4.26.0-rc1.zip "$dest"
cd "$dest"
python -ISB replay.py
```

预期开发集 10/12、六仓盲测 0/24、原生交付 0/6，模型相对混合规则净增 0。真人待测。打开 `index.html` 查看审批、检索与纠错记录，在「面试自练」计时。回放只在本地读取归档，模型调用 0 次，页面上的操作不授予工作台执行权限。

## 重建相同文件

在含构建提交的本地仓库，从项目根目录运行下列命令。脚本只读取干净的检出。用第二个目录保存生成物，与包提交中的三份文件逐个比较。构建会把演示、字幕和两份单页 PDF 的摘要写入 JSON，这四份文件保留在源码的 `docs/evidence/r4-26/`。

```bash
set -eu
verify=$(mktemp -d)
git clone --no-local --no-checkout . "$verify/src"
git -C "$verify/src" checkout --detach 3d226e4e99f70442a523b4d5309ba92c41556082
(
  cd "$verify/src"
  python -ISB scripts/aetheros_candidate.py --out "$verify/out"
)
for suffix in "" .sha256 .json; do
  name="AetherOS-R4.26.0-rc1.zip$suffix"
  cmp "$verify/out/$name" "releases/candidates/$name"
done
python -ISB scripts/aetheros_closeout.py --published
```

在同机两版 Python 下，三份生成物逐字节相同。压缩库版本可能影响其他机器生成的 ZIP 字节。校验值用于内容比对，不含签名。纯回放包不含服务端、Git 历史、模型、试用表或密钥。许可见包内 `CREDITS.md`。真实测试所需的固定 Git 对象、依赖、容器与已验证的运行时见[本机手册](../docs/evidence/r4-26/local.md)。要回滚演示，关闭回放页并重新解压此前核对过的包。服务端使用独立目录和状态文件。

---

# R3.0.0 · 离线发布演练

**2026-12-18** · [固定 ZIP](https://github.com/volcano-code/AetherOS/raw/e46adeb61de26dd978b41add9d51623ed0c97a63/releases/AetherOS-R3.0.0.zip) · [SHA-256](AetherOS-R3.0.0.zip.sha256) · [运行说明](../docs/evidence/r3-10/README.md) · [构建提交](https://github.com/volcano-code/AetherOS/tree/e46adeb61de26dd978b41add9d51623ed0c97a63)

离线包只提供演示和计数复算。两段字幕视频各 90 秒，分辨率 1600 × 900，H.264，无音轨。两份 PDF 各两页，编号链接到固定版本。请从可信的 Git 提交核对 ZIP 摘要，再解压到空目录。

```bash
sha256sum -c AetherOS-R3.0.0.zip.sha256
python -IB -m zipfile -e AetherOS-R3.0.0.zip demo
cd demo
python -IB replay.py
```

**验收结果**　3,512,971 字节，SHA-256 为 `92a0772066a0e6e9a423e4c4d497f75c7702ca368f03de4f3e5656cb4bfc6fc8`。两版 Python 分别在工程外解压，禁用第三方包后仍复算出 8 对、仅 B 全过 5 对、均未全过 3 对。重新构建时两版都与 ZIP 字节一致。摘要供校验一致性，发布物未签名。

## 版本清单

| 范围 | 版本与差异 |
| --- | --- |
| 主线参照 | 离线时本地 origin/main 为 b023d6c7819538c1bc50683eee6ec5ed823e5157。未将缓存视为远端实时状态 |
| 工作台实测 | [6f506a7](https://github.com/volcano-code/AetherOS/tree/6f506a75785e986740b7932d586428fc8c363d8f)，相对参照领先 116 个提交、落后 0 个，461 个文件变化 |
| 打包和回归 | e46adeb61de26dd978b41add9d51623ed0c97a63，领先 117 个提交，476 个文件变化，累计增加 89,475 行、删除 25 行。相对实测版本仅增加 15 个文件，未改运行时代码 |
| Hermes | f7e2898aaefc8f967dbf7345e3999a65672fe60e，检查子模块指针与本机实际检出。纯回放无需初始化子模块 |
| 主机 | Linux 6.17.0-40-generic x86_64，Ryzen 9 9950X，16 核 / 32 线程，系统识别约 60 GiB 内存，Git 2.43.0，Docker 29.1.3 |

## 干净环境与依赖

从本地 Git 克隆并按提交分离检出，使用两套新建的无 pip 虚拟环境、空 HOME、清空继承的环境变量，输出留在检出目录外。两次检出前后核对 Git 状态。保留集只核验公开承诺和既有汇总，未重新打开。下表的复算均无需模型。

| 检查 | 结果与口径 |
| --- | --- |
| Python 3.12.15 / 3.13.5 | 两版基线各通过 1,174 项。发布版各通过 1,179 项，新增 5 项包括逐字节重建、独立解压、篡改、配对结构和新回执检查。见[执行汇总](../docs/evidence/r3-10/verification.json) |
| [3.12 发布检查](../docs/evidence/r3-10/release312.json) / [3.13 发布检查](../docs/evidence/r3-10/release313.json) | 各 22 项恢复与隐私检查全过。早期脚本批次最终 8/10，检索回执 106/106 匹配。检出始终干净 |
| R2 与 R3 | 复算公开检索基线、向量排序与消融决策，复算十题首批和完整复测。六个故障场景、八对配对报告与界面走查汇总均匹配已有 JSON |

工程构建从 6f506a7 的 Git 归档生成 sdist 和 wheel，使用离线缓存的 setuptools 84.2.1、wheel 0.48.0。两版空环境均用 uv 离线安装无依赖 wheel，从工程外导入 CLI 并读取全部 6 个静态资源。工程库仍为 0.1.0。构建器提示旧式 license 表将弃用。完整 MCP 工具链还依赖源码树中的 scripts/ci、镜像和 Hermes。工作台可选 Web 依赖锁定 Uvicorn 0.55.0，离线缓存只备有 0.54.0，后者用于本轮实际浏览器走查。未验证锁定的 Web 组合。工程构建物不放入回放 ZIP。

### 复现工程检查

从干净的打包提交根目录分别使用 Python 3.12 和 3.13。部分命令会输出较长的公开 JSON。可重定向到源码树外。

```bash
bash scripts/verify_upstream_pin.sh
python -IB scripts/aetheros_eval_split.py check
python -IB scripts/aetheros_retrieval_split.py check
python -IB scripts/aetheros_retrieval.py baseline
python -IB scripts/aetheros_retrieval_v2.py replay --input docs/evidence/r2-03/comparison.json
python -IB scripts/aetheros_retrieval_ablation.py verify
python -IB scripts/aetheros_real_score.py replay --input docs/evidence/r3-05
python -IB scripts/aetheros_real_score.py replay --input docs/evidence/r3-05/repeat
PYTHONPATH=. python -B tests/test_workbench_faults.py
python -IB scripts/aetheros_pairs.py replay
python -IB scripts/aetheros_review_report.py
python -IB scripts/aetheros_release_checks.py --include-retrieval
python -B -m unittest discover -s tests -v
tmp="$(mktemp -d)"
python -IB scripts/aetheros_r3_release.py --out "$tmp"
cmp releases/AetherOS-R3.0.0.zip "$tmp/AetherOS-R3.0.0.zip"
```

构建器仅接受[批准清单](../docs/evidence/r3-10/approved.json)中的精确字节。配对数据从冻结报告只取任务、组别、匹配数、总数和 token 数。包内共 10 项，逐项核对媒体、文本和目录，不包含模型、私有源码、凭证、补丁、候选、参考答案或判题器。若需要更新媒体，先审阅新内容并更新版本与摘要，保留已发布版本。

## 另行实测与边界

- [配置工单 #13](../docs/evidence/r3-10/delivery.json) 在工作台实测提交上使用本地 CPU Qwen3 8B、Hermes、Chrome 144 和本地 Git 模拟交付。1 次调用，559 token。脚本批准 3 次，下载后用干净索引独立复验 3/3、5/5。没有付费调用。详见[走查前置条件](../docs/evidence/r3-09/README.md)。
- [ComfyUI 历史补丁](../docs/evidence/r3-06/README.md) 在本地父提交快照和固定 Docker 镜像上重新验证。旧版 0/2，应用补丁后 2/2 及独立 5/5。本次复验复用冻结回答，无新推理，无上游写入。
- **首页复述为自检**。只看首页能回答目标用户、退款错误、谁批准、如何复验、三道失败及使用边界。在离线 Chrome 下检查 1280 和 390 像素宽度、五个本地链接、两段视频的时长和跳转。未请真人参与，无法评价真实用户理解度。
- **回滚**。离线包只读取文件，关闭页面后换回上一份已验证目录。工程回退时停止接收新任务，保留旧状态和回执，在新的独立目录检出 6f506a7 和对应 Hermes，使用全新状态目录。先核对未知结果，避免重复交付。代码回退不会撤销已完成的外部操作。
