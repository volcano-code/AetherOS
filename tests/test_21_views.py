"""Exercise the actual project component at touch and desktop widths, with fixed HTTP replies."""

import os
from pathlib import Path
import unittest


FIXTURE = """() => {
  const el=(tag,cls="",text="")=>{
    const node=document.createElement(tag); node.className=cls; node.textContent=text; return node;
  };
  window.crypto.randomUUID=()=>"abcdef0123456789".repeat(2);
  window.posts=[];
  const repo={id:"r", name:"orders",revision:"a".repeat(40),files:3,functions:4,tests:0,framework:"none"};
  const ref={...repo,id:"s",revision:"b".repeat(40),tests:1,framework:"pytest"};
  const plans=[
    {repo:"r",reference:"r",suites:[],problem:"no_tests"},
    {repo:"r",reference:"s",suites:["tests/unit/test_invoice.py"],problem:null}
  ];
  const policy={version:"R4-21",diagnostics:1,edits:3,probes:8,executions:6,output_tokens:384};
  const data={enabled:true,repositories:[repo,ref],models:[{id:"q8",ready:true}],native:plans,
              resolution_policy:policy,guided_policy:{...policy,version:"R4-20.2"},jobs:[]};
  const job=(id,state,reason,more={})=>({
    id,issue:"How much does an invoice cost?",model:"q8",repo:repo.id,revision:repo.revision,
    auto:true,resolve:true,linked:true,guided:true,expression:true,policy:"R4-21",
    binding:id,citation:{symbol:id},status:state,attempts:[{receipt:id,calls:0,tokens:0,elapsed_ms:0,
      summary:{status:reason,probes:2,turns:0,trials:[],semantic:4,errors:[],
        resolution:{functions:4,hits:0,misses:4,matched:reason==="ambiguous"?2:0,reason,
          candidates:["source/a.py","source/b.py"].map(path=>({path,symbol:"count",start:2,
            result:reason==="ambiguous"?"matched":"static"})),
          index_ms:1500,ranking_ms:100,probe_ms:700}
      }}],...more
  });
  data.jobs=[
    job("only","static_only","static_only",{locate:true,model:"bge",resolve:false}),
    job("twins","invalid","ambiguous"), job("none","invalid","not_located"),
    job("blocked","review","public_pass",{test_problem:"no_tests"}),
    job("needed","dependency_missing",null,{native:true,model:"pytest",reference:"s",
     suite:"tests/unit/test_invoice.py",plan:{runs:2,revision:ref.revision,parent_revision:repo.revision,
       image:"sha256:"+"f".repeat(64),dependencies:[],entries:{},generated:[],fixtures:0},
     attempts:[{before:{status:"dependency_missing",missing:"example_dep"}}]}),
    job("late","timed_out",null,{locate:true}),job("unknown","interrupted",null),
    job("done","passed","public_pass")
  ];
  const score={passed:1,tasks:10,total_tokens:123,model_ms:5200};
  const benchmark=async()=>({summary:{q8:score,r32:score},rows:Array.from({length:20},(_,i)=>({
    arm:i<10?"q8":"r32",case:"Case"+(i%10),selected:"fees.py",total_tokens:12,
    status:i===0?"passed":i===10?"regression_failed":"public_failed"
  }))});
  render(document.querySelector("main"),data,{el,benchmark,fold:(s,n)=>{const f=el("details");
      f.append(el("summary","",s),n);return f;},diff:t=>el("pre","",t), request:async body=>{
      if(!body)return data;
      posts.push(body);
      if(body.action==="plan_tests")return {...body, image:"sha256:"+"a".repeat(64),runs:2,
            revision:ref.revision,parent_revision:repo.revision,dependencies:[],entries:{},generated:[],
            fixtures:0,binding:"f".repeat(64),environment:"e".repeat(64)};
      if(body.action==="locate")return data.jobs[0];
      return data.jobs[4];
  }});
}"""


