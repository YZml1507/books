#!/usr/bin/env python3
"""R203：塔罗首层一个主动作，次级玩法按请求展开。"""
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
    'id="tarotMoreBtn"', 'id="tarotMoreBody"',
    'tr-quick-btn tr-quick-primary', 'tr-quick-btn tr-quick-secondary',
    '大众占卜、自定义牌阵和牌册',
]:
    if needle not in IDX:
        failures.append(f"index 缺 {needle}")
for needle in ['function _tarotMoreOpen', "on('tarotMoreBtn'", '_tarotMoreOpen(true);']:
    if needle not in APP:
        failures.append(f"app.js 缺 {needle}")
for needle in [
    '.tr-quick-btn.tr-quick-primary{grid-column:1 / -1',
    '.tarot-more-btn[aria-expanded="true"]>.ui-icon',
    '.tarot-more-body[hidden]{display:none!important;}',
    '.tarot-landing-cta',
]:
    if needle not in CSS:
        failures.append(f"CSS 缺 {needle}")
if IDX.index('id="trPickPanel"') > IDX.index('id="tarotMore"'):
    failures.append("自己抽面板未保持在更多玩法前")
if IDX.index('id="tarotMore"') > IDX.index('id="trResult"'):
    failures.append("更多玩法入口未保持在结果区前")

