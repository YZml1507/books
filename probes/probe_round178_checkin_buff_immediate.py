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

MEASURE = """() => {
  const key = Object.keys(localStorage).find(k => k.startsWith('checkinBuff:'));
  const buff = key ? JSON.parse(localStorage.getItem(key) || 'null') : null;
  const fx = document.querySelector('.ck-buff-fx');
  const r = fx?.getBoundingClientRect();
  const nav = document.querySelector('.bottom-nav')?.getBoundingClientRect();
  const card = document.querySelector('.checkin-opt.picked .ck-buff');
  const identity = document.querySelector('.ck-identity');
  return {
    buff,
    fxText: fx?.textContent || '',
    fxVisible: !!fx && !!r && r.width > 0 && r.height > 0,
    fxInFeedback: !!(fx && fx.closest('#checkinFx')),
    fxBeforeIdentity: !!(fx && identity &&
      (fx.compareDocumentPosition(identity) & Node.DOCUMENT_POSITION_FOLLOWING)),
    fxInViewport: !!r && r.bottom > 0 && r.top < innerHeight,
    fxAboveNav: !!r && !!nav && nav.width > 0 ? r.bottom <= nav.top + 1 : true,
    fxSvg: fx?.querySelector('svg use')?.getAttribute('href') || '',
    cardText: card?.textContent || '',
    cardSvg: card?.querySelector('svg use')?.getAttribute('href') || '',
    note: document.querySelector('.dim-buff-note')?.textContent || '',
    ox: document.documentElement.scrollWidth - innerWidth
  };
}"""

DIRTY_SEED = """() => {
  localStorage.clear();
  const now = new Date();
  const iso = now.getFullYear() + '-' + String(now.getMonth() + 1).padStart(2, '0') +
    '-' + String(now.getDate()).padStart(2, '0');
  localStorage.setItem('checkin:' + iso, '顺顺签');
  localStorage.setItem('checkinBuff:' + iso,
    JSON.stringify({d:'<img src=x onerror=alert(1)>',n:3}));
}"""

NOBUFF_SEED = """() => {
  localStorage.clear();
  const now = new Date();
  const iso = now.getFullYear() + '-' + String(now.getMonth() + 1).padStart(2, '0') +
    '-' + String(now.getDate()).padStart(2, '0');
  localStorage.setItem('checkin:' + iso, '顺顺签');
}"""

ICONS = {"感情": "#i-heart", "做事": "#i-briefcase", "钱袋": "#i-money"}

def reveal(page):
    page.wait_for_timeout(900)
    if page.locator("#dailyGenericReveal").count() and page.locator("#dailyGenericReveal").is_visible():
        page.click("#dailyGenericReveal")
        page.wait_for_timeout(800)

try:
    with sync_playwright() as p:
        browser = p.chromium.launch(headless=True)
        for label, width, height, dark in [
            ("320", 320, 568, False),
            ("390", 390, 700, False),
            ("desktop", 1280, 900, False),
            ("320dark", 320, 568, True),
        ]:
            ctx = browser.new_context(viewport={"width": width, "height": height},
                service_workers="block", locale="zh-CN", timezone_id="Asia/Shanghai",
                color_scheme="dark" if dark else "light")
            page = ctx.new_page()
            errors = []
            page.on("pageerror", lambda e: errors.append(str(e)))
            page.goto(f"{BASE}?r178={label}", wait_until="domcontentloaded")
            reveal(page)
            page.locator("#dailyCheckin .checkin-opt").first.click()
            page.wait_for_timeout(1000)
            v = page.evaluate(MEASURE)
            print(label, v)
            buff = v["buff"] or {}
            dim, n = buff.get("d"), buff.get("n")
            if dim not in ICONS or not isinstance(n, int) or not 1 <= n <= 9:
                failures.append(f"{label} 未写入合法签力：{v}")
                continue
            expected = f"签力 +{n} 已加到「{dim}」"
            if v["fxText"] != expected or not v["fxVisible"] or not v["fxInFeedback"]:
                failures.append(f"{label} 即时签力回执缺失或不准：{v}")
            if not v["fxBeforeIdentity"]:
                failures.append(f"{label} 签力回执未贴近奖励句/身份句顺序异常：{v}")
            if not v["fxInViewport"] or not v["fxAboveNav"]:
                failures.append(f"{label} 点击后即时回执不在当前视区：{v}")
            if v["fxSvg"] != ICONS[dim] or v["cardSvg"] != ICONS[dim]:
                failures.append(f"{label} 签力图标不是本地 SVG 或维度不一致：{v}")
            if any(ch in v["cardText"] for ch in "💗💼💰"):
                failures.append(f"{label} 牌面仍依赖系统 emoji：{v['cardText']}")
            if v["note"] != f"这张签给今天的「{dim}」加了 {n} 点签力":
                failures.append(f"{label} 三维区完整说明被意外移除/不准：{v}")
            if v["ox"] != 0:
                failures.append(f"{label} 横向溢出：{v}")
            if errors:
                failures.append(f"{label} JS错误：{errors[:2]}")

            page.reload(wait_until="domcontentloaded")
            page.wait_for_timeout(1200)
            vr = page.evaluate(MEASURE)
            print(label + "-reload", vr)
            if vr["fxText"] != expected or vr["fxSvg"] != ICONS[dim] or not vr["fxVisible"]:
                failures.append(f"{label} 刷新后签力状态未保持：{vr}")
            ctx.close()

        for label, seed in [("dirty", DIRTY_SEED), ("nobuff", NOBUFF_SEED)]:
            ctx = browser.new_context(viewport={"width": 320, "height": 568},
                service_workers="block", locale="zh-CN", timezone_id="Asia/Shanghai")
            ctx.add_init_script(seed)
            page = ctx.new_page()
            errors = []
            page.on("pageerror", lambda e: errors.append(str(e)))
            page.goto(f"{BASE}?r178={label}", wait_until="domcontentloaded")
            reveal(page)
            page.wait_for_selector(".dim-bar", timeout=15000)
            page.wait_for_timeout(500)
            v = page.evaluate(MEASURE)
            print(label, v)
            if v["fxText"] or v["cardText"] or v["note"]:
                failures.append(f"{label} 脏/空签力仍制造反馈：{v}")
            if errors:
                failures.append(f"{label} JS错误：{errors[:2]}")
            ctx.close()
        browser.close()
finally:
    srv.kill()

if failures:
    print("probe_round178_checkin_buff_immediate FAIL")
    for failure in failures:
        print(" -", failure)
    sys.exit(1)
print("probe_round178_checkin_buff_immediate PASS: 签力即时可见、图标本地化、刷新后状态一致")