@unittest.skipUnless(os.getenv("AETHEROS_TEST_CHROMIUM"), "requires local Chromium")
class StopViews(unittest.TestCase):
    def test_stop_states_evidence_and_explicit_native_approval(self):
        from playwright.sync_api import sync_playwright

        static = Path(__file__).resolve().parents[1] / "aetheros/approvals/static"
        with sync_playwright() as client:
            browser = client.chromium.launch(
                executable_path=os.environ["AETHEROS_TEST_CHROMIUM"],
                args=[
                    "--disable-background-networking",
                    "--disable-sync",
                    "--host-resolver-rules=MAP * ~NOTFOUND",
                ],
            )
            try:
                for width in (360, 1440):
                    with self.subTest(width=width):
                        page = browser.new_page(
                            offline=True, viewport=dict(width=width, height=960)
                        )
                        page.set_default_timeout(2200)
                        errors = []
                        page.on("pageerror", lambda exc: errors.append(str(exc)))
                        page.set_content(
                            '<meta charset="utf-8"><main style="max-width:1120px;margin:auto"></main>'
                        )
                        for name in ("workbench", "projects"):
                            page.add_style_tag(path=str(static / f"{name}.css"))
                        page.add_script_tag(
                            content=(static / "projects.js")
                            .read_text()
                            .replace("export function render", "function render")
                        )
                        page.evaluate(FIXTURE)
                        self.exercise(page)
                        self.assertFalse(errors)
                        page.close()
            finally:
                browser.close()

    def exercise(self, page):
        def click(label):
            page.get_by_role("button", name=label, exact=True).click()

        def check():
            text = page.locator("main").inner_text()
            for broken in ("NaN", "undefined", "已修复", "独立验收通过"):
                self.assertNotIn(broken, text)
            self.assertTrue(page.evaluate("document.documentElement.scrollWidth <= innerWidth+1"))
            return text

        self.assertEqual(page.locator("#project-mode").input_value(), "resolve")
        self.assertIn("未找到", check())
        page.fill("#project-issue", "invoice cost")
        click("仅定位函数")
        page.get_by_text("仅静态建议", exact=True).first.wait_for()
        self.assertEqual(page.evaluate("posts[0].action"), "locate")
        self.assertNotIn("model", page.evaluate("posts[0]"))
        self.assertIn("actual", check())
        self.assertIn("仅定位记录", check())
        for name, label in [
            ("twins", "source/b.py"),
            ("none", "未定位"),
            ("blocked", "缺少仓库测试"),
            ("needed", "example_dep"),
            ("late", "超时"),
            ("unknown", "中断"),
            ("done", "尚未独立判题"),
        ]:
            click("修复记录")
            page.locator(".project-row").filter(has_text=name).first.click()
            self.assertIn(label, check())
            self.assertFalse(page.get_by_role("button", name="批准断网测试").count())
            if name == "twins":
                click("补充样例")
                self.assertIn("invoice", page.input_value("#project-issue"))
                self.assertEqual(page.evaluate("posts.length"), 1)
            elif name == "needed":
                click("返回记录")
        click("原生复现")
        page.locator("#native-pair").select_option(index=1)
        click("预览测试范围")
        self.assertIn("tests/unit/test_invoice.py", check())
        self.assertEqual(page.evaluate("posts.map(x=>x.action)"), ["locate", "plan_tests"])
        click("取消预览")
        self.assertFalse(page.get_by_role("button", name="批准两版断网测试").count())
        click("预览测试范围")
        click("批准两版断网测试")
        self.assertEqual(page.evaluate("posts.at(-1).action"), "reproduce")
        self.assertEqual(page.evaluate("posts.at(-1).binding"), "f" * 64)
        self.assertNotIn("model", page.evaluate("posts.at(-1)"))
        click("双模型评测")
        page.locator("summary").filter(has_text="Case0").click()
        text = page.locator("main").inner_text()
        self.assertIn("独立验收通过", text)
        self.assertIn("独立回归失败", text)
        self.assertNotIn("仓库测试通过", text)
