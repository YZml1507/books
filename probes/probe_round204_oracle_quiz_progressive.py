#!/usr/bin/env python3
"""R204：替你决定页先一件事，小测按请求原地展开。"""
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from probe_round126_progressive_account import start_server  # noqa: E402
from playwright.sync_api import sync_playwright  # noqa: E402

ROOT = Path(__file__).resolve().parents[1]
IDX = (ROOT / "web/static/index.html").read_text(encoding="utf-8")
APP = (ROOT / "web/static/app.js").read_text(encoding="utf-8")
CSS = (ROOT / "web/static/styles.css").read_text(encoding="utf-8")

failures = []
report = {}
for needle in [
    'id="sqToggle"', 'id="sqBody"', '开始8题小测',
    '约1分钟 · 凭第一反应选',
]:
    if needle not in IDX:
        failures.append(f"index 缺 {needle}")
for needle in [
    'function _sqSetOpen', "on('sqToggle'", 'if (_peer) {', '_sqSetOpen(true);', 'window.scrollY > 40',
    "(btn.getAttribute('data-toc-target') || '') === 'sqCard'",
]:
    if needle not in APP:
        failures.append(f"app.js 缺 {needle}")
for needle in [
    '.sq-toggle[aria-expanded="true"]>.ui-icon',
    '.sq-body[hidden]{display:none!important;}',
]:
    if needle not in CSS:
        failures.append(f"CSS 缺 {needle}")

SNAP = r"""
() => {
 const vis=e=>!!e && e.checkVisibility && e.checkVisibility();
 const R=e=>{if(!e)return null;const r=e.getBoundingClientRect();
   return {y:r.y,b:r.bottom,w:r.width,h:r.height,vis:vis(e),text:(e.innerText||'').trim()}};
 const ctl=[...document.querySelectorAll('#view-oracle button,#view-oracle textarea,#view-oracle input,#view-oracle select')].filter(vis);
 return {
  ox:Math.max(0,document.documentElement.scrollWidth-document.documentElement.clientWidth),
  toggle:R(document.getElementById('sqToggle')),
  expanded:document.getElementById('sqToggle')?.getAttribute('aria-expanded')||'',
  bodyHidden:!!document.getElementById('sqBody')?.hidden,
  quizCardH:document.getElementById('sqCard')?.getBoundingClientRect().height||0,
  visibleOpts:document.querySelectorAll('.sq-opt') ? [...document.querySelectorAll('.sq-opt')].filter(vis).length : 0,
  controls:ctl.length,
  controlTexts:ctl.map(e=>(e.innerText||e.placeholder||e.id||'').trim().slice(0,20)),
  submit:R(document.getElementById('orSubmit')),
  navY:(document.querySelector('.bottom-nav')||{getBoundingClientRect:()=>({top:9999})}).getBoundingClientRect().top,
  text:(document.getElementById('view-oracle')?.innerText||'').length,
 };
}
"""

