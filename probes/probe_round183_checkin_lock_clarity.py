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
LOCK_TOAST = '今天这张已经定下了，其余的明天会重新翻开'

SNAP = """() => ({
  q: document.getElementById('checkinQ')?.textContent.trim() || '',
  ox: document.documentElement.scrollWidth - innerWidth,
  fxBottom: document.querySelector('#checkinFx')?.getBoundingClientRect().bottom || 0,
  navTop: (() => { const n = document.querySelector('.bottom-nav');
    return n && getComputedStyle(n).display !== 'none'
      ? n.getBoundingClientRect().top : innerHeight; })(),
  picked: document.querySelector('.checkin-opt.picked')?.dataset.opt || '',
  lockCount: document.querySelectorAll('.checkin-opt.ck-lock').length,
  ariaLocks: document.querySelectorAll('.checkin-opt[aria-disabled="true"]').length,
  nativeDisabled: document.querySelectorAll('.checkin-opt[disabled]').length,
  activeCls: document.activeElement?.className || '',
  toasts: [...document.querySelectorAll('.toast-msg')].map(e => e.textContent.trim()),
  locks: [...document.querySelectorAll('.checkin-opt.ck-lock')].map(e => {
    const cs = getComputedStyle(e);
    return {
      opt: e.dataset.opt,
      label: e.getAttribute('aria-label') || '',
      opacity: cs.opacity,
      cursor: cs.cursor,
      subOpacity: getComputedStyle(e.querySelector('i')).opacity
    };
  })
})"""

def open_case(browser, label, width, height, dark=False):
    ctx = browser.new_context(
        viewport={"width": width, "height": height}, service_workers="block",
        locale="zh-CN", timezone_id="Asia/Shanghai",
        color_scheme="dark" if dark else "light")
    page = ctx.new_page()
    errors = []
    page.on("pageerror", lambda e: errors.append(str(e)))
    page.goto(f"{BASE}?r183={label}", wait_until="domcontentloaded")
    page.wait_for_timeout(700)
    page.click("#dailyGenericReveal")
    page.wait_for_selector("#dailyCheckin .checkin-opt", timeout=15000)
    page.wait_for_timeout(450)
    return ctx, page, errors

try:
    with sync_playwright() as p:
        browser = p.chromium.launch(headless=True)
        for label, width, height, dark in [
            ("320", 320, 568, False), ("390", 390, 700, False),
            ("320dark", 320, 568, True), ("desktop", 1280, 900, False),
        ]:
            ctx, page, errors = open_case(browser, label, width, height, dark)
            before_q = page.evaluate(
                "document.getElementById('checkinQ').textContent.trim()")
            before_aria = page.evaluate(
                "document.querySelectorAll('.checkin-opt[aria-disabled]').length")
            chosen = page.locator("#dailyCheckin .checkin-opt").nth(0)
            chosen_opt = chosen.get_attribute("data-opt")
            chosen.click()
            page.wait_for_timeout(1400)
            snap = page.evaluate(SNAP)
            print(label, {"beforeQ": before_q, "snap": snap, "errors": errors[:1]})
            if errors:
                failures.append(f"{label} JS错误：{errors[:2]}")
            if before_q.startswith("今天收下的签") or before_aria != 0:
                failures.append(f"{label} 未打卡提前锁定：q={before_q} aria={before_aria}")
            if not snap["q"].startswith("今天收下的签："):
                failures.append(f"{label} 打卡后问句未变状态句：{snap['q']}")
            if snap["picked"] != chosen_opt:
                failures.append(f"{label} picked变化：{chosen_opt} -> {snap['picked']}")
            if (snap["lockCount"] != 3 or snap["ariaLocks"] != 3 or
                    snap["nativeDisabled"] != 0):
                failures.append(
                    f"{label} 锁定语义错误：{snap['lockCount']}/"
                    f"{snap['ariaLocks']}/native{snap['nativeDisabled']}")
            for lock in snap["locks"]:
                if "今天已锁定，明天再翻" not in lock["label"]:
                    failures.append(f"{label} 锁定aria-label缺解释：{lock}")
                if lock["cursor"] != "not-allowed" or lock["opacity"] != "0.62":
                    failures.append(f"{label} 锁定视觉态错误：{lock}")
            if snap["ox"] != 0 or snap["fxBottom"] > snap["navTop"] + 1:
                failures.append(
                    f"{label} 布局/反馈遮挡：ox={snap['ox']} "
                    f"fx={snap['fxBottom']} nav={snap['navTop']}")

            # aria-disabled 的意义：键盘能发现它，Enter/点击会得到原因，
            # 但今日签绝不能被改写。
            before_saved = page.evaluate(
                "localStorage.getItem('checkin:' + todayIso())")
            lock_btn = page.locator("#dailyCheckin .checkin-opt.ck-lock").nth(0)
            lock_btn.focus()
            if "ck-lock" not in page.evaluate("document.activeElement.className"):
                failures.append(f"{label} 锁定签不可被键盘聚焦")
            page.keyboard.press("Enter")
            page.wait_for_timeout(350)
            after = page.evaluate(SNAP)
            after_saved = page.evaluate(
                "localStorage.getItem('checkin:' + todayIso())")
            if LOCK_TOAST not in after["toasts"]:
                failures.append(f"{label} Enter锁定签无解释toast：{after['toasts']}")
            if after_saved != before_saved or after["picked"] != chosen_opt:
                failures.append(
                    f"{label} 锁定签改写了结果：{before_saved}->{after_saved} "
                    f"picked={after['picked']}")
            page.screenshot(path=f"/tmp/r183_{label}.png", full_page=False)
            ctx.close()
        browser.close()
finally:
    srv.kill()

if failures:
    print("probe_round183_checkin_lock_clarity FAIL")
    for failure in failures:
        print(" -", failure)
    sys.exit(1)
print("probe_round183_checkin_lock_clarity PASS: 锁定可发现、有解释、不可换签且布局稳定")