SNAP = r"""
() => {
 const vis=e=>!!e && e.checkVisibility && e.checkVisibility();
 const R=e=>{if(!e)return null;const r=e.getBoundingClientRect();
   return {x:r.x,y:r.y,b:r.bottom,w:r.width,h:r.height,vis:vis(e),text:(e.innerText||'').trim()};};
 const q1=document.getElementById('trQ1'), q3=document.getElementById('trQ3'),
   qp=document.getElementById('trQPick'), more=document.getElementById('tarotMoreBtn'),
   body=document.getElementById('tarotMoreBody');
 return {
  ox:Math.max(0,document.documentElement.scrollWidth-document.documentElement.clientWidth),
  q1:R(q1),q3:R(q3),qp:R(qp),more:R(more),
  expanded:more?more.getAttribute('aria-expanded'):'',
  moreBodyHidden:!!(body&&body.hidden),
  secondaryVisible:[...document.querySelectorAll('#pileBlock,.pro-drawer.tarot-disclosure,#tarotAlbumDrawer')].filter(vis).length,
  firstActionCount:[q1,q3,qp,more].filter(vis).length,
  resultTop:(document.getElementById('trResult')||{getBoundingClientRect:()=>({top:9999})}).getBoundingClientRect().top,
  landingCta:(document.querySelector('.tarot-landing-cta')||{}).textContent||'',
  pickBeforeMore:!!(document.getElementById('trPickPanel')&&document.getElementById('tarotMore')&&
    (document.getElementById('trPickPanel').compareDocumentPosition(document.getElementById('tarotMore')) & Node.DOCUMENT_POSITION_FOLLOWING)),
  errorsText:document.body.innerText.slice(0,100)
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
                viewport={"width": width, "height": height},
                locale="zh-CN", color_scheme="dark" if dark else "light")
            page = ctx.new_page()
            errors = []
            page.on("pageerror", lambda e: errors.append(str(e)))
            page.goto(BASE + "/?view=tarot", wait_until="load")
            page.wait_for_selector("#trQ1", state="visible", timeout=15000)
            page.wait_for_timeout(1200)
            st = page.evaluate(SNAP)
            report[label] = st
            if st["ox"] != 0:
                failures.append(f"{label} 横向溢出:{st['ox']}")
            if st["firstActionCount"] != 4 or st["secondaryVisible"] != 0:
                failures.append(f"{label} 首层动作/次级收纳错误:{st}")
            if not st["expanded"] == "false" or not st["moreBodyHidden"]:
                failures.append(f"{label} 更多玩法初始未闭合:{st}")
            if not st["q1"] or not st["q3"] or not st["qp"]:
                failures.append(f"{label} 快捷抽牌按钮缺失:{st}")
            else:
                if st["q1"]["w"] < st["q3"]["w"] * 1.7 or st["q1"]["y"] >= st["q3"]["y"]:
                    failures.append(f"{label} 抽一张未形成明确主动作:{st}")
                if min(st["q1"]["h"], st["q3"]["h"], st["qp"]["h"]) < 44:
                    failures.append(f"{label} 抽牌按钮触控高度不足:{st}")
            if not st["pickBeforeMore"]:
                failures.append(f"{label} 自己抽面板顺序错误:{st}")
            if st["resultTop"] > 490:
                failures.append(f"{label} 结果/参考牌仍被次级入口压后:{st['resultTop']}")
            if "点上面" not in st["landingCta"]:
                failures.append(f"{label} 参考牌轻提示缺失:{st['landingCta']}")

            page.click("#tarotMoreBtn")
            page.wait_for_timeout(160)
            opened = page.evaluate(SNAP)
            report[label + "_open"] = {
                "expanded": opened["expanded"],
                "secondaryVisible": opened["secondaryVisible"],
                "moreBodyHidden": opened["moreBodyHidden"]}
            if opened["expanded"] != "true" or opened["secondaryVisible"] != 3:
                failures.append(f"{label} 更多玩法打开后三项不可达:{opened}")

            # 三个真实链路仍可达：大众占卜、高级牌阵、牌册。
            page.click("#pileBlock summary")
            page.click('[data-ptopic="love"]')
            page.wait_for_timeout(150)
            pile = page.evaluate("""() => ({
              row:!!document.getElementById('pileRow')?.checkVisibility(),
              cards:document.querySelectorAll('.pile-card').length})""")
            if not pile["row"] or pile["cards"] != 3:
                failures.append(f"{label} 大众占卜链路退化:{pile}")
            page.evaluate("""() => {
              const d=[...document.querySelectorAll('.tarot-disclosure')]
                .find(x=>x!==document.querySelector('#pileBlock')&&x!==document.querySelector('#tarotAlbumDrawer'));
              if(d)d.open=true;
            }""")
            adv = page.evaluate("""() => ({
              submit:!!document.getElementById('trSubmit')?.checkVisibility(),
              seed:!!document.getElementById('tr_seed')?.checkVisibility()})""")
            if not adv["submit"] or not adv["seed"]:
                failures.append(f"{label} 自定义牌阵链路退化:{adv}")
            page.evaluate("document.getElementById('tarotAlbumDrawer').open=true")
            page.wait_for_timeout(350)
            album = page.evaluate("() => !!document.getElementById('tarotAlbum')?.checkVisibility()")
            if not album:
                failures.append(f"{label} 我的牌册链路退化")

            if label == "mobile390":
                # 主链路：抽一张结果仍真实渲染；自己抽面板在更多玩法前出现。
                page.click("#trQ1")
                page.wait_for_selector(".tarot-result-card", timeout=15000)
                if not page.evaluate("() => !!document.querySelector('#trResult .tarot-result-card')"):
                    failures.append("抽一张结果未渲染")
                page.evaluate("() => { document.getElementById('trQPick').click(); }")
                page.wait_for_timeout(250)
                pick = page.evaluate("""() => ({
                  visible:!!document.getElementById('trPickPanel')?.checkVisibility(),
                  beforeMore:(document.getElementById('trPickPanel').getBoundingClientRect().top <
                              document.getElementById('tarotMore').getBoundingClientRect().top)})""")
                if not pick["visible"] or not pick["beforeMore"]:
                    failures.append(f"自己抽面板位置/可见性退化:{pick}")
            if errors:
                failures.append(f"{label} JS错误:{errors[:2]}")
            ctx.close()
        browser.close()
finally:
    srv.terminate()

print("round203", json.dumps(report, ensure_ascii=False, indent=2))
if failures:
    print("probe_round203_tarot_progressive FAIL")
    for failure in failures:
        print(" -", failure)
    sys.exit(1)
print("probe_round203_tarot_progressive PASS: 主动作清楚，次级玩法收得起也达得到")
