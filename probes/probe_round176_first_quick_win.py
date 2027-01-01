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

GEOM_JS = """() => {
  const r = (sel) => {
    const el = document.querySelector(sel);
    if (!el) return null;
    const q = el.getBoundingClientRect();
    return {t:q.top,b:q.bottom,x:q.left,w:q.width,h:q.height};
  };
  const first = document.querySelector('#dailyCheckin .checkin-opt');
  const mantra = document.querySelector('#dailyMantra');
  return {
    scrollY,
    ox: document.documentElement.scrollWidth - innerWidth,
    score: r('#dailyScore'), say:r('.xm-say'), checkin:r('#dailyCheckin'),
    first:r('#dailyCheckin .checkin-opt'), nudge:r('#dailyPersonalize'),
    flow:r('.daily-flow-lines'), nav:r('.bottom-nav'),
    mainDisplay:getComputedStyle(document.querySelector('.daily-main')).display,
    firstH:first ? first.offsetHeight : 0,
    checkinBeforeMantra:first && mantra ? !!(first.compareDocumentPosition(mantra) & Node.DOCUMENT_POSITION_FOLLOWING) : false,
    nudgeText:document.querySelector('#dailyPersonalize')?.innerText || ''
  };
}"""

with sync_playwright() as p:
    browser = p.chromium.launch(headless=True)
    for label, width, height, dark in [
        ("narrow320", 320, 568, False),
        ("short390", 390, 700, False),
        ("mobile390", 390, 844, True),
    ]:
        ctx = browser.new_context(
            viewport={"width": width, "height": height}, service_workers="block",
            locale="zh-CN", color_scheme="dark" if dark else "light")
        ctx.add_init_script("localStorage.clear()")
        page = ctx.new_page()
        errors = []
        page.on("pageerror", lambda e: errors.append(str(e)))
        page.goto(f"{BASE}?r176={label}", wait_until="domcontentloaded")
        page.wait_for_timeout(800)
        page.click("#dailyGenericReveal")
        page.wait_for_selector("#dailyCheckin .checkin-opt", timeout=15000)
        page.wait_for_timeout(1100)
        v = page.evaluate(GEOM_JS)
        print(label, v)
        if errors:
            failures.append(f"{label} JS错误：{errors[:2]}")
        if v["ox"] != 0:
            failures.append(f"{label} 横向溢出：{v['ox']}")
        if not (v["score"]["t"] < v["say"]["t"] < v["checkin"]["t"] < v["flow"]["t"]):
            failures.append(f"{label} 主答案/抽签/次要读数视觉顺序错误：{v}")
        if not v["checkinBeforeMantra"]:
            failures.append(f"{label} DOM/键盘顺序仍把次要读数放在抽签前：{v}")
        if v["nav"] and v["first"]["b"] > v["nav"]["t"] - 8:
            failures.append(f"{label} 第一张签未完整露出：first={v['first']} nav={v['nav']}")
        if v["nudge"] and v["nudge"]["t"] < v["checkin"]["b"] - 1:
            failures.append(f"{label} 补生日提示仍挡住抽签：{v}")
        if label == "narrow320" and v["firstH"] != 62:
            failures.append(f"{label} 窄屏牌背未按 R176 收紧：{v['firstH']}")
        if label == "narrow320":
            first = page.locator("#dailyCheckin .checkin-opt").first
            first.click()
            page.wait_for_timeout(650)
            click = page.evaluate("""() => ({
              picked:!!document.querySelector('.checkin-opt.picked'),
              locked:document.querySelectorAll('.checkin-opt.ck-lock').length,
              saved:Object.keys(localStorage).some(k => k.startsWith('checkin:')),
              fx:document.querySelector('#checkinFx')?.innerText || '',
              ox:document.documentElement.scrollWidth-innerWidth
            })""")
            print(label + "-click", click)
            if not (click["picked"] and click["locked"] == 3 and click["saved"] and len(click["fx"]) > 10):
                failures.append(f"{label} 首签点击/锁定/奖励反馈异常：{click}")
            page.click("#dailyPersonalizeGo")
            page.wait_for_timeout(350)
            ask = page.evaluate("() => ({hidden:document.getElementById('dailyAsk')?.hidden,active:document.activeElement?.dataset?.k})")
            print(label + "-nudge", ask)
            if ask["hidden"] or ask["active"] != "y":
                failures.append(f"{label} 后置补生日入口失效：{ask}")
        ctx.close()

    ctx = browser.new_context(viewport={"width": 1280, "height": 900}, service_workers="block", locale="zh-CN")
    ctx.add_init_script("localStorage.clear()")
    page = ctx.new_page()
    errors = []
    page.on("pageerror", lambda e: errors.append(str(e)))
    page.goto(f"{BASE}?r176=desktop", wait_until="domcontentloaded")
    page.wait_for_timeout(800)
    page.click("#dailyGenericReveal")
    page.wait_for_selector("#dailyCheckin .checkin-opt", timeout=15000)
    page.wait_for_timeout(900)
    v = page.evaluate(GEOM_JS)
    print("desktop", v)
    if errors:
        failures.append(f"desktop JS错误：{errors[:2]}")
    if v["mainDisplay"] != "flex":
        failures.append(f"desktop daily-main 布局被改乱：{v['mainDisplay']}")
    if not (v["checkin"]["t"] < v["flow"]["t"] and v["first"]["b"] < 900):
        failures.append(f"desktop 抽签顺序/首屏可见性异常：{v}")
    ctx.close()
    browser.close()
srv.kill()

if failures:
    print("probe_round176_first_quick_win FAIL")
    for failure in failures:
        print(" -", failure)
    sys.exit(1)
print("probe_round176_first_quick_win PASS: 首拆后第一张签在移动首屏可见可点，DOM/键盘顺序一致")
