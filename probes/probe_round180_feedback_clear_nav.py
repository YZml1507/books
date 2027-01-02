import os
import sys
import time

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
for _p in (ROOT, os.path.join(ROOT, "src")):
    if _p not in sys.path:
        sys.path.insert(0, _p)
from probes.probe_round126_progressive_account import start_server
from playwright.sync_api import sync_playwright

srv, BASE = start_server()
failures = []

MEASURE = """() => {
  const fx = document.querySelector('#checkinFx');
  const nav = document.querySelector('.bottom-nav');
  const fr = fx?.getBoundingClientRect();
  const nr = nav?.getBoundingClientRect();
  const picked = document.querySelector('.checkin-opt.picked');
  return {
    scrollY,
    fxText: fx?.innerText || '',
    fxTop: fr?.top ?? -999,
    fxBottom: fr?.bottom ?? -999,
    navTop: nr?.top ?? innerHeight,
    navShown: !!nav && getComputedStyle(nav).display !== 'none',
    gap: (nr?.top ?? innerHeight) - (fr?.bottom ?? 0),
    picked: !!picked,
    locked: document.querySelectorAll('.checkin-opt.ck-lock').length,
    ox: document.documentElement.scrollWidth - innerWidth,
    scrollPad: getComputedStyle(document.documentElement).scrollPaddingBottom
  };
}"""

def delay_font(route):
    time.sleep(2.8)
    route.continue_()

try:
    with sync_playwright() as p:
        browser = p.chromium.launch(headless=True)
        for label, width, height, dark in [
            ("320", 320, 568, False),
            ("390", 390, 700, False),
            ("320dark", 320, 568, True),
        ]:
            ctx = browser.new_context(
                viewport={"width": width, "height": height}, service_workers="block",
                locale="zh-CN", timezone_id="Asia/Shanghai",
                color_scheme="dark" if dark else "light")
            page = ctx.new_page()
            errors = []
            page.on("pageerror", lambda e: errors.append(str(e)))
            # 慢字体路径是真实首访/冷缓存场景：swap 字体重排会在抽签后才落地。
            page.route("**/static/fonts/lxgw/*.woff2", delay_font)
            page.goto(f"{BASE}?r180={label}", wait_until="domcontentloaded")
            page.wait_for_timeout(900)
            page.click("#dailyGenericReveal")
            page.wait_for_selector("#dailyCheckin .checkin-opt", timeout=15000)
            page.wait_for_timeout(160)
            page.click("#dailyCheckin .checkin-opt")
            page.wait_for_timeout(3350)
            v = page.evaluate(MEASURE)
            print(label, v)
            if errors:
                failures.append(f"{label} JS错误：{errors[:2]}")
            if not v["picked"] or v["locked"] != 3:
                failures.append(f"{label} 抽签/锁定异常：{v}")
            if "签力 +" not in v["fxText"] or "顺手记个心情" not in v["fxText"]:
                failures.append(f"{label} 反馈内容缺失：{v['fxText']}")
            if v["ox"] != 0:
                failures.append(f"{label} 横向溢出：{v['ox']}")
            if not v["navShown"]:
                failures.append(f"{label} 移动底部导航未显示：{v}")
            if v["fxTop"] < -2 or v["fxBottom"] > v["navTop"] - 8:
                failures.append(
                    f"{label} 完整反馈未稳定在导航上方：top={v['fxTop']} "
                    f"bottom={v['fxBottom']} nav={v['navTop']} gap={v['gap']}")
            ctx.close()

        ctx = browser.new_context(viewport={"width": 1280, "height": 900},
            service_workers="block", locale="zh-CN", timezone_id="Asia/Shanghai")
        page = ctx.new_page()
        errors = []
        page.on("pageerror", lambda e: errors.append(str(e)))
        page.goto(f"{BASE}?r180=desktop", wait_until="domcontentloaded")
        page.wait_for_timeout(800)
        page.click("#dailyGenericReveal")
        page.wait_for_selector("#dailyCheckin .checkin-opt", timeout=15000)
        page.wait_for_timeout(800)
        page.click("#dailyCheckin .checkin-opt")
        page.wait_for_timeout(1000)
        v = page.evaluate(MEASURE)
        print("desktop", v)
        if errors:
            failures.append(f"desktop JS错误：{errors[:2]}")
        if v["navShown"]:
            failures.append(f"desktop 底部导航误显示：{v}")
        if v["ox"] != 0 or not v["picked"] or v["locked"] != 3:
            failures.append(f"desktop 抽签/布局异常：{v}")
        ctx.close()
        browser.close()
finally:
    srv.kill()

if failures:
    print("probe_round180_feedback_clear_nav FAIL")
    for failure in failures:
        print(" -", failure)
    sys.exit(1)
print("probe_round180_feedback_clear_nav PASS: 慢字体重排后抽签反馈仍完整高于底部导航")
