# 候选包的内容、依赖与许可

- AetherOS 的浏览器界面、脚本和说明由项目贡献者提供，许可见随包 `LICENSE`。演示页面内联了本项目的样式和脚本，不请求外部字体、资源或服务。
- 两段补丁含 humanize 的上下文，来自 [python-humanize/humanize](https://github.com/python-humanize/humanize/tree/013969a1f7eef437f3c5e13dbd76b5466008fab8) 版本中的 `src/humanize/lists.py`。保留原作者声明和许可，见随包 `HUMANIZE-LICENSE.txt`。两段改动分别是人为反例和本地模型提案。
- 问题描述、判定和聚合指标来自 AetherOS 的 [R4-22 开发集](https://github.com/volcano-code/AetherOS/tree/c458ba2204c1de30d9f609e128eb219ee233f5a1/docs/evidence/r4-22)、[R4-23 交付演练](https://github.com/volcano-code/AetherOS/tree/c458ba2204c1de30d9f609e128eb219ee233f5a1/docs/evidence/r4-23)及 [R4-25 两组独立样本](https://github.com/volcano-code/AetherOS/tree/c458ba2204c1de30d9f609e128eb219ee233f5a1/docs/evidence/r4-25)。上游归属和各历史版本许可见[详细清单](https://github.com/volcano-code/AetherOS/blob/c458ba2204c1de30d9f609e128eb219ee233f5a1/docs/evidence/r4-25/LICENSES.md)。项目名用于标明来源，不表示上游认可。
- 本包只用支持现代 JavaScript 的浏览器或 CPython 3.12 / 3.13 标准库。构建使用 Git 和 Python 标准库。包中未包含 Hermes、Ollama、Qwen、BGE、Python、Chromium、Docker、原始仓库或测试套件。
- ZIP 文件的清单仅覆盖清单以外的有效载荷。外层校验值应由可信渠道提供。该候选包未签名，未发布为正式版。
