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

VIEWS = {
    "hehun": {"result": "#hhResult", "text": "填好两个人的生日和性别，点「合一下」"},
    "qiming": {"result": "#qmResult", "text": "填好姓氏、生日和性别，点「起一个名」"},
    "taohua": {"result": "#thResult", "text": "填好生日和性别，点「测测桃花」"},
    "liuyao": {"result": "#lyResult", "text": "想好要问的事，点「摇一卦」～"},
    "oracle": {"result": "#orResult", "text": "拿不定的时候，掷一次筊杯，听听另一种回答。"},
    "renge": {"result": "#rgResult", "text": "填完生日点一下——一分钟看清你是哪一型～"},
    "xingzuo": {"result": "#birthResult", "text": "挑完生日，看你的本命小卡～", "open": "birthDrawer"},
}

MEASURE = """cfg => {
  const box = document.querySelector(cfg.result);
  const e = box?.querySelector('.ph-empty');
  const img = e?.querySelector('.ph-empty-img');
  const copy = e?.querySelector('.form-empty-copy');
  const cs = e ? getComputedStyle(e) : null;
  const r = e?.getBoundingClientRect();
  const ir = img?.getBoundingClientRect();
  return {
    cls: e?.className || '', text: copy?.textContent || '',
    display: cs?.display || '', align: cs?.alignItems || '', textAlign: cs?.textAlign || '',
    br: !!e?.querySelector('br'), h: r?.height || 0, imgW: ir?.width || 0, imgH: ir?.height || 0,
    ox: document.documentElement.scrollWidth - innerWidth,
  };
}"""

def open_view(page, view, cfg):
    page.goto(f"{BASE}?view={view}&r189=1", wait_until="domcontentloaded")
    page.wait_for_timeout(900)
    if cfg.get("open"):
        page.evaluate("id => { document.getElementById(id).open = true; }", cfg["open"])
        page.wait_for_timeout(100)

try:
    with sync_playwright() as p:
        browser = p.chromium.launch(headless=True)
        for width, height, dark, label in [
            (320, 568, False, "320"), (390, 700, False, "390"),
            (1280, 900, False, "desktop"), (320, 568, True, "320dark"),
        ]:
            ctx = browser.new_context(viewport={"width": width, "height": height},
                service_workers="block", locale="zh-CN", timezone_id="Asia/Shanghai",
                color_scheme="dark" if dark else "light")
            for view, cfg in VIEWS.items():
                page = ctx.new_page()
                errors = []
                page.on("pageerror", lambda e: errors.append(str(e)))
                open_view(page, view, cfg)
                v = page.evaluate(MEASURE, cfg)
                print(label, view, v)
                expected_img = 28 if width <= 480 and height <= 640 else 36
                if "form-empty" not in v["cls"] or v["text"] != cfg["text"]:
                    failures.append(f"{label}/{view} 紧凑空态结构/文案缺失：{v}")
                if v["display"] != "flex" or v["align"] != "center" or v["textAlign"] not in ("start", "left"):
                    failures.append(f"{label}/{view} 紧凑空态未横向排列：{v}")
                if v["br"] or v["imgW"] != expected_img or v["imgH"] != expected_img:
                    failures.append(f"{label}/{view} 强制换行/插画尺寸错误：{v}")
                if v["h"] > 68:
                    failures.append(f"{label}/{view} 空态仍像大结果卡：{v}")
                if v["ox"] != 0:
                    failures.append(f"{label}/{view} 横向溢出：{v['ox']}")
                if errors:
                    failures.append(f"{label}/{view} JS错误：{errors[:2]}")
                page.close()
            ctx.close()

        ctx = browser.new_context(viewport={"width": 390, "height": 700},
            service_workers="block", locale="zh-CN", timezone_id="Asia/Shanghai")
        page = ctx.new_page()
        page.goto(f"{BASE}?view=tarot&r189scope=1", wait_until="domcontentloaded")
        page.wait_for_timeout(900)
        scope = page.evaluate("""() => ({
          tarotFormEmpty: document.querySelectorAll('#trResult .form-empty').length,
          tarotRef: (document.getElementById('trResult')?.innerText || '').includes('今日参考牌'),
          searchCompact: document.querySelector('#searchResult .form-empty') !== null,
        })""")
        print("scope", scope)
        if scope["tarotFormEmpty"] or not scope["tarotRef"] or scope["searchCompact"]:
            failures.append(f"范围外空态被误改/塔罗参考牌丢失：{scope}")
        ctx.close()
        browser.close()
finally:
    srv.kill()

if failures:
    print("probe_round189_form_empty_compact FAIL")
    for failure in failures:
        print(" -", failure)
    sys.exit(1)
print("probe_round189_form_empty_compact PASS: 主任务未提交空态紧凑，范围外塔罗/古籍不受影响")
