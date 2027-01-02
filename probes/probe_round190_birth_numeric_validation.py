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

SURFACES = {
    "bazi": {"ids": ["year", "month", "day"], "submit": "submit", "box": "result", "blank": "月份先填上哦", "hour": "hour"},
    "hehun": {"ids": ["hh_a_year", "hh_a_month", "hh_a_day"], "submit": "hhSubmit", "box": "hhResult", "blank": "你的出生月份先填上哦", "hour": "hh_a_hour"},
    "qiming": {"ids": ["qm_year", "qm_month", "qm_day"], "submit": "qmSubmit", "box": "qmResult", "blank": "月份先填上哦", "surname": True, "hour": "qm_hour"},
    "taohua": {"ids": ["th_year", "th_month", "th_day"], "submit": "thSubmit", "box": "thResult", "blank": "月份先填上哦", "hour": "th_hour"},
    "renge": {"ids": ["rg_year", "rg_month", "rg_day"], "submit": "rgSubmit", "box": "rgResult", "blank": "月份先填上哦"},
}

SET_YMD = """cfg => {
  const [yid, mid, did] = cfg.ids;
  const y = document.getElementById(yid), m = document.getElementById(mid), d = document.getElementById(did);
  y.value = cfg.y; m.value = cfg.m; d.value = cfg.d;
  for (const x of [y, m, d]) x.dispatchEvent(new Event('input', {bubbles: true}));
}"""
BLUR = """id => new Promise(res => {
  const f = document.getElementById(id);
  let dd = f.closest('details');
  while (dd) { dd.open = true; dd = dd.parentElement && dd.parentElement.closest('details'); }
  f.focus(); f.blur();
  setTimeout(() => res({
    err: (document.querySelector('.field-error[data-for="' + id + '"]') || {}).textContent || '',
    compact: !!document.querySelector('.field-error.compact-row-error[data-for="' + id + '"]'),
    focus: document.activeElement && document.activeElement.id,
    ox: document.documentElement.scrollWidth - innerWidth,
  }), 90);
})"""

