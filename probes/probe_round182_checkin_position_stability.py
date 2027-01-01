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

ORDER = """() => [...document.querySelectorAll('#dailyCheckin .checkin-opt')]
  .map((e, i) => ({
    i, opt: e.dataset.opt,
    x: e.getBoundingClientRect().x,
    picked: e.classList.contains('picked'),
    locked: e.classList.contains('ck-lock')
  }))"""
STATE = """() => ({
  ox: document.documentElement.scrollWidth - innerWidth,
  picked: document.querySelectorAll('.checkin-opt.picked').length,
  locked: document.querySelectorAll('.checkin-opt.ck-lock').length,
  activeOpt: document.activeElement?.dataset?.opt || ''
})"""

def order_list(rows):
    return [r["opt"] for r in rows]

def open_page(browser, label, width, height, dark=False, random_value=None):
    ctx = browser.new_context(
        viewport={"width": width, "height": height}, service_workers="block",
        locale="zh-CN", timezone_id="Asia/Shanghai",
        color_scheme="dark" if dark else "light")
    if random_value is not None:
        ctx.add_init_script(f"Math.random = () => {random_value};")
    page = ctx.new_page()
    errors = []
    page.on("pageerror", lambda e: errors.append(str(e)))
    page.goto(f"{BASE}?r182={label}", wait_until="domcontentloaded")
    page.wait_for_timeout(700)
    page.click("#dailyGenericReveal")
    page.wait_for_selector("#dailyCheckin .checkin-opt", timeout=15000)
    page.wait_for_timeout(500)
    return ctx, page, errors

try:
    with sync_playwright() as p:
        browser = p.chromium.launch(headless=True)

        # 四个格位都亲手点一遍：翻面后整组顺序不得重排，picked 不得换格。
        for idx in range(4):
            label = f"320-pos{idx}"
            ctx, page, errors = open_page(browser, label, 320, 568)
            pre = page.evaluate(ORDER)
            pre_order = order_list(pre)
            page.evaluate("renderCheckin(todayIso())")
            page.wait_for_timeout(80)
            rerendered = page.evaluate(ORDER)
            if order_list(rerendered) != pre_order:
                failures.append(
                    f"{label} 未打卡重渲即洗牌：{pre_order} -> {order_list(rerendered)}")
            page.locator("#dailyCheckin .checkin-opt").nth(idx).click()
            page.wait_for_timeout(1400)
            post = page.evaluate(ORDER)
            state = page.evaluate(STATE)
            picked_rows = [r for r in post if r["picked"]]
            print(label, {"pre": pre_order, "post": order_list(post), "state": state})
            if errors:
                failures.append(f"{label} JS错误：{errors[:2]}")
            if order_list(post) != pre_order:
                failures.append(
                    f"{label} 翻面后整组顺序重排：{pre_order} -> {order_list(post)}")
            if len(picked_rows) != 1 or picked_rows[0]["i"] != idx:
                failures.append(
                    f"{label} picked 格位漂移：点击{idx}，结果{picked_rows}")
            if abs(picked_rows[0]["x"] - pre[idx]["x"]) > 8:
                failures.append(
                    f"{label} picked 横向位置漂移：{pre[idx]['x']} -> {picked_rows[0]['x']}")
            if state["ox"] != 0 or state["picked"] != 1 or state["locked"] != 3:
                failures.append(f"{label} 布局/锁定异常：{state}")
            # 冷回访（本页面会话顺序已消失）两次 reload 仍应 deterministic 稳定。
            page.reload(wait_until="domcontentloaded")
            page.wait_for_selector("#dailyCheckin .checkin-opt", timeout=8000)
            page.wait_for_timeout(200)
            once = order_list(page.evaluate(ORDER))
            page.reload(wait_until="domcontentloaded")
            page.wait_for_selector("#dailyCheckin .checkin-opt", timeout=8000)
            page.wait_for_timeout(200)
            twice = order_list(page.evaluate(ORDER))
            if once != twice:
                failures.append(f"{label} 已打卡冷回访顺序不稳定：{once} -> {twice}")
            ctx.close()

        # 不同“新打开”仍要有不同洗牌结果。用确定性 random 值消除测试随机性。
        orders = []
        for label, rv in [("open-low", 0.1), ("open-high", 0.9)]:
            ctx, page, errors = open_page(browser, label, 320, 568, random_value=rv)
            rows = page.evaluate(ORDER)
            orders.append(order_list(rows))
            print(label, order_list(rows))
            if errors:
                failures.append(f"{label} JS错误：{errors[:2]}")
            ctx.close()
        if len(set(tuple(x) for x in orders)) < 2:
            failures.append(f"新打开页面未重新洗牌：{orders}")

        # 390/深色/桌面各跑一次关键路径，防止宽度/主题把稳定顺序或布局打坏。
        for label, width, height, dark in [
            ("390", 390, 700, False), ("320dark", 320, 568, True),
            ("desktop", 1280, 900, False),
        ]:
            ctx, page, errors = open_page(browser, label, width, height, dark)
            pre = page.evaluate(ORDER)
            pre_order = order_list(pre)
            page.locator("#dailyCheckin .checkin-opt").nth(0).click()
            page.wait_for_timeout(1400)
            post = page.evaluate(ORDER)
            state = page.evaluate(STATE)
            print(label, {"pre": pre_order, "post": order_list(post), "state": state})
            if errors:
                failures.append(f"{label} JS错误：{errors[:2]}")
            if order_list(post) != pre_order or not post[0]["picked"]:
                failures.append(
                    f"{label} 顺序/picked漂移：{pre_order} -> {order_list(post)}")
            nav_shown = page.evaluate(
                "!!document.querySelector('.bottom-nav') && "
                "getComputedStyle(document.querySelector('.bottom-nav')).display !== 'none'")
            if state["ox"] != 0 or (label == "desktop" and nav_shown):
                failures.append(f"{label} 布局异常：state={state} nav={nav_shown}")
            ctx.close()
        browser.close()
finally:
    srv.kill()

if failures:
    print("probe_round182_checkin_position_stability FAIL")
    for failure in failures:
        print(" -", failure)
    sys.exit(1)
print("probe_round182_checkin_position_stability PASS: 翻面/重渲不重排，新打开仍随机，冷回访稳定")
