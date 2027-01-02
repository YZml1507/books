#!/usr/bin/env python3
"""R202：首页「目标、签册与分享」/「今日手账小卡」化繁为简。

钉住三件事：
1. 首层量化减负（高度/文本行数/字符较 R201 实测显著下降）；
2. 心情、轻目标、分享、签册、许愿、提醒、开运仍可达，不删功能；
3. R201 带路标记能穿过新增「手账件与仪式/更多手账」层级。
"""
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from probe_round126_progressive_account import start_server  # noqa: E402
from playwright.sync_api import sync_playwright  # noqa: E402

ROOT = Path(__file__).resolve().parents[1]
APP = (ROOT / "web/static/app.js").read_text(encoding="utf-8")
IDX = (ROOT / "web/static/index.html").read_text(encoding="utf-8")
CSS = (ROOT / "web/static/styles.css").read_text(encoding="utf-8")

failures = []
report = {}

if 'id="djMoreFold"' not in IDX or 'id="djMoreBody"' not in IDX:
    failures.append("静态结构缺 djMoreFold/djMoreBody")
if IDX.index('id="djTodayMore"') > IDX.index('id="djPersonalFold"'):
    failures.append("今日线索未排在更多手账收纳层开头")
if "ck-journal-more" not in APP or "ck-week-simple" not in APP:
    failures.append("app.js 缺手账件与仪式/本周简层结构")
if "手账件与仪式" not in APP or "更多手账" not in IDX:
    failures.append("统一收纳入口文案缺失")
if "本周节奏" in APP or "我的手账件</div>" in APP:
    failures.append("旧分组说明仍残留在首层")
for needle in [
    "#djTodayBody>.daily-meta",
    ".ck-journal-more .ck-album>summary",
    "#djMoreBody .dj-fold>summary",
    "#djTodayTitle{display:none;}",
]:
    if needle not in CSS:
        failures.append(f"R202 CSS 缺 {needle}")

INIT = """
const d=new Date(),iso=d.getFullYear()+'-'+String(d.getMonth()+1).padStart(2,'0')+'-'+String(d.getDate()).padStart(2,'0');
localStorage.setItem('xmguest','1');localStorage.setItem('welcomed','1');
localStorage.setItem('birthdayGifted','1');localStorage.setItem('dailyRevealed:'+iso,'1');
localStorage.setItem('checkin:'+iso,'摸鱼运');
"""

SNAP = """
() => {
 const vis=e=>!!e && e.checkVisibility && e.checkVisibility();
 const ck=document.querySelector('#dailyCheckin .ck-journal');
 const dj=document.getElementById('dailyJournal');
 const hostText=h=>h?(h.innerText||''):'';
 const txt=hostText(dj);
 return {
  ox:Math.max(0,document.documentElement.scrollWidth-document.documentElement.clientWidth),
  ckH:ck?Math.round(ck.getBoundingClientRect().height):0,
  ckText:hostText(ck),
  djH:dj?Math.round(dj.getBoundingClientRect().height):0,
  djText:txt,
  djLines:txt.split('\\n').filter(Boolean).length,
  djChars:txt.length,
  moodQ:vis(document.querySelector('#moodRow .mood-q')),
  moodBtns:[...document.querySelectorAll('#moodRow > .mood-b')].filter(vis).length,
  noble:(document.getElementById('dailyNoble')||{}).textContent||'',
  doTxt:(document.getElementById('dailyDo')||{}).textContent||'',
  tomorrow:vis(document.getElementById('dailyTomorrow')),
  tomorrowTxt:(document.getElementById('dailyTomorrow')||{}).textContent||'',
  moreVisible:vis(document.getElementById('djMoreFold')),
  moreOpen:!!document.getElementById('djMoreFold')?.open,
  clueVisible:vis(document.getElementById('djTodayMore')),
  personalVisible:vis(document.getElementById('djPersonalFold')),
  luckyVisible:vis(document.getElementById('djLuckyFold')),
  goalEdit:vis(document.querySelector('.ck-goal-edit')),
  questBtn:vis(document.getElementById('wqDone')),
  shareBtn:vis(document.getElementById('checkinShare')),
  journalMore:vis(document.querySelector('.ck-journal-more')),
  journalMoreOpen:!!document.querySelector('.ck-journal-more')?.open,
  remind:vis(document.getElementById('checkinRemind')),
  album:[...document.querySelectorAll('.ck-journal-more .ck-album summary')].filter(vis).map(x=>x.innerText.trim()),
  wishVisible:vis(document.querySelector('.ck-wish')),
  wishOpen:!!document.querySelector('.ck-wish')?.open,
  cue:!!document.querySelector('.scroll-target-hit'),
  cueText:(document.querySelector('.scroll-target-hit')||{getAttribute:()=>''}).getAttribute('data-scroll-cue')||'',
  active:(document.activeElement||{}).id||''
 }
}
"""


