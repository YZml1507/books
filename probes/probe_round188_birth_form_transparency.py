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
    "bazi": {
        "submit": "#submit",
        "note": "年月日和性别必填；其余可空。性别决定大运顺逆。",
        "fields": ["year", "month", "day", "gender"],
        "gender": "gender",
        "purpose": "大运顺逆",
        "missing": "排盘性别会决定大运顺逆，先选一个",
        "fill": {"year": "1990", "month": "5", "day": "15"},
        "empty": "",
    },
    "hehun": {
        "submit": "#hhSubmit",
        "note": "两人年月日和性别必填；性别决定大运顺逆。",
        "fields": ["hh_a_year", "hh_a_month", "hh_a_day", "hh_a_gender",
                   "hh_b_year", "hh_b_month", "hh_b_day", "hh_b_gender"],
        "gender": "hh_a_gender",
        "purpose": "大运顺逆",
        "missing": "你的排盘性别会决定大运顺逆，先选一个",
        "fill": {"hh_a_year": "1990", "hh_a_month": "5", "hh_a_day": "15",
                 "hh_b_year": "1992", "hh_b_month": "8", "hh_b_day": "20"},
        "empty": "填好两个人的生日和性别，点「合一下」",
    },
    "qiming": {
        "submit": "#qmSubmit",
        "note": "姓氏、年月日和性别必填；性别影响排盘和名字风格。",
        "fields": ["qm_surname", "qm_year", "qm_month", "qm_day", "qm_gender"],
        "gender": "qm_gender",
        "purpose": "名字风格",
        "missing": "性别会影响排盘和名字风格，先选一个",
        "fill": {"qm_surname": "林", "qm_year": "1990", "qm_month": "5", "qm_day": "15"},
        "empty": "填好姓氏、生日和性别，点「起一个名」",
    },
    "taohua": {
        "submit": "#thSubmit",
        "note": "年月日和性别必填；性别影响排盘和桃花走势。",
        "fields": ["th_year", "th_month", "th_day", "th_gender"],
        "gender": "th_gender",
        "purpose": "桃花走势",
        "missing": "性别会影响排盘和桃花走势，先选一个",
        "fill": {"th_year": "1990", "th_month": "5", "th_day": "15"},
        "empty": "",
    },
}

MEASURE = """cfg => {
  const note = Array.from(document.querySelectorAll('.birth-req-note'))
    .find(e => e.textContent === cfg.note);
  const nav = document.querySelector('.bottom-nav');
  const submit = document.querySelector(cfg.submit);
  const fields = cfg.fields.map(id => {
    const e = document.getElementById(id);
    return {id, required: !!e?.required, aria: e?.getAttribute('aria-required') || '',
      visible: !!(e && e.getBoundingClientRect().width && e.getBoundingClientRect().height)};
  });
  const g = document.getElementById(cfg.gender);
  const nr = note?.getBoundingClientRect();
  const sr = submit?.getBoundingClientRect();
  return {
    noteFound: !!note, noteH: nr?.height || 0, noteLines: nr ? Math.round(nr.height / 15) : 0,
    fields,
    genderTitle: g?.getAttribute('title') || '',
    genderAria: g?.getAttribute('aria-label') || '',
    submitBottom: sr?.bottom || 0,
    navTop: nav?.getBoundingClientRect().top || 0,
    empty: document.body.textContent.includes(cfg.empty || ' impossible-empty-copy '),
    ox: document.documentElement.scrollWidth - innerWidth,
  };
}"""

def open_view(page, view):
    page.goto(f"{BASE}?view={view}&r188=1", wait_until="domcontentloaded")
    page.wait_for_timeout(900)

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
                open_view(page, view)
                v = page.evaluate(MEASURE, cfg)
                print(label, view, v)
                if not v["noteFound"]:
                    failures.append(f"{label}/{view} 必填说明缺失")
                if any(not x["required"] or x["aria"] != "true" or not x["visible"]
                       for x in v["fields"]):
                    failures.append(f"{label}/{view} required/aria 语义缺失：{v['fields']}")
                if cfg["purpose"] not in v["genderTitle"] or cfg["purpose"] not in v["genderAria"]:
                    failures.append(f"{label}/{view} 性别用途语义缺失：{v}")
                if cfg["empty"] and not v["empty"]:
                    failures.append(f"{label}/{view} 空态未写清性别必填")
                if v["ox"] != 0:
                    failures.append(f"{label}/{view} 横向溢出：{v['ox']}")
                if width <= 390 and v["submitBottom"] >= v["navTop"] - 1:
                    failures.append(f"{label}/{view} 主按钮被底栏压住：{v}")
                if v["noteH"] > 34:
                    failures.append(f"{label}/{view} 必填说明异常增高：{v}")
                if errors:
                    failures.append(f"{label}/{view} JS错误：{errors[:2]}")
                page.close()
            ctx.close()

        ctx = browser.new_context(viewport={"width": 390, "height": 700},
            service_workers="block", locale="zh-CN", timezone_id="Asia/Shanghai")
        for view, cfg in VIEWS.items():
            page = ctx.new_page()
            errors = []
            page.on("pageerror", lambda e: errors.append(str(e)))
            open_view(page, view)
            for fid, value in cfg["fill"].items():
                page.fill("#" + fid, value)
            page.click(cfg["submit"])
            page.wait_for_timeout(500)
            miss = page.evaluate("""cfg => {
              const f = document.getElementById(cfg.gender);
              const err = document.querySelector('.field-error[data-for="' + cfg.gender + '"]');
              return {
                focus: document.activeElement?.id || '',
                invalid: f?.getAttribute('aria-invalid') || '',
                err: err?.textContent || '',
                ox: document.documentElement.scrollWidth - innerWidth,
              };
            }""", cfg)
            print("missing", view, miss)
            if miss["focus"] != cfg["gender"] or miss["invalid"] != "true" or \
                    cfg["missing"] not in miss["err"]:
                failures.append(f"{view} 缺性别校验不清/焦点错位：{miss}")
            if miss["ox"] != 0:
                failures.append(f"{view} 缺性别错误造成横向溢出：{miss}")
            if errors:
                failures.append(f"{view} 缺性别 JS错误：{errors[:2]}")
            page.close()
        ctx.close()
        browser.close()
finally:
    srv.kill()

if failures:
    print("probe_round188_birth_form_transparency FAIL")
    for failure in failures:
        print(" -", failure)
    sys.exit(1)
print("probe_round188_birth_form_transparency PASS: 四类生辰表单必填/性别用途先讲清，校验与排版正常")
