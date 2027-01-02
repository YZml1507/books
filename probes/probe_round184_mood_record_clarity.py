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
LABELS = ['有点累', '一般般', '还不错', '状态满分']

SNAP = """() => ({
  ox: document.documentElement.scrollWidth - innerWidth,
  navTop: (() => { const n = document.querySelector('.bottom-nav');
    return n && getComputedStyle(n).display !== 'none'
      ? n.getBoundingClientRect().top : innerHeight; })(),
  active: {
    cls: document.activeElement?.className || '',
    m: document.activeElement?.dataset?.m || '',
    txt: document.activeElement?.textContent.trim() || ''
  },
  ans: (() => { const e = document.getElementById('moodAns');
    if (!e) return null; const r = e.getBoundingClientRect();
    return {hidden: e.hidden, role: e.getAttribute('role'), text: e.textContent.trim(),
      left: r.left, right: r.right, top: r.top, bottom: r.bottom}; })(),
  btns: [...document.querySelectorAll('#moodRow .mood-b')].map(e => {
    const r = e.getBoundingClientRect();
    return {txt: e.textContent.trim(), aria: e.getAttribute('aria-label'),
      pressed: e.getAttribute('aria-pressed'), left: r.left, right: r.right,
      top: r.top, bottom: r.bottom, w: r.width, h: r.height};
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
    page.goto(f"{BASE}?r184={label}", wait_until="domcontentloaded")
    page.wait_for_timeout(700)
    page.click("#dailyGenericReveal")
    page.wait_for_selector("#dailyCheckin .checkin-opt", timeout=15000)
    page.click("#dailyCheckin .checkin-opt")
    page.wait_for_selector("#ckMoodNext", timeout=15000)
    page.wait_for_timeout(500)
    return ctx, page, errors

def check_common(label, snap, errors):
    if errors:
        failures.append(f"{label} JS错误：{errors[:2]}")
    if snap["ox"] != 0:
        failures.append(f"{label} 横向溢出：{snap['ox']}")
    if len(snap["btns"]) != 4:
        failures.append(f"{label} 心情钮数量错误：{len(snap['btns'])}")
        return
    for i, btn in enumerate(snap["btns"]):
        if btn["txt"] != LABELS[i] or btn["aria"] != LABELS[i]:
            failures.append(f"{label} 心情钮可见/可访问标签错误：{btn}")
        if btn["w"] < 43.5 or btn["h"] < 43.5:
            failures.append(f"{label} 心情钮触控面积不足：{btn}")
    tops = [b["top"] for b in snap["btns"]]
    # 选中钮只做 1.06 视觉放大，不改布局；几何矩形允许约 2px 视觉差。
    if max(tops) - min(tops) > 3:
        failures.append(f"{label} 首页心情钮未同排：{tops}")

try:
    with sync_playwright() as p:
        browser = p.chromium.launch(headless=True)
        for label, width, height, dark in [
            ("320", 320, 568, False), ("390", 390, 700, False),
            ("320dark", 320, 568, True), ("desktop", 1280, 900, False),
        ]:
            ctx, page, errors = open_case(browser, label, width, height, dark)
            page.click("#ckMoodNext")
            page.wait_for_timeout(1300)
            before = page.evaluate(SNAP)
            print(label, "pre", {"btns": before["btns"], "ox": before["ox"]})
            check_common(label, before, errors)

            target = page.locator("#moodRow .mood-b").nth(2)
            if label == "390":
                target.focus()
                page.keyboard.press("Enter")
            else:
                target.click()
            page.wait_for_timeout(1300)
            after = page.evaluate(SNAP)
            stored = page.evaluate("localStorage.getItem('mood:' + todayIso())")
            print(label, "post", {"active": after["active"], "ans": after["ans"],
                                  "navTop": after["navTop"], "stored": stored})
            check_common(label, after, errors)
            if stored != "2":
                failures.append(f"{label} 心情未落盘：{stored}")
            if after["active"]["m"] != "2" or "mood-b" not in after["active"]["cls"]:
                failures.append(f"{label} 选中心情后焦点丢失：{after['active']}")
            ans = after["ans"]
            if not ans or ans["hidden"] or len(ans["text"]) < 8 or ans["role"] != "status":
                failures.append(f"{label} 心情回执/status缺失：{ans}")
            elif ans["bottom"] > after["navTop"] + 1:
                failures.append(
                    f"{label} 心情回执仍被底栏遮住：bottom={ans['bottom']} nav={after['navTop']}")
            if len(after["btns"]) == 4 and after["btns"][2]["pressed"] != "true":
                failures.append(f"{label} 选中态aria-pressed错误：{after['btns'][2]}")

            # 后续 loadDaily/打卡重渲整行时，焦点也必须回到等价心情钮。
            page.evaluate("_renderMoodRow()")
            page.wait_for_timeout(120)
            rerendered = page.evaluate(SNAP)
            if rerendered["active"]["m"] != "2" or "mood-b" not in rerendered["active"]["cls"]:
                failures.append(f"{label} 心情行重渲后焦点未恢复：{rerendered['active']}")

            # 补记昨天复用同款按钮，但嵌在更窄的心情历工具行；带文字后
            # 必须显式 2×2。补记钮消失后焦点应落到同档今日钮，不回 body。
            if label == "320":
                # R202：心情历/补记收进「更多手账」。测试仍走真实
                # 用户路径：先展开手账与更多，再打开心情历。
                page.evaluate(
                    "document.getElementById('dailyJournal').open = true;"
                    "document.getElementById('djMoreFold').open = true;"
                    "document.getElementById('moodHistory').open = true")
                page.click(".mood-backfill")
                page.wait_for_timeout(250)
                bf = page.evaluate("""() => ({
                  ox: document.documentElement.scrollWidth - innerWidth,
                  btns: [...document.querySelectorAll('.mood-bf-b')].map(e => {
                    const r = e.getBoundingClientRect();
                    return {txt: e.textContent.trim(), left: r.left, top: r.top,
                            w: r.width, h: r.height};
                  })
                })""")
                print(label, "backfill", bf)
                if bf["ox"] != 0 or len(bf["btns"]) != 4:
                    failures.append(f"{label} 补记选盘溢出/数量错误：{bf}")
                else:
                    for i, btn in enumerate(bf["btns"]):
                        if btn["txt"] != LABELS[i] or btn["w"] < 70 or btn["h"] < 43.5:
                            failures.append(f"{label} 补记按钮标签/尺寸错误：{btn}")
                    rows = [round(b["top"], 1) for b in bf["btns"]]
                    if not (rows[0] == rows[1] and rows[2] == rows[3] and rows[2] > rows[0] + 20):
                        failures.append(f"{label} 补记选盘未稳定2×2：{bf['btns']}")
                    page.locator(".mood-bf-b").nth(2).click()
                    page.wait_for_timeout(350)
                    bf_after = page.evaluate("""() => ({
                      cls: document.activeElement?.className || '',
                      m: document.activeElement?.dataset?.m || '',
                      d: document.activeElement?.dataset?.d || '',
                      remain: document.querySelectorAll('.mood-bf-b').length
                    })""")
                    if bf_after["remain"] != 0 or bf_after["m"] != "2" or bf_after["d"] or "mood-b" not in bf_after["cls"]:
                        failures.append(f"{label} 补记后焦点/退场错误：{bf_after}")
            page.screenshot(path=f"/tmp/r184_{label}.png", full_page=False)
            ctx.close()

        # 解梦复用同一批图标按钮：窄嵌卡应显式排成 2×2，而不是第四枚掉成孤儿。
        ctx = browser.new_context(viewport={"width": 320, "height": 700},
                                  service_workers="block", locale="zh-CN",
                                  timezone_id="Asia/Shanghai")
        page = ctx.new_page()
        errors = []
        page.on("pageerror", lambda e: errors.append(str(e)))
        page.goto(f"{BASE}?view=dream&r184=dream", wait_until="domcontentloaded")
        page.wait_for_timeout(700)
        page.fill("#dm_text", "梦见被人追着跑")
        page.click("#dmSubmit")
        page.wait_for_selector("#dmMoodRow .mood-b", timeout=15000)
        dream = page.evaluate("""() => ({
          ox: document.documentElement.scrollWidth - innerWidth,
          role: document.getElementById('dmMoodAns')?.getAttribute('role'),
          btns: [...document.querySelectorAll('#dmMoodRow .mood-b')].map(e => {
            const r = e.getBoundingClientRect();
            return {txt: e.textContent.trim(), left: r.left, top: r.top,
                    w: r.width, h: r.height};
          })
        })""")
        print("dream", dream)
        if errors:
            failures.append(f"dream JS错误：{errors[:2]}")
        if dream["ox"] != 0 or dream["role"] != "status":
            failures.append(f"dream 溢出/status错误：ox={dream['ox']} role={dream['role']}")
        if len(dream["btns"]) != 4:
            failures.append(f"dream 心情钮数量错误：{len(dream['btns'])}")
        else:
            for i, btn in enumerate(dream["btns"]):
                if btn["txt"] != LABELS[i]:
                    failures.append(f"dream 心情钮缺可见标签：{btn}")
                if btn["w"] < 43.5 or btn["h"] < 43.5:
                    failures.append(f"dream 心情钮触控面积不足：{btn}")
            top_row = {round(b["top"], 1) for b in dream["btns"][:2]}
            bottom_row = {round(b["top"], 1) for b in dream["btns"][2:]}
            if len(top_row) != 1 or len(bottom_row) != 1 or list(bottom_row)[0] <= list(top_row)[0] + 20:
                failures.append(f"dream 心情钮未稳定2×2：{dream['btns']}")
            dm_btn = page.locator("#dmMoodRow .dm-mood-b").nth(2)
            dm_btn.scroll_into_view_if_needed()
            dm_btn.click()
            page.wait_for_timeout(1100)
            dm_post = page.evaluate("""() => ({
              navTop: (() => { const n = document.querySelector('.bottom-nav');
                return n && getComputedStyle(n).display !== 'none'
                  ? n.getBoundingClientRect().top : innerHeight; })(),
              active: document.activeElement?.className || '',
              stored: localStorage.getItem('mood:dream:' + todayIso()),
              ans: (() => { const e = document.getElementById('dmMoodAns');
                const r = e.getBoundingClientRect();
                return {hidden: e.hidden, text: e.textContent.trim(),
                        top: r.top, bottom: r.bottom}; })()
            })""")
            print("dream-post", dm_post)
            if (dm_post["stored"] != "2" or "dm-mood-b" not in dm_post["active"] or
                    dm_post["ans"]["hidden"] or not dm_post["ans"]["text"] or
                    dm_post["ans"]["bottom"] > dm_post["navTop"] + 1):
                failures.append(f"dream 选后回执/焦点/落盘错误：{dm_post}")
        page.screenshot(path="/tmp/r184_dream.png", full_page=False)
        ctx.close()
        browser.close()
finally:
    srv.kill()

if failures:
    print("probe_round184_mood_record_clarity FAIL")
    for failure in failures:
        print(" -", failure)
    sys.exit(1)
print("probe_round184_mood_record_clarity PASS: 心情标签可读、回执可见、焦点不丢、解梦2×2稳定")
