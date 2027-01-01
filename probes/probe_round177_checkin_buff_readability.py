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

SEED = """(dim, n) => {
  localStorage.clear();
  const now = new Date();
  const iso = now.getFullYear() + '-' + String(now.getMonth() + 1).padStart(2, '0') +
    '-' + String(now.getDate()).padStart(2, '0');
  localStorage.setItem('checkin:' + iso, '顺顺签');
  localStorage.setItem('checkinBuff:' + iso, JSON.stringify({d: dim, n}));
}"""

MEASURE = """() => ({
  ox: document.documentElement.scrollWidth - innerWidth,
  note: document.querySelector('.dim-buff-note')?.innerText || '',
  noteVisible: !!document.querySelector('.dim-buff-note')?.offsetParent,
  buffs: Array.from(document.querySelectorAll('.dim-buff')).map(e => ({
    txt:e.innerText, aria:e.getAttribute('aria-label'), role:e.getAttribute('role')})),
  bars: Array.from(document.querySelectorAll('.dim-bar')).map(e => ({
    cls:e.className, w:e.getBoundingClientRect().width, h:e.getBoundingClientRect().height,
    nameH:e.querySelector('.dim-name')?.getBoundingClientRect().height || 0,
    nameW:e.querySelector('.dim-name')?.getBoundingClientRect().width || 0,
    trackW:e.querySelector('.dim-track')?.getBoundingClientRect().width || 0}))
})"""

def open_page(ctx, label):
    page = ctx.new_page()
    errors = []
    page.on("pageerror", lambda e: errors.append(str(e)))
    page.goto(f"{BASE}?r177={label}", wait_until="domcontentloaded")
    page.wait_for_timeout(900)
    page.click("#dailyGenericReveal")
    page.wait_for_selector(".dim-bar", timeout=15000)
    page.wait_for_timeout(1000)
    return page, errors

try:
    with sync_playwright() as p:
        browser = p.chromium.launch(headless=True)
        for dim in ("感情", "做事", "钱袋"):
            ctx = browser.new_context(viewport={"width": 320, "height": 568},
                service_workers="block", locale="zh-CN", timezone_id="Asia/Shanghai")
            ctx.add_init_script(f"({SEED})({dim!r}, 2)")
            page, errors = open_page(ctx, "320-" + dim)
            v = page.evaluate(MEASURE)
            print("320", dim, v)
            expected = f"这张签给今天的「{dim}」加了 2 点签力"
            if v["note"] != expected or not v["noteVisible"]:
                failures.append(f"320 {dim} 签力说明缺失或不准：{v}")
            if len(v["buffs"]) != 1 or v["buffs"][0]["txt"] != "+2" or \
                    f"给{dim}加2点" not in (v["buffs"][0]["aria"] or "") or \
                    v["buffs"][0]["role"] != "note":
                failures.append(f"320 {dim} 签力角标可访问名称异常：{v['buffs']}")
            if v["ox"] != 0 or any(b["nameH"] > 21 or b["nameW"] < 20 or b["trackW"] < 40 for b in v["bars"]):
                failures.append(f"320 {dim} 三维条仍折行/溢出：{v}")
            if errors:
                failures.append(f"320 {dim} JS错误：{errors[:2]}")
            ctx.close()

        for label, width, height, dark in [
            ("320nobuff", 320, 568, False),
            ("390buff", 390, 700, False),
            ("desktopbuff", 1280, 900, False),
            ("320dark", 320, 568, True),
        ]:
            ctx = browser.new_context(viewport={"width": width, "height": height},
                service_workers="block", locale="zh-CN", timezone_id="Asia/Shanghai",
                color_scheme="dark" if dark else "light")
            if "nobuff" not in label:
                ctx.add_init_script(f"({SEED})('做事', 1)")
            else:
                ctx.add_init_script("localStorage.clear()")
            page, errors = open_page(ctx, label)
            v = page.evaluate(MEASURE)
            print(label, v)
            if v["ox"] != 0 or any(b["nameH"] > 21 or b["trackW"] < 40 for b in v["bars"]):
                failures.append(f"{label} 三维条折行/溢出：{v}")
            if "nobuff" in label:
                if v["note"] or v["buffs"]:
                    failures.append(f"{label} 无抽签却出现假签力反馈：{v}")
            elif "这张签给今天的「做事」加了 1 点签力" != v["note"]:
                failures.append(f"{label} 签力说明缺失/不准：{v}")
            if errors:
                failures.append(f"{label} JS错误：{errors[:2]}")
            ctx.close()

        ctx = browser.new_context(viewport={"width": 320, "height": 568},
            service_workers="block", locale="zh-CN", timezone_id="Asia/Shanghai")
        ctx.add_init_script("""() => {
          localStorage.clear();
          const now = new Date();
          const iso = now.getFullYear() + '-' + String(now.getMonth() + 1).padStart(2, '0') +
            '-' + String(now.getDate()).padStart(2, '0');
          localStorage.setItem('checkinBuff:' + iso, JSON.stringify({d:'<img src=x onerror=alert(1)>',n:3}));
        }""")
        page, errors = open_page(ctx, "dirty")
        v = page.evaluate(MEASURE)
        print("dirty", v)
        if v["note"] or v["buffs"]:
            failures.append(f"dirty 脏签力键仍被渲染：{v}")
        ctx.close()
        browser.close()
finally:
    srv.kill()

if failures:
    print("probe_round177_checkin_buff_readability FAIL")
    for failure in failures:
        print(" -", failure)
    sys.exit(1)
print("probe_round177_checkin_buff_readability PASS: 签力因果可见，320px 三维条不折不溢")