try:
    with sync_playwright() as p:
        browser = p.chromium.launch(headless=True)
        for width, height, dark, label in [(320, 568, False, "320"), (390, 700, False, "390"), (320, 568, True, "320dark")]:
            ctx = browser.new_context(viewport={"width": width, "height": height},
                service_workers="block", locale="zh-CN", timezone_id="Asia/Shanghai",
                color_scheme="dark" if dark else "light")
            ctx.add_init_script("localStorage.clear();localStorage.setItem('xmguest','1');localStorage.setItem('welcomed','1');")
            # 320/390 cover all five task surfaces; dark spot-checks contrast/theme without multiplying runtime.
            surface_names = list(SURFACES) if not dark else ["bazi", "hehun"]
            for view in surface_names:
                cfg = SURFACES[view]
                page = ctx.new_page()
                errors = []
                page.on("pageerror", lambda e: errors.append(str(e)))
                page.goto(f"{BASE}?view={view}&r190=1", wait_until="domcontentloaded")
                page.wait_for_timeout(900)
                if cfg.get("surname"):
                    page.fill("#qm_surname", "张")
                yid, mid, did = cfg["ids"]

                # 输入中途不报；失焦才报，且不抢焦点。
                page.evaluate(SET_YMD, {"ids": cfg["ids"], "y": "1990", "m": "13", "d": "31"})
                premature = page.evaluate("sel => !!document.querySelector(sel)", f'.field-error[data-for="{mid}"]')
                v = page.evaluate(BLUR, mid)
                print(label, view, "month13", v)
                if premature:
                    failures.append(f"{label}/{view} 输入未完成就报错")
                if v["err"] != "月份填 1–12" or not v["compact"]:
                    failures.append(f"{label}/{view} 失焦月界错误缺失/未成行级紧凑提示：{v}")
                if v["focus"] == mid:
                    failures.append(f"{label}/{view} 失焦校验抢回焦点：{v}")
                if v["ox"] != 0:
                    failures.append(f"{label}/{view} 横向溢出：{v['ox']}")

                # 改正即清；2/31 失焦给具体不存在原因。
                page.evaluate("""ids => {
                  const m = document.getElementById(ids[1]);
                  m.value = '2'; m.dispatchEvent(new Event('input', {bubbles: true}));
                }""", cfg["ids"])
                cleared = page.evaluate("sel => !document.querySelector(sel)", f'.field-error[data-for="{mid}"]')
                v = page.evaluate(BLUR, did)
                print(label, view, "feb31", v)
                if not cleared:
                    failures.append(f"{label}/{view} 开始修改后旧错误未清除")
                if v["err"] != "2月没有31号":
                    failures.append(f"{label}/{view} 日期不存在不是具体人话：{v}")

                # 同一非法日期直接提交也不能退回笼统“日期不太对”。
                page.evaluate("id => document.getElementById(id).click()", cfg["submit"])
                page.wait_for_timeout(180)
                exact_submit = page.evaluate("sel => (document.querySelector(sel) || {}).textContent || ''", f'.field-error[data-for="{did}"]')
                expected_exact = ("你的" if view == "hehun" else "") + "日期不存在：2月没有31号"
                if exact_submit != expected_exact:
                    failures.append(f"{label}/{view} 提交非法日期不是具体口径：{exact_submit}")

                # 只改月份修好关系后，日格上的旧“2月没有31号”也要撤。
                page.evaluate("""ids => {
                  const m = document.getElementById(ids[1]);
                  m.value = '3'; m.dispatchEvent(new Event('input', {bubbles: true}));
                }""", cfg["ids"])
                page.evaluate(BLUR, mid)
                stale_rel = page.evaluate("sel => (document.querySelector(sel) || {}).textContent || ''", f'.field-error[data-for="{did}"]')
                if stale_rel:
                    failures.append(f"{label}/{view} 月份修好后日期关系错误残留：{stale_rel}")

                # 空着路过不报；提交时必填空缺按字段说。
                page.evaluate(SET_YMD, {"ids": cfg["ids"], "y": "1990", "m": "", "d": "15"})
                v = page.evaluate(BLUR, mid)
                if v["err"]:
                    failures.append(f"{label}/{view} 空格探索性失焦误报：{v}")
                page.evaluate("id => document.getElementById(id).click()", cfg["submit"])
                page.wait_for_timeout(250)
                sub = page.evaluate("""cfg => ({
                  err: (document.querySelector('.field-error[data-for="' + cfg.mid + '"]') || {}).textContent || '',
                  focus: document.activeElement && document.activeElement.id,
                  box: (document.getElementById(cfg.box) || {}).innerText || '',
                })""", {"mid": mid, "box": cfg["box"]})
                print(label, view, "submit blank", sub)
                if sub["err"] != cfg["blank"] or sub["focus"] != mid:
                    failures.append(f"{label}/{view} 提交必填错误不是字段级/未聚焦：{sub}")
                if cfg.get("hour"):
                    page.evaluate(SET_YMD, {"ids": cfg["ids"], "y": "1990", "m": "5", "d": "15"})
                    if view == "hehun":
                        page.evaluate(SET_YMD, {"ids": ["hh_b_year", "hh_b_month", "hh_b_day"], "y": "1992", "m": "6", "d": "16"})
                    page.evaluate("""hid => {
                      const h = document.getElementById(hid);
                      h.value = '25'; h.dispatchEvent(new Event('input', {bubbles: true}));
                    }""", cfg["hour"])
                    hv = page.evaluate(BLUR, cfg["hour"])
                    if hv["err"] != "时辰填 0–23，不知道就留空":
                        failures.append(f"{label}/{view} 时辰失焦错误缺失：{hv}")
                    page.evaluate("id => document.getElementById(id).click()", cfg["submit"])
                    page.wait_for_timeout(160)
                    hs = page.evaluate("sel => (document.querySelector(sel) || {}).textContent || ''", f'.field-error[data-for="{cfg["hour"]}"]')
                    if hs != "时辰填 0–23，不知道就留空":
                        failures.append(f"{label}/{view} 提交时辰错误不具体：{hs}")
                if "日期看起来不太对" in sub["box"] or "年月日先填上再算" in sub["box"]:
                    failures.append(f"{label}/{view} 笼统错误文案复活：{sub}")
                if errors:
                    failures.append(f"{label}/{view} JS错误：{errors[:2]}")
                page.close()
            ctx.close()

        # 首页首用生日：全角数字归一、2/31 贴字段、性别错误也贴字段。
        ctx = browser.new_context(viewport={"width": 320, "height": 568},
            service_workers="block", locale="zh-CN", timezone_id="Asia/Shanghai")
        ctx.add_init_script("localStorage.clear();localStorage.setItem('xmguest','1');localStorage.setItem('welcomed','1');")
        page = ctx.new_page()
        errors = []
        page.on("pageerror", lambda e: errors.append(str(e)))
        page.goto(BASE + "/?r190daily=1", wait_until="domcontentloaded")
        page.wait_for_timeout(900)
        page.evaluate("document.getElementById('dailyBirthOpen').click()")
        page.wait_for_timeout(150)
        daily = page.evaluate("""() => new Promise(res => {
          const y = document.querySelector('#dailyAsk [data-k="y"]');
          const m = document.querySelector('#dailyAsk [data-k="m"]');
          const d = document.querySelector('#dailyAsk [data-k="d"]');
          y.value = '１９９０'; m.value = '2'; d.value = '31';
          for (const x of [y, m, d]) x.dispatchEvent(new Event('input', {bubbles: true}));
          d.focus(); d.blur();
          setTimeout(() => {
            document.querySelector('#dailyAsk .da-btn').click();
            setTimeout(() => res({
              yv: y.value,
              dayErr: (document.querySelector('.field-error[data-for="dailyAsk_d"]') || {}).textContent || '',
              dayRow: !!document.querySelector('.da-row > .compact-row-error[data-for="dailyAsk_d"]'),
              genderErr: (document.querySelector('.field-error[data-for="dailyAsk_g"]') || {}).textContent || '',
              focus: document.activeElement && document.activeElement.getAttribute('data-k'),
              ox: document.documentElement.scrollWidth - innerWidth,
            }), 180);
          }, 100);
        })""")
        print("dailyAsk", daily)
        if daily["yv"] != "1990" or daily["dayErr"] != "2月没有31号" or not daily["dayRow"]:
            failures.append(f"首页首用生日全角/日期错误失败：{daily}")
        # 日期错误仍在那儿时不会再先报性别；修正日期后提交才到性别。
        page.evaluate("""() => {
          const d = document.querySelector('#dailyAsk [data-k="d"]');
          d.value = '15'; d.dispatchEvent(new Event('input', {bubbles: true}));
          document.querySelector('#dailyAsk .da-btn').click();
        }""")
        page.wait_for_timeout(180)
        gender = page.evaluate("""() => ({
          err: (document.querySelector('.field-error[data-for="dailyAsk_g"]') || {}).textContent || '',
          rowSpan: !!document.querySelector('.da-row > .field-error[data-for="dailyAsk_g"]'),
        })""")
        print("dailyAsk gender", gender)
        if gender["err"] != "性别会决定大运顺逆，先选一个" or not gender["rowSpan"]:
            failures.append(f"首页首用生日性别错误未贴字段/未整行占位：{gender}")
        page.evaluate("""() => {
          document.querySelector('#dailyAsk .da-gender').value = '女';
          document.querySelector('#dailyAsk .da-gender').dispatchEvent(new Event('change', {bubbles: true}));
          const y = document.querySelector('#dailyAsk [data-k="y"]');
          y.value = ''; y.dispatchEvent(new Event('input', {bubbles: true}));
          document.querySelector('#dailyAsk .da-btn').click();
        }""")
        page.wait_for_timeout(160)
        blank_daily = page.evaluate("""() => ({
          err: (document.querySelector('.field-error[data-for="dailyAsk_y"]') || {}).textContent || '',
          focus: document.activeElement && document.activeElement.getAttribute('data-k'),
        })""")
        print("dailyAsk blank year", blank_daily)
        if blank_daily["err"] != "出生年先填上哦" or blank_daily["focus"] != "y":
            failures.append(f"首页首用生日空年不是字段级必填文案：{blank_daily}")
        if daily["ox"] != 0:
            failures.append(f"首页首用生日横向溢出：{daily['ox']}")
        if errors:
            failures.append(f"首页首用生日 JS错误：{errors[:2]}")
        ctx.close()
        browser.close()
finally:
    srv.kill()

if failures:
    print("probe_round190_birth_numeric_validation FAIL")
    for failure in failures:
        print(" -", failure)
    sys.exit(1)
print("probe_round190_birth_numeric_validation PASS: 生辰数字失焦即贴字段，提交错误具体且不抢焦点")
