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

CLOSERS = [
    "明天想来时再挑一张", "明天也欢迎来坐坐", "小满明天也在这儿",
    "明天想求点什么，再来挑", "今天先到这里，明天见", "明天有空再来挑一张",
    "明天见",
]

MEASURE = """() => {
  const fx = document.querySelector('#checkinFx');
  const main = document.querySelector('.ck-fb-main');
  const close = document.querySelector('.ck-fb-close');
  const fr = fx?.getBoundingClientRect();
  const cr = close?.getBoundingClientRect();
  const ae = document.activeElement;
  return {
    fxText: fx?.innerText || '',
    mainText: main?.textContent || '',
    closeText: close?.textContent || '',
    closeH: cr?.height || 999,
    closeW: cr?.width || 999,
    closeRight: cr?.right || 99999,
    fxRight: fr?.right || 0,
    ox: document.documentElement.scrollWidth - innerWidth,
    activeClass: ae?.className || '',
    activeOpt: ae?.dataset?.opt || '',
    activeId: ae?.id || '',
    pickedOpt: document.querySelector('.checkin-opt.picked')?.dataset.opt || '',
    scrollY
  };
}"""

PATCH = """(closer) => {
  window.checkinFeedbackParts = function () {
    return {
      nick: '',
      body: '短暂停一下，回来再把手上的事收好',
      closer: closer
    };
  };
}"""

def open_case(browser, label, width, height, dark, closer):
    ctx = browser.new_context(
        viewport={"width": width, "height": height}, service_workers="block",
        locale="zh-CN", timezone_id="Asia/Shanghai",
        color_scheme="dark" if dark else "light")
    page = ctx.new_page()
    errors = []
    page.on("pageerror", lambda e: errors.append(str(e)))
    page.goto(f"{BASE}?r181={label}", wait_until="domcontentloaded")
    page.wait_for_timeout(700)
    page.click("#dailyGenericReveal")
    page.wait_for_selector("#dailyCheckin .checkin-opt", timeout=15000)
    page.evaluate(PATCH, closer)
    page.click("#dailyCheckin .checkin-opt")
    page.wait_for_timeout(1400)
    v = page.evaluate(MEASURE)
    print(label, v)
    if errors:
        failures.append(f"{label} JS错误：{errors[:2]}")
    if not v["mainText"].endswith("。"):
        failures.append(f"{label} 主句未补句号：{v['mainText']}")
    if "　" in v["fxText"]:
        failures.append(f"{label} 仍用全角空格拼接：{v['fxText']}")
    if v["closeText"] != closer:
        failures.append(f"{label} 收口短语不符：{v['closeText']} != {closer}")
    if v["closeH"] > 22:
        failures.append(f"{label} 收口短语被拆成多行：height={v['closeH']} text={closer}")
    if v["closeRight"] > v["fxRight"] + 2 or v["ox"] != 0:
        failures.append(
            f"{label} 收口/页面溢出：closeRight={v['closeRight']} "
            f"fxRight={v['fxRight']} ox={v['ox']}")
    if v["activeOpt"] != v["pickedOpt"] or "picked" not in v["activeClass"]:
        failures.append(
            f"{label} 异步重渲后焦点不在已选签：active={v['activeClass']}/"
            f"{v['activeOpt']} picked={v['pickedOpt']}")
    return ctx, page

try:
    with sync_playwright() as p:
        browser = p.chromium.launch(headless=True)
        for i, closer in enumerate(CLOSERS):
            ctx, page = open_case(browser, f"320-c{i}", 320, 568, False, closer)
            if i == 0:
                mood = page.query_selector("#ckMoodNext")
                if not mood:
                    failures.append("320-c0 缺少心情接续钮")
                else:
                    before_sy = page.evaluate("scrollY")
                    page.focus("#ckMoodNext")
                    page.evaluate("""() => {
                      let key = '';
                      for (let i = 0; i < localStorage.length; i++) {
                        const k = localStorage.key(i);
                        if (k && k.indexOf('checkin:') === 0) { key = k.slice(8); break; }
                      }
                      renderCheckin(key);
                    }""")
                    v2 = page.evaluate(MEASURE)
                    print("320-c0-focus-id", v2)
                    if v2["activeId"] != "ckMoodNext":
                        failures.append(
                            f"ID控件重渲后焦点未恢复：{v2['activeId'] or v2['activeClass']}")
                    if abs(v2["scrollY"] - before_sy) > 2:
                        failures.append(
                            f"焦点恢复触发额外滚动：{before_sy} -> {v2['scrollY']}")
            ctx.close()

        for label, width, dark in [("390", 390, False), ("320dark", 320, True)]:
            ctx, page = open_case(browser, label, width, 700 if width == 390 else 568,
                                  dark, "明天想求点什么，再来挑")
            ctx.close()

        ctx = browser.new_context(
            viewport={"width": 320, "height": 568}, service_workers="block",
            locale="zh-CN", timezone_id="Asia/Shanghai")
        page = ctx.new_page()
        errors = []
        page.on("pageerror", lambda e: errors.append(str(e)))
        page.goto(f"{BASE}?r181=keyboard", wait_until="domcontentloaded")
        page.wait_for_timeout(700)
        page.click("#dailyGenericReveal")
        page.wait_for_selector("#dailyCheckin .checkin-opt", timeout=15000)
        page.wait_for_timeout(700)
        page.focus("#dailyCheckin .checkin-opt")
        page.keyboard.press("Enter")
        page.wait_for_timeout(1400)
        v = page.evaluate(MEASURE)
        print("320-keyboard", v)
        if errors:
            failures.append(f"320-keyboard JS错误：{errors[:2]}")
        if v["activeOpt"] != v["pickedOpt"] or "picked" not in v["activeClass"]:
            failures.append(
                f"键盘抽签异步重渲后焦点未留在已选签：active={v['activeClass']}/"
                f"{v['activeOpt']} picked={v['pickedOpt']}")
        ctx.close()
        browser.close()
finally:
    srv.kill()

if failures:
    print("probe_round181_checkin_feedback_continuity FAIL")
    for failure in failures:
        print(" -", failure)
    sys.exit(1)
print("probe_round181_checkin_feedback_continuity PASS: 回执句读完整、收口不拆行、重渲焦点恢复")
