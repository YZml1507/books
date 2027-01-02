#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""R80 首访生日礼物表单窄屏回归。

判据：
1. 320×568 首访礼物表单的年/月/日/时辰同排，性别/历法/主按钮同排；
   主按钮与说明完整落在底部导航前。
2. 选择农历出现闰月行后，主按钮与说明仍完整可见。
3. 390/desktop/深色不回退；未建档首访仍是礼物优先，不触发 R79 回访重排。
4. 输入真实两位数/四位数后不裁切，无横向溢出、无页面 JS 错误。
"""
import http.client
import os
import subprocess
import sys
import time

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
for _p in (ROOT, os.path.join(ROOT, "src")):
    if _p not in sys.path:
        sys.path.insert(0, _p)
try:
    sys.stdout.reconfigure(encoding="utf-8")
except Exception:
    pass

from probes.probe_round27_chat_hierarchy import free_port, rich_seed  # noqa: E402

VPS = (
    ("desktop1280", {"width": 1280, "height": 800}, ""),
    ("mobile390", {"width": 390, "height": 667}, ""),
    ("narrow320", {"width": 320, "height": 568}, ""),
    ("mobile390-dark", {"width": 390, "height": 667}, "dark"),
)


def seed(theme=""):
    js = "localStorage.setItem('xmguest','1');"
    if theme:
        js += "\nlocalStorage.setItem('uiTheme','%s');" % theme
    return js


def main() -> int:
    try:
        from playwright.sync_api import sync_playwright
    except ImportError:
        print("probe_round80_daily_gift_form SKIP-ENV: playwright 未安装")
        return 2
    app_port = next((p for p in range(9400, 9435) if free_port(p)), None)
    if app_port is None:
        print("probe_round80_daily_gift_form SKIP-ENV: 无空闲端口")
        return 2
    env = dict(os.environ)
    env["PYTHONPATH"] = os.pathsep.join([ROOT, os.path.join(ROOT, "src")])
    env["PYTHONIOENCODING"] = "utf-8"
    env["BOOKS_LLM_DISABLE"] = "1"
    srv = subprocess.Popen(
        [sys.executable, "-m", "uvicorn", "web.app:app",
         "--host", "127.0.0.1", "--port", str(app_port),
         "--log-level", "warning"],
        cwd=ROOT, env=env, stdout=subprocess.DEVNULL,
        stderr=subprocess.STDOUT)
    failures: list[str] = []
    try:
        deadline = time.time() + 90
        while time.time() < deadline:
            try:
                c = http.client.HTTPConnection("127.0.0.1", app_port, timeout=3)
                c.request("GET", "/api/health")
                if c.getresponse().status == 200:
                    break
            except Exception:
                time.sleep(0.5)
        else:
            print("probe_round80_daily_gift_form SKIP-ENV: 服务未就绪")
            return 2
        base = f"http://127.0.0.1:{app_port}"

        audit = r"""() => {
          const q=s=>document.querySelector(s);
          const R=s=>{const e=q(s);if(!e)return null;const r=e.getBoundingClientRect();return {x:r.x,y:r.y,b:r.bottom,w:r.width,h:r.height,vis:e.checkVisibility()};};
          const inps=[...document.querySelectorAll('#dailyAsk input.da-in')].map(e=>{const r=e.getBoundingClientRect();return {k:e.dataset.k,y:r.y,b:r.bottom,w:r.width,cw:e.clientWidth,sw:e.scrollWidth,vis:e.checkVisibility()};});
          const main=q('#homeMain'), gift=q('#homeMain > .home-gift'), acts=q('#homeMain > .ia-group[data-group="ask"]');
          return {
            ox:document.documentElement.scrollWidth-document.documentElement.clientWidth,
            ask:R('#dailyAsk'), cover:R('.daily-cover'), row:R('.da-row'),
            inps, gender:R('.da-gender'), cal:R('.da-cal'), leap:R('.da-leapw'), btn:R('.da-btn'), note:R('.da-note'), nav:R('#bottomNav'),
            btnText:q('.da-btn')?.innerText||'', actionsFirst:main?.classList.contains('home-actions-first')||false,
            domActsBeforeGift:!!(gift&&acts&&(gift.compareDocumentPosition(acts)&2)),
            theme:document.documentElement.dataset.theme||''
          };
        }"""

        with sync_playwright() as pw:
            browser = pw.chromium.launch()
            for label, vp, theme in VPS:
                ctx = browser.new_context(viewport=vp, service_workers="block")
                ctx.add_init_script(seed(theme))
                page = ctx.new_page()
                errors: list[str] = []
                page.on("pageerror", lambda e: errors.append(str(e)))
                page.goto(base + "/", wait_until="domcontentloaded")
                page.wait_for_timeout(1000)
                # R172：表单布局仍按真实用户路径验收——点封面的生日增强旁路展开。
                page.click('#dailyBirthOpen')
                page.wait_for_selector('#dailyAsk:not([hidden])', timeout=5000)
                page.wait_for_timeout(250)
                d = page.evaluate(audit)
                mobile = vp["width"] <= 560
                if d["ox"] > 0:
                    failures.append(f"{label} 横向溢出 {d['ox']}")
                if not d["ask"]["vis"] or not d["cover"]["vis"]:
                    failures.append(f"{label} 点封面后礼物封面/表单未正常展开：{d['ask']} {d['cover']}")
                if d["actionsFirst"] or d["domActsBeforeGift"]:
                    failures.append(f"{label} 首访礼物优先顺序被 R79 污染：{d}")
                ys = {x["k"]: x["y"] for x in d["inps"]}
                if len(set(round(v) for v in ys.values())) != 1:
                    failures.append(f"{label} 年月日时辰未同排：{d['inps']}")
                if not (abs(d["gender"]["y"] - d["cal"]["y"]) < 2 and
                        abs(d["gender"]["y"] - d["btn"]["y"]) < 2):
                    failures.append(f"{label} 性别/历法/主按钮未同排：{d['gender']} {d['cal']} {d['btn']}")
                if mobile:
                    nav_y = d["nav"]["y"]
                    if d["btn"]["b"] >= nav_y or d["note"]["b"] >= nav_y:
                        failures.append(f"{label} 主按钮/说明未完整在导航前：btn={d['btn']} note={d['note']} nav={d['nav']}")
                if any((not x["vis"]) or x["w"] < 44 for x in d["inps"]):
                    failures.append(f"{label} 日期输入可见性或触控宽度不足：{d['inps']}")
                # 填满真实值后仍要完整可读；不因窄屏裁掉两位数/四位数。
                page.fill('#dailyAsk input[data-k="y"]', "1990")
                page.fill('#dailyAsk input[data-k="m"]', "12")
                page.fill('#dailyAsk input[data-k="d"]', "31")
                page.fill('#dailyAsk input[data-k="h"]', "23")
                page.wait_for_timeout(80)
                clip = page.evaluate(r"""() => [...document.querySelectorAll('#dailyAsk input.da-in')].map(e=>({k:e.dataset.k,cw:e.clientWidth,sw:e.scrollWidth,value:e.value}))""")
                bad = [x for x in clip if x["sw"] > x["cw"] + 1]
                if bad:
                    failures.append(f"{label} 输入值被裁切：{bad} all={clip}")
                # 农历闰月行出现后，窄屏主行动仍不能掉到底部导航下。
                page.select_option("#dailyAsk .da-cal", "lunar")
                page.wait_for_timeout(120)
                lunar = page.evaluate(audit)
                if mobile:
                    if not lunar["leap"]["vis"]:
                        failures.append(f"{label} 农历闰月行未出现：{lunar['leap']}")
                    if lunar["btn"]["b"] >= lunar["nav"]["y"] or lunar["note"]["b"] >= lunar["nav"]["y"]:
                        failures.append(f"{label} 农历态主按钮/说明掉出首屏：btn={lunar['btn']} note={lunar['note']} nav={lunar['nav']}")
                    if lunar["ox"] > 0:
                        failures.append(f"{label} 农历态横向溢出 {lunar['ox']}")
                if errors:
                    failures.append(f"{label} 页面 JS 错误：" + " | ".join(errors[:3]))
                ctx.close()

            # 已建档回访仍由 R79 规则接管；本轮换行规则不得破坏行动优先。
            # R208：≤359px 小屏不再前移快捷层；这里用 390px 钉住回访移动态。
            ctx = browser.new_context(viewport={"width": 390, "height": 844}, service_workers="block")
            ctx.add_init_script(rich_seed(False))
            page = ctx.new_page()
            errors = []
            page.on("pageerror", lambda e: errors.append(str(e)))
            page.goto(base + "/", wait_until="domcontentloaded")
            page.wait_for_timeout(1200)
            back = page.evaluate(r"""() => ({
              askHidden:document.getElementById('dailyAsk').hidden,
              actionsFirst:document.getElementById('homeMain').classList.contains('home-actions-first'),
              ox:document.documentElement.scrollWidth-document.documentElement.clientWidth
            })""")
            if not back["askHidden"] or not back["actionsFirst"] or back["ox"] > 0:
                failures.append(f"回访首页规则回退：{back}")
            if errors:
                failures.append("回访页 JS 错误：" + " | ".join(errors[:3]))
            ctx.close()
            browser.close()
    finally:
        srv.terminate()
        try:
            srv.wait(timeout=5)
        except subprocess.TimeoutExpired:
            srv.kill()

    if failures:
        print("probe_round80_daily_gift_form FAIL")
        for f in failures:
            print(" -", f)
        return 1
    print("probe_round80_daily_gift_form PASS desktop/mobile/narrow/dark/lunar/returning")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
