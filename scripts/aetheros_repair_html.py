"""Export the pinned repair replay as a single offline HTML file."""

import argparse
from base64 import b64encode
from hashlib import sha256
from importlib.resources import files
import json
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from aetheros.approvals import ApprovalError  # noqa: E402
from aetheros.workbench.repair_runs import replay  # noqa: E402


def _asset(name):
    return files("aetheros.approvals").joinpath("static", name).read_text(encoding="utf-8")


def _section(source, start, end):
    """Keep a known display-only section. Fail the build if its boundaries change."""
    if source.count(start) != 1 or source.count(end) != 1 or source.index(end) < source.index(start):
        raise ValueError("workbench asset changed")
    return source[source.index(start):source.index(end)]


def _renderer():
    # Use the workbench's DOM, diff, timeline and stage rendering. Never include
    # its session, request, submit or recount handlers in the exported document.
    ui = _asset("workbench.js")
    view = _asset("repair-runs.js")
    selection = _section(view, "    for (const other of picker.children)", "  requestLive();\n}")
    if selection.count("current.replaceChildren(detail, panel, stages)") != 1:
        raise ValueError("unexpected live panel")
    return "\n".join([
        '"use strict";\n(() => {',
        _section(ui, "  const el = (tag,", "  function button("),
        _section(ui, "  function fold(", "  function tag("),
        _section(ui, "  function diff(", "  function agentView("),
        _section(view, "const statusNames =", "export function render("),
        'const data = JSON.parse(document.getElementById("replay-data").textContent);',
        'const root = document.getElementById("repair-runs");',
        'const title = document.getElementById("offline-title");',
        'const report = document.getElementById("offline-note");',
        _section(view, "  const totals =", "  const panel ="),
        _section(view, "  const picker =", "    selected = item;"),
        selection.replace("current.replaceChildren(detail, panel, stages)",
                          "current.replaceChildren(detail, stages)"),
        _FILTER, "})();",
    ])


_FILTER = """
const filters = document.getElementById("filters");
const repo = document.getElementById("repo-filter");
const query = document.getElementById("case-filter");
const count = document.getElementById("match-count");
const clear = document.getElementById("clear-filters");
const empty = document.getElementById("no-matches");
picker.before(filters, empty);
for (const name of new Set(data.cases.map(item => item.repo))) repo.add(new Option(name, name));
const search = data.cases.map(item => [item.key, item.repo, item.title, item.issue,
  ...item.runs.map(run => run.selected)].join(" ").toLowerCase());
function filter() {
  const term = query.value.trim().toLowerCase();
  const matches = Array.from(picker.children).filter((button, i) => {
    button.hidden = Boolean((repo.value && data.cases[i].repo !== repo.value) || !search[i].includes(term));
    return !button.hidden;
  });
  count.textContent = "显示 " + matches.length + " / " + data.cases.length + " 题";
  clear.disabled = !query.value && !repo.value;
  picker.hidden = current.hidden = !matches.length;
  if (data.review) jumps.firstElementChild.disabled = !matches.length;
  empty.hidden = !!matches.length;
  if (matches.length && !matches.some(button => button.getAttribute("aria-pressed") === "true")) {
    matches[0].click();
  }
}
query.oninput = repo.onchange = filter;
clear.onclick = () => {query.value = repo.value = ""; filter(); query.focus();};
filter();
"""


_STYLE = """
#content {max-width:1210px}
#offline-note {margin:6px 0 18px; font-size:14px}
#offline-note summary {font-size:14px; color:var(--blue)}
#offline-note code {display:block; padding:8px 10px; margin:6px 0; background:var(--soft)}
#filters {display:grid; grid-template-columns:1fr 1.5fr auto auto; gap:12px; align-items:end; margin:0 0 14px}
#filters label {margin:0; min-width:0}
#filters input,#filters select {font-weight:400; margin-top:5px; font-size:14px}
#filters button {min-height:46px}
#filters button:disabled {cursor:default}
#match-count {color:var(--muted); font-size:14px; line-height:46px}
#no-matches {padding:16px; background:var(--soft)}
@media (max-width:760px) {
  #filters {grid-template-columns:minmax(0,1fr) auto; gap:8px}
  #filters label {grid-column:1/-1}
  #match-count {grid-column:1; grid-row:3}
}
"""


def _hash(source):
    return "'sha256-" + b64encode(sha256(source.encode()).digest()).decode() + "'"


def render():
    """Embed only the server's checked public projection, never a raw transcript."""
    # HTML parses an inert JSON script's closing tag before JSON.parse sees it.
    data = json.dumps(replay(), ensure_ascii=False, allow_nan=False, separators=(",", ":"))
    data = data.replace("<", r"\u003c").replace(">", r"\u003e").replace("&", r"\u0026")
    style = "\n".join([_asset("workbench.css"), _asset("repair-runs.css"), _STYLE])
    script = _renderer()
    brand = _section(_asset("workbench.html"), '<div class="brand">', '<span class="area">')
    return f"""<!doctype html>
<html lang="zh-CN">
<head>
  <meta charset="utf-8">
  <meta name="viewport" content="width=device-width,initial-scale=1">
  <meta http-equiv="Content-Security-Policy" content="default-src 'none'; base-uri 'none'; form-action 'none'; connect-src 'none'; style-src {_hash(style)}; script-src {_hash(script)}">
  <title>AetherOS · 跨仓修复复盘 · R4-09</title>
  <style>{style}</style>
</head>
<body>
  <header>{brand}<span class="area">R4-09</span><span class="mode">离线只读</span></header>
  <main id="content">
    <section id="repair-runs" aria-label="跨仓修复复盘">
      <h1 id="offline-title">跨仓修复复盘</h1>
      <div id="offline-note">
        <p>离线回放不会启动模型或测试。筛选仅影响原四题，冻结成绩始终按原四题计算。</p>
        <details>
          <summary>如何独立复算冻结成绩</summary>
          <p>在仓库根目录运行以下命令，核对原始证据和累计用量。</p>
          <code>python3 docs/evidence/r4-09/recount.py</code>
          <p>若已进入证据目录，可运行 <kbd>python3 recount.py</kbd>。请保留同目录的 SHA256SUMS、plan.json、frozen.json 和 report.json。开发复验和合成样例单独展示。</p>
        </details>
      </div>
    </section>
    <div id="filters" role="search" aria-label="筛选冻结任务">
      <label>仓库<select id="repo-filter"><option value="">全部仓库</option></select></label>
      <label>搜索缺陷<input id="case-filter" type="search" placeholder="题号、标题、描述或函数名" autocomplete="off"></label>
      <button id="clear-filters" type="button">清除筛选</button>
      <span id="match-count" role="status"></span>
    </div>
    <p id="no-matches" hidden>没有匹配的缺陷，请调整仓库或搜索条件。</p>
    <noscript>请用支持 JavaScript 的浏览器离线打开此文件。</noscript>
  </main>
  <script id="replay-data" type="application/json">{data}</script>
  <script>{script}</script>
</body>
</html>
"""


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    parser.add_argument("--output", type=Path, required=True, help="new HTML file")
    args = parser.parse_args(argv)
    try:
        payload = render().encode("utf-8")
        with args.output.open("xb") as stream:
            stream.write(payload)
    except ApprovalError:
        parser.error("pinned repair replay missing or invalid")
    except (OSError, ValueError) as error:
        parser.error(str(error))


if __name__ == "__main__":
    main()
