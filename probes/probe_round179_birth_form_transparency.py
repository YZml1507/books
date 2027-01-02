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
  const ask = document.getElementById('dailyAsk');
  const note = document.querySelector('.da-note-text');
  const parts = Array.from(document.querySelectorAll('.da-note-part')).map(e => ({
    text:e.textContent, y:e.getBoundingClientRect().top, w:e.getBoundingClientRect().width}));
  const g = document.querySelector('.da-gender');
  const h = document.querySelector('[data-k="h"]');
  return {
    note: note?.textContent || '',
    noteH: note?.getBoundingClientRect().height || 0,
    parts,
    privacy: document.querySelector('.daily-cover-subtxt')?.textContent || '',
    askH: ask?.getBoundingClientRect().height || 0,
    genderAria: g?.getAttribute('aria-label') || '',
    genderRequired: g?.getAttribute('aria-required') || '',
    genderNativeRequired: !!g?.required,
    genderTitle: g?.getAttribute('title') || '',
    inputRequired: Array.from(document.querySelectorAll('[data-k="y"],[data-k="m"],[data-k="d"]'))
      .map(e => [e.getAttribute('aria-required'), e.required]),
    hourAria: h?.getAttribute('aria-label') || '',
    hourRequired: !!h?.required,
    ox: document.documentElement.scrollWidth - innerWidth
  };
}"""

def open_birth(page, label):
    page.goto(f"{BASE}?r179={label}", wait_until="domcontentloaded")
    page.wait_for_timeout(900)
    page.click("#dailyBirthOpen")
    page.wait_for_selector("#dailyAsk:not([hidden])", timeout=5000)
    page.wait_for_timeout(350)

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
            open_birth(page, label)
            v = page.evaluate(MEASURE)
            print(label, v)
            # R220：隐私用途从封套小注前移到输入区说明；320px 允许
            # 按四个完整短语落到三行，但不许拆半个短语或横向溢出。
            if v["note"] != "年月日和性别必填；时辰可空；生日只用于排盘；性别决定大运顺逆":
                failures.append(f"{label} 必填说明不准：{v['note']}")
            if "填生日只用于排盘" not in v["privacy"]:
                failures.append(f"{label} 相邻隐私用途说明缺失：{v['privacy']}")
            if v["genderAria"] != "性别（必填，用于大运顺逆）" or \
                    v["genderRequired"] != "true" or not v["genderNativeRequired"] or \
                    "大运顺逆" not in v["genderTitle"]:
                failures.append(f"{label} 性别控件语义/用途缺失：{v}")
            if any(x != ["true", True] for x in v["inputRequired"]):
                failures.append(f"{label} 年月日 required 语义缺失：{v['inputRequired']}")
            if "可留空" not in v["hourAria"] or v["hourRequired"]:
                failures.append(f"{label} 时辰可空语义错误：{v}")
            if v["ox"] != 0 or v["noteH"] > (55 if width <= 320 else 38) or v["askH"] > 235:
                failures.append(f"{label} 表单排版溢出/异常增高：{v}")
            if width <= 390:
                line_count = len({round(x["y"], 1) for x in v["parts"]})
                if len(v["parts"]) != 4 or line_count > (3 if width <= 320 else 2) or v["noteH"] > (55 if width <= 320 else 38):
                    failures.append(f"{label} 说明未按短语清晰换行：{v['parts']}")
            if errors:
                failures.append(f"{label} JS错误：{errors[:2]}")
            ctx.close()

        ctx = browser.new_context(viewport={"width": 320, "height": 568},
            service_workers="block", locale="zh-CN", timezone_id="Asia/Shanghai")
        page = ctx.new_page()
        errors = []
        page.on("pageerror", lambda e: errors.append(str(e)))
        open_birth(page, "submit")
        page.fill("#dailyAsk [data-k='y']", "1990")
        page.fill("#dailyAsk [data-k='m']", "5")
        page.fill("#dailyAsk [data-k='d']", "15")
        page.click("#dailyAsk .da-btn")
        page.wait_for_timeout(450)
        miss = page.evaluate("""() => ({
          toast: Array.from(document.querySelectorAll('.toast-msg')).map(e => e.textContent).join('\\n'),
          me: localStorage.getItem('me'),
          focusKey: document.activeElement?.dataset?.k || '',
          askOpen: !document.getElementById('dailyAsk')?.hidden,
          genderInvalid: document.querySelector('.da-gender')?.getAttribute('aria-invalid') || ''
        })""")
        print("missing-gender", miss)
        if "性别会决定大运顺逆" not in miss["toast"] or miss["me"] is not None or \
                not miss["askOpen"] or miss["focusKey"] != "g" or miss["genderInvalid"] != "true":
            failures.append(f"未选性别校验不清晰/误落档：{miss}")
        page.select_option("#dailyAsk .da-gender", "女")
        page.click("#dailyAsk .da-btn")
        page.wait_for_function("() => !!localStorage.getItem('me')", timeout=10000)
        page.wait_for_timeout(1000)
        done = page.evaluate("""() => ({
          me: localStorage.getItem('me'), askOpen: !document.getElementById('dailyAsk')?.hidden,
          revealed: !!localStorage.getItem('dailyRevealed:' + new Date().toISOString().slice(0, 10)),
          ox: document.documentElement.scrollWidth - innerWidth
        })""")
        print("with-gender", done)
        if not done["me"] or '"g":"女"' not in done["me"] or done["askOpen"] or done["ox"] != 0:
            failures.append(f"选中性别后正常拆礼物失败：{done}")
        if errors:
            failures.append(f"submit JS错误：{errors[:2]}")
        ctx.close()
        browser.close()
finally:
    srv.kill()

if failures:
    print("probe_round179_birth_form_transparency FAIL")
    for failure in failures:
        print(" -", failure)
    sys.exit(1)
print("probe_round179_birth_form_transparency PASS: 必填/可空/性别用途先讲清，校验与排版正常")
