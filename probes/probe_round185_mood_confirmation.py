import os
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
for _p in (ROOT, os.path.join(ROOT, "src")):
    if _p not in sys.path:
        sys.path.insert(0, _p)
from probes.probe_round126_progressive_account import start_server
from playwright.sync_api import sync_playwright

srv, BASE = start_server()
failures = []

SNAP = """() => ({
  ox: document.documentElement.scrollWidth - innerWidth,
  navTop: (() => { const n = document.querySelector('.bottom-nav');
    return n && getComputedStyle(n).display !== 'none'
      ? n.getBoundingClientRect().top : innerHeight; })(),
  active: {cls: document.activeElement?.className || '',
    m: document.activeElement?.dataset?.m || ''},
  ok: document.querySelector('#moodAns .mood-ans-ok')?.textContent.trim() || '',
  answer: document.getElementById('moodAns')?.textContent.trim() || '',
  ansBottom: document.getElementById('moodAns')?.getBoundingClientRect().bottom || 0,
  checks: [...document.querySelectorAll('#moodRow .mood-b')].map(e => {
    const c = e.querySelector('.mood-check');
    const use = c?.querySelector('use');
    return {m: e.dataset.m, on: e.classList.contains('on'),
      display: c ? getComputedStyle(c).display : 'missing',
      href: use?.getAttribute('href') || ''};
  })
})"""

def open_home(browser, label, width, height, dark=False):
    ctx = browser.new_context(
        viewport={"width": width, "height": height}, service_workers="block",
        locale="zh-CN", timezone_id="Asia/Shanghai",
        color_scheme="dark" if dark else "light")
    page = ctx.new_page()
    errors = []
    page.on("pageerror", lambda e: errors.append(str(e)))
    page.goto(f"{BASE}?r185={label}", wait_until="domcontentloaded")
    page.wait_for_timeout(700)
    page.click("#dailyGenericReveal")
    page.wait_for_selector("#dailyCheckin .checkin-opt", timeout=15000)
    page.click("#dailyCheckin .checkin-opt")
    page.wait_for_selector("#ckMoodNext", timeout=15000)
    page.wait_for_timeout(450)
    page.click("#ckMoodNext")
    page.wait_for_timeout(1200)
    return ctx, page, errors

try:
    with sync_playwright() as p:
        browser = p.chromium.launch(headless=True)
        for label, width, height, dark in [
            ("320", 320, 568, False), ("390", 390, 700, False),
            ("320dark", 320, 568, True), ("desktop", 1280, 900, False),
        ]:
            ctx, page, errors = open_home(browser, label, width, height, dark)
            target = page.locator("#moodRow .mood-b").nth(2)
            if label == "390":
                target.focus()
                page.keyboard.press("Enter")
            else:
                target.click()
            page.wait_for_timeout(1200)
            snap = page.evaluate(SNAP)
            stored = page.evaluate("localStorage.getItem('mood:' + todayIso())")
            print(label, {"snap": snap, "stored": stored, "errors": errors[:1]})
            if errors:
                failures.append(f"{label} JS错误：{errors[:2]}")
            if stored != "2" or snap["active"]["m"] != "2" or "mood-b" not in snap["active"]["cls"]:
                failures.append(f"{label} 落盘/焦点错误：stored={stored} active={snap['active']}")
            if snap["ok"] != "记下了。" or not snap["answer"].startswith("记下了。心情好"):
                failures.append(f"{label} 回执未先确认记录：{snap['answer']}")
            if snap["ansBottom"] > snap["navTop"] + 1:
                failures.append(f"{label} 回执被底栏遮住：{snap['ansBottom']} > {snap['navTop']}")
            if snap["ox"] != 0:
                failures.append(f"{label} 横向溢出：{snap['ox']}")
            if len(snap["checks"]) != 4:
                failures.append(f"{label} 心情钮缺失：{len(snap['checks'])}")
            else:
                for row in snap["checks"]:
                    want = "grid" if row["m"] == "2" else "none"
                    if row["display"] != want or row["href"] != "#i-check" or row["on"] != (row["m"] == "2"):
                        failures.append(f"{label} 勾选徽标状态错误：{row}")
            page.screenshot(path=f"/tmp/r185_{label}.png", full_page=False)
            ctx.close()

        # 解梦感受与首页共用同一选中语义：勾选徽标也必须出现。
        ctx = browser.new_context(viewport={"width": 320, "height": 700},
                                  service_workers="block", locale="zh-CN",
                                  timezone_id="Asia/Shanghai")
        page = ctx.new_page()
        errors = []
        page.on("pageerror", lambda e: errors.append(str(e)))
        page.goto(f"{BASE}?view=dream&r185=dream", wait_until="domcontentloaded")
        page.wait_for_timeout(700)
        page.fill("#dm_text", "梦见被人追着跑")
        page.click("#dmSubmit")
        page.wait_for_selector("#dmMoodRow .dm-mood-b", timeout=15000)
        btn = page.locator("#dmMoodRow .dm-mood-b").nth(2)
        btn.scroll_into_view_if_needed()
        btn.click()
        page.wait_for_timeout(900)
        dream = page.evaluate("""() => ({
          errors: 0,
          stored: localStorage.getItem('mood:dream:' + todayIso()),
          display: getComputedStyle(document.querySelector('#dmMoodRow .dm-mood-b.on .mood-check')).display,
          href: document.querySelector('#dmMoodRow .dm-mood-b.on .mood-check use')?.getAttribute('href') || '',
          ans: document.getElementById('dmMoodAns')?.textContent.trim() || ''
        })""")
        print("dream", dream, errors[:1])
        if errors or dream["stored"] != "2" or dream["display"] != "grid" or dream["href"] != "#i-check" or not dream["ans"].startswith("记下了"):
            failures.append(f"dream 勾选/记录确认错误：{dream} errors={errors[:1]}")
        page.screenshot(path="/tmp/r185_dream.png", full_page=False)
        ctx.close()
        browser.close()
finally:
    srv.kill()

if failures:
    print("probe_round185_mood_confirmation FAIL")
    for failure in failures:
        print(" -", failure)
    sys.exit(1)
print("probe_round185_mood_confirmation PASS: 回执先确认记下，选中态有本地SVG形状证据")