def open_revealed(ctx, base):
    page = ctx.new_page()
    errors = []
    page.on("pageerror", lambda e: errors.append(str(e)))
    page.goto(base, wait_until="load")
    page.wait_for_selector("#dailyCheckin .ck-journal", state="attached", timeout=15000)
    page.wait_for_function("() => { const n=document.getElementById('dailyNoble'); return n && n.textContent.trim() && n.textContent.trim() !== '—'; }", timeout=15000)
    page.wait_for_timeout(500)
    return page, errors


srv, BASE = start_server()
try:
    with sync_playwright() as p:
        browser = p.chromium.launch(headless=True)

        # 390 宽：两块首层量化与功能可达。
        ctx = browser.new_context(viewport={"width": 390, "height": 844}, locale="zh-CN")
        ctx.add_init_script(INIT)
        page, errors = open_revealed(ctx, BASE)

        page.click("#dailyCheckin .ck-journal > summary")
        page.wait_for_timeout(200)
        ck0 = page.evaluate(SNAP)
        report["ck_first390"] = {k: ck0[k] for k in ("ckH", "ckText")}
        if ck0["ckH"] > 360:
            failures.append(f"目标签册首层高度未显著下降：{ck0['ckH']}")
        if len(ck0["ckText"]) > 100:
            failures.append(f"目标签册首层文本仍过长：{len(ck0['ckText'])}")
        for hidden_bit in ["小满的签册", "许愿瓶，写个愿望", "烦恼粉碎机", "写给未来的自己", "打开铺子时提醒我"]:
            if hidden_bit in ck0["ckText"]:
                failures.append(f"目标签册首层仍直接露出低频件：{hidden_bit}")
        if not ck0["goalEdit"] or not ck0["journalMore"]:
            failures.append("轻目标或手账件入口不可见")
        if not ck0["shareBtn"]:
            failures.append("主分享动作不在首层")

        page.click(".ck-journal-more > summary")
        page.wait_for_timeout(200)
        ck1 = page.evaluate(SNAP)
        report["ck_more390"] = {"open": ck1["journalMoreOpen"], "album": ck1["album"], "remind": ck1["remind"]}
        if not ck1["journalMoreOpen"] or not ck1["remind"]:
            failures.append("打开提醒没有收进且不能从手账件入口抵达")
        if not any("签册" in x for x in ck1["album"]):
            failures.append(f"签册不可达：{ck1['album']}")
        if not ck1["wishVisible"]:
            failures.append("许愿瓶不可达")

        # R201：目标埋进新增层级后，带路仍要自动展开并亮出。
        page.evaluate("() => _flashScrollTarget(document.querySelector('.ck-wish'), '↓ 许愿瓶在这里')")
        page.wait_for_timeout(180)
        ck2 = page.evaluate(SNAP)
        report["ck_cue390"] = {"wishOpen": ck2["wishOpen"], "cue": ck2["cue"], "cueText": ck2["cueText"]}
        if not ck2["wishOpen"] or not ck2["cue"] or "许愿瓶" not in ck2["cueText"]:
            failures.append("带路标记未穿过手账件与仪式层级")

        page.click("#dailyJournal > summary")
        page.wait_for_timeout(250)
        dj0 = page.evaluate(SNAP)
        report["dj_first390"] = {
            "h": dj0["djH"], "lines": dj0["djLines"], "chars": dj0["djChars"],
            "tomorrow": dj0["tomorrowTxt"], "text": dj0["djText"]}
        if dj0["djH"] > 500:
            failures.append(f"今日手账首层高度未显著下降：{dj0['djH']}")
        if dj0["djLines"] > 20 or dj0["djChars"] > 170:
            failures.append(f"今日手账首层信息仍过密：{dj0['djLines']}行/{dj0['djChars']}字")
        if not dj0["moodQ"] or dj0["moodBtns"] != 4:
            failures.append(f"四枚心情钮不完整：{dj0['moodBtns']}")
        if dj0["noble"] in ("", "—") or dj0["doTxt"] in ("", "—"):
            failures.append("贵人/宜忌首层数据未填")
        if not dj0["tomorrow"] or len(dj0["tomorrowTxt"]) > 32:
            failures.append(f"明天钩子不可见或过长：{dj0['tomorrowTxt']}")
        for buried in ["心情历与周复盘", "今日线索", "给你的专属提醒", "铺子动态与收集", "开运小物与分享"]:
            if buried in dj0["djText"]:
                failures.append(f"更多手账内容仍漏在首层：{buried}")

        page.click("#moodRow > .mood-b[data-m='2']")
        page.wait_for_timeout(180)
        mood_txt = page.evaluate("() => (document.getElementById('moodAns')||{}).textContent || ''")
        mood_active = page.evaluate("() => (document.activeElement||{}).dataset ? document.activeElement.dataset.m : ''")
        if not mood_txt.startswith("记下了。") or mood_active != "2":
            failures.append(f"心情反馈/焦点回归退化：{mood_txt} active={mood_active}")

        # 更多手账内部三层入口仍可达；开运/分享和晒明天穿搭不删。
        page.click("#djMoreFold > summary")
        page.wait_for_timeout(150)
        dj1 = page.evaluate(SNAP)
        if not dj1["clueVisible"] or not dj1["personalVisible"] or not dj1["luckyVisible"]:
            failures.append("更多手账打开后线索/专属/开运入口不可见")
        if "心情历与周复盘" not in dj1["djText"]:
            failures.append("心情周记未收进更多手账或不可达")
        page.click("#djLuckyFold > summary")
        page.wait_for_timeout(150)
        lucky = page.evaluate("""() => ({
          wap:!!document.getElementById('dailyWap')?.checkVisibility(),
          share:!!document.getElementById('shareDaily')?.checkVisibility(),
          tomorrowShare:!!document.getElementById('dailyTomorrowShare')?.checkVisibility(),
          shareParent:(document.getElementById('dailyTomorrowShare')?.closest('#djLuckyBody') ? 'lucky' : 'other')
        })""")
        report["lucky390"] = lucky
        if not lucky["wap"] or not lucky["share"]:
            failures.append("开运图/分享图不可达")
        if lucky["shareParent"] != "lucky":
            failures.append("晒明天穿搭未归入开运与分享层")

        if dj0["ox"] != 0:
            failures.append(f"390 横向溢出：{dj0['ox']}")
        if errors:
            failures.append(f"390 JS错误：{errors[:2]}")
        ctx.close()

        # 320 深色：简化不是裁功能，窄屏也不能溢出；核心动作仍完整。
        ctx = browser.new_context(viewport={"width": 320, "height": 700}, locale="zh-CN", color_scheme="dark")
        ctx.add_init_script(INIT)
        page, errors = open_revealed(ctx, BASE)
        page.click("#dailyJournal > summary")
        page.click("#dailyCheckin .ck-journal > summary")
        page.wait_for_timeout(250)
        s320 = page.evaluate(SNAP)
        report["narrow320dark"] = {
            "ox": s320["ox"], "djH": s320["djH"], "ckH": s320["ckH"],
            "moodBtns": s320["moodBtns"], "tomorrow": s320["tomorrowTxt"]}
        if s320["ox"] != 0:
            failures.append(f"320深色横向溢出：{s320['ox']}")
        if s320["moodBtns"] != 4 or not s320["tomorrow"]:
            failures.append("320深色心情/明天钩子缺失")
        if s320["djH"] > 530 or s320["ckH"] > 390:
            failures.append(f"320深色首层过高：dj={s320['djH']} ck={s320['ckH']}")
        if errors:
            failures.append(f"320深色 JS错误：{errors[:2]}")
        ctx.close()
        browser.close()
finally:
    srv.terminate()

print("round202", json.dumps(report, ensure_ascii=False, indent=2))
if failures:
    print("probe_round202_journal_simplification FAIL")
    for failure in failures:
        print(" -", failure)
    sys.exit(1)
print("probe_round202_journal_simplification PASS: 首层显著减负，核心动作与低频功能分层可达")