srv, BASE = start_server()
try:
    with sync_playwright() as p:
        browser = p.chromium.launch(headless=True)
        for label, width, height, dark in [
            ("mobile390", 390, 844, False),
            ("narrow320dark", 320, 700, True),
        ]:
            ctx = browser.new_context(
                viewport={"width": width, "height": height}, locale="zh-CN",
                color_scheme="dark" if dark else "light")
            page = ctx.new_page()
            errors = []
            page.on("pageerror", lambda e: errors.append(str(e)))
            page.goto(BASE + "/?view=oracle", wait_until="load")
            page.wait_for_selector("#sqToggle", state="visible", timeout=10000)
            page.wait_for_timeout(1000)
            st = page.evaluate(SNAP)
            report[label] = st
            if st["ox"] != 0:
                failures.append(f"{label} 横向溢出:{st['ox']}")
            if st["expanded"] != "false" or not st["bodyHidden"] or st["visibleOpts"] != 0:
                failures.append(f"{label} 小测初始未收成入口:{st}")
            if st["controls"] > 9:
                failures.append(f"{label} 首屏控件仍过多:{st['controls']} {st['controlTexts']}")
            if st["quizCardH"] > 240:
                failures.append(f"{label} 小测收起后仍占太高:{st['quizCardH']}")
            if st["submit"] and st["submit"]["b"] > st["navY"]:
                failures.append(f"{label} 掷筊主按钮被底栏压住:{st}")
            page.click("#sqToggle")
            page.wait_for_timeout(180)
            opened = page.evaluate(SNAP)
            report[label + "_open"] = {
                "expanded": opened["expanded"], "bodyHidden": opened["bodyHidden"],
                "visibleOpts": opened["visibleOpts"], "quizCardH": opened["quizCardH"],
                "toggleText": opened["toggle"]["text"] if opened["toggle"] else ""}
            if opened["expanded"] != "true" or opened["bodyHidden"] or opened["visibleOpts"] != 3:
                failures.append(f"{label} 小测入口未展开答题流:{opened}")
            if "收起小测" not in report[label + "_open"]["toggleText"]:
                failures.append(f"{label} 展开后入口状态文案不清楚:{report[label + '_open']}")

            if label == "mobile390":
                # 答一题后收起/再开：题目状态不因隐藏而丢失。
                page.click(".sq-opt")
                page.wait_for_timeout(300)
                page.click("#sqToggle")
                page.wait_for_timeout(100)
                page.click("#sqToggle")
                page.wait_for_timeout(150)
                kept = page.evaluate("""() => ({
                  prog:document.getElementById('sqProg')?.textContent||'',
                  checked:!!document.querySelector('.sq-opt[aria-checked="true"]'),
                  opts:[...document.querySelectorAll('.sq-opt')].filter(e=>e.checkVisibility()).length})""")
                if kept["prog"] != "第 2/8 题" or kept["opts"] != 3:
                    failures.append(f"小测收起再开后答题状态丢失:{kept}")

                # 页内目录必须展开小测再直达。
                page.evaluate("document.getElementById('sqToggle').click()")  # 先收起
                page.wait_for_timeout(80)
                page.evaluate("document.querySelector('#view-oracle [data-toc-target=sqCard]').click()")
                page.wait_for_timeout(700)
                jump = page.evaluate("""() => ({
                  exp:document.getElementById('sqToggle').getAttribute('aria-expanded'),
                  active:document.activeElement.id||document.activeElement.tagName,
                  y:document.getElementById('sqCard').getBoundingClientRect().y,
                  cue:document.getElementById('sqCard').getAttribute('data-scroll-cue')||''})""")
                if jump["exp"] != "true" or jump["active"] != "sqCard" or jump["y"] > 260 or "在这里" not in jump["cue"]:
                    failures.append(f"目录直达小测未先展开/聚焦:{jump}")

                # 掷筊主路径不回退。
                page.fill("#orText", "要不要主动找他")
                page.click("#orSubmit")
                page.wait_for_timeout(1150)
                oracle = page.evaluate("""() => ({
                  text:(document.getElementById('orResult').innerText||''),
                  jiao:document.querySelectorAll('#orResult .jiao').length})""")
                if len(oracle["text"]) < 10:
                    failures.append(f"掷筊结果链路退化:{oracle}")
            if errors:
                failures.append(f"{label} JS错误:{errors[:2]}")
            ctx.close()

        # 受邀深链/对对碰深链自动展开。
        for suffix, name in [("&sq=m", "peer"), ("&sqb=mf", "pair")]:
            ctx = browser.new_context(viewport={"width": 390, "height": 844}, locale="zh-CN")
            page = ctx.new_page()
            page.goto(BASE + "/?view=oracle" + suffix, wait_until="load")
            page.wait_for_selector("#sqToggle", timeout=10000)
            page.wait_for_timeout(1050)
            deep = page.evaluate(SNAP)
            deep["cardY"] = page.evaluate("document.getElementById('sqCard').getBoundingClientRect().y")
            deep["active"] = page.evaluate("document.activeElement.id||document.activeElement.tagName")
            report[name] = {
                "expanded": deep["expanded"], "visibleOpts": deep["visibleOpts"],
                "cardY": deep["cardY"], "active": deep["active"],
                "textHasPeer": "朋友" in (page.locator("#sqPanel").inner_text() if page.locator("#sqPanel").count() else "")}
            if deep["expanded"] != "true" or deep["bodyHidden"] or deep["visibleOpts"] != 3:
                failures.append(f"{name} 深链未自动展开小测:{deep}")
            if deep["cardY"] < 0 or deep["cardY"] > 260 or deep["active"] != "sqCard":
                failures.append(f"{name} 深链未把小测带到眼前/焦点:{deep}")
            ctx.close()
        browser.close()
finally:
    srv.terminate()

print("round204", json.dumps(report, ensure_ascii=False, indent=2))
if failures:
    print("probe_round204_oracle_quiz_progressive FAIL")
    for failure in failures:
        print(" -", failure)
    sys.exit(1)
print("probe_round204_oracle_quiz_progressive PASS: 小测收得起、打得开、深链直达、掷筊不回退")
