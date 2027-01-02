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

QUESTIONS = {
    '心里默念今天想要的事：', '默念一个小愿望：',
    '许个愿，翻一张签：', '今天的签藏在牌背里：',
    '闭眼一秒，挑一张：', '今天的幸运签躲在哪张：'}
RETIRED = {
    '挑一个今天想要的：', '想求点什么：',
    '许个愿，挑张签带走：', '今天想求点什么：',
    '挑一个陪你过今天：', '今天的幸运签是哪一个：'}
FIRST_HINT = '牌背扣着呢——默念心愿，抽一张攒第一颗星'
RETURN_HINT = '牌背都扣着呢——心里想着今天想要的事，抽一张'

LINE_JS = """(e) => {
  const range = document.createRange();
  const chars = [];
  for (const n of e.childNodes) {
    if (n.nodeType !== Node.TEXT_NODE) continue;
    for (let i = 0; i < n.textContent.length; i++) {
      range.setStart(n, i); range.setEnd(n, i + 1);
      const r = range.getBoundingClientRect();
      if (r.width) chars.push([n.textContent[i], Math.round(r.top)]);
    }
  }
  const ys = [...new Set(chars.map(x => x[1]))].sort((a, b) => a - b);
  return ys.map(y => chars.filter(x => x[1] === y).map(x => x[0]).join(''));
}"""

def iso_local_script(days_ago=0):
    return """(() => {
      const d = new Date(); d.setDate(d.getDate() - %d);
      const z = new Date(d.getTime() - d.getTimezoneOffset() * 60000);
      return z.toISOString().slice(0, 10);
    })()""" % days_ago

def open_page(browser, label, width, height, dark=False, seed_today=False, seed_yesterday=False):
    ctx = browser.new_context(
        viewport={"width": width, "height": height}, service_workers="block",
        locale="zh-CN", timezone_id="Asia/Shanghai",
        color_scheme="dark" if dark else "light")
    page = ctx.new_page()
    errors = []
    page.on("pageerror", lambda e: errors.append(str(e)))
    page.goto(f"{BASE}?r196={label}", wait_until="domcontentloaded")
    if seed_today or seed_yesterday:
        if seed_yesterday:
            day = page.evaluate(iso_local_script(1))
            page.evaluate("(kv) => localStorage.setItem(kv[0], kv[1])",
                          [f"checkin:{day}", "顺顺签"])
        if seed_today:
            day = page.evaluate(iso_local_script(0))
            page.evaluate("(kv) => localStorage.setItem(kv[0], kv[1])",
                          [f"checkin:{day}", "摸鱼运"])
        page.reload(wait_until="domcontentloaded")
    page.wait_for_timeout(700)
    page.click("#dailyGenericReveal")
    page.wait_for_selector("#dailyCheckin .checkin-opt", timeout=15000)
    page.wait_for_timeout(1800)
    return ctx, page, errors

try:
    with sync_playwright() as p:
        browser = p.chromium.launch(headless=True)
        for label, width, height, dark in [
            ("320", 320, 568, False), ("390", 390, 700, False),
            ("320dark", 320, 568, True), ("desktop", 1280, 900, False),
        ]:
            ctx, page, errors = open_page(browser, label, width, height, dark)
            q = page.evaluate("document.getElementById('checkinQ').childNodes[0].textContent.trim()")
            hint = page.evaluate("document.querySelector('.ck-hint')?.textContent.trim() || ''")
            backs = page.locator("#dailyCheckin .checkin-opt.ck-back").count()
            hidden_label_count = page.evaluate(
                "[...document.querySelectorAll('#dailyCheckin .checkin-opt.ck-back')]"
                ".filter(e => [...e.querySelectorAll('b,i')]"
                ".every(x => getComputedStyle(x).visibility === 'hidden')).length")
            ox = page.evaluate("document.documentElement.scrollWidth - innerWidth")
            print(label, {"q": q, "hint": hint, "backs": backs,
                          "hiddenLabels": hidden_label_count, "ox": ox})
            if errors:
                failures.append(f"{label} JS错误：{errors[:2]}")
            if q not in QUESTIONS:
                failures.append(f"{label} 未抽签问句未对齐牌背机制：{q}")
            if q in RETIRED:
                failures.append(f"{label} 旧的选择型问句残留：{q}")
            if hint != FIRST_HINT:
                failures.append(f"{label} 首访未说明牌背机制/第一星：{hint}")
            if backs != 4 or hidden_label_count != 4:
                failures.append(
                    f"{label} 扣牌态异常：backs={backs} hiddenLabels={hidden_label_count}")
            if ox != 0:
                failures.append(f"{label} 横向溢出：{ox}")
            page.screenshot(path=f"/tmp/r196_{label}_fresh.png", full_page=False)
            ctx.close()

        # 回访已有星星时，提示仍是更完整的牌背说明；首访文案不能吃掉这层解释。
        ctx, page, errors = open_page(browser, "returning", 390, 700, seed_yesterday=True)
        hint = page.evaluate("document.querySelector('.ck-hint')?.textContent.trim() || ''")
        print("returning", {"hint": hint})
        if errors:
            failures.append(f"returning JS错误：{errors[:2]}")
        if hint != RETURN_HINT:
            failures.append(f"回访牌背说明被改写：{hint}")
        ctx.close()

        # 预置今天已抽「摸鱼运」，稳定复现最长副标。末行不允许只剩一个
        # 汉字；pretty 应把尾部换成「气壮」这类两字收尾，而不是单字孤行。
        for label, width, height in [("wrap320", 320, 568), ("wrap390", 390, 700)]:
            ctx, page, errors = open_page(browser, label, width, height, seed_today=True)
            sub = page.locator("#dailyCheckin .checkin-opt.picked > i").first
            text = sub.inner_text().strip()
            lines = sub.evaluate(LINE_JS)
            wrap_mode = sub.evaluate("(e) => getComputedStyle(e).textWrap")
            ox = page.evaluate("document.documentElement.scrollWidth - innerWidth")
            print(label, {"text": text, "lines": lines, "textWrap": wrap_mode, "ox": ox})
            if errors:
                failures.append(f"{label} JS错误：{errors[:2]}")
            if text != '累了就歇会儿，理直气壮':
                failures.append(f"{label} 预置签副标不符：{text}")
            if wrap_mode != 'pretty':
                failures.append(f"{label} 副标未启用pretty：{wrap_mode}")
            if len(lines) > 1 and len(lines[-1]) <= 1:
                failures.append(f"{label} 副标仍有单字孤行：{lines}")
            if ox != 0:
                failures.append(f"{label} 横向溢出：{ox}")
            page.screenshot(path=f"/tmp/r196_{label}.png", full_page=False)
            ctx.close()
        browser.close()
finally:
    srv.kill()

if failures:
    print("probe_round196_checkin_mystery_copy FAIL")
    for failure in failures:
        print(" -", failure)
    sys.exit(1)
print("probe_round196_checkin_mystery_copy PASS: 牌背机制先说清，首访/回访提示分层，签面副标无单字孤行")
