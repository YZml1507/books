#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""R208 回访首页快捷层/内容优先回归。

判据：
1. 已建档 360–560px 回访首页只把轻量心事直达层移到礼物前；完整功能宫格留在礼物后。
2. ≤359px 小屏、桌面和未建档首访不做前移，礼物/抽签保持内容优先。
3. 390px 第一枚签选项完整落在底部导航前；320px 不前移后同样完整可见。
4. 相对“心事条+整副宫格都压在礼物前”的旧排布，第一签文档位置显著上移。
5. 场景chip、更多玩法键盘展开、深色和无横向溢出不回退。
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

from probes.probe_round27_chat_hierarchy import free_port  # noqa: E402
from probes.probe_round29_daily_card import expanded_seed  # noqa: E402

VPS = (
    ("desktop1280", {"width": 1280, "height": 800}, ""),
    ("mobile390", {"width": 390, "height": 844}, ""),
    ("mobile360", {"width": 360, "height": 740}, ""),
    ("narrow320", {"width": 320, "height": 700}, ""),
    ("mobile390-dark", {"width": 390, "height": 844}, "dark"),
)


def seed(theme=""):
    js = expanded_seed()
    if theme:
        js += "\nlocalStorage.setItem('uiTheme','%s');" % theme
    return js


def main() -> int:
    try:
        from playwright.sync_api import sync_playwright
    except ImportError:
        print("probe_round208_home_quickstrip_content_first SKIP-ENV: playwright 未安装")
        return 2
    app_port = next((p for p in range(9460, 9495) if free_port(p)), None)
    if app_port is None:
        print("probe_round208_home_quickstrip_content_first SKIP-ENV: 无空闲端口")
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
            print("probe_round208_home_quickstrip_content_first SKIP-ENV: 服务未就绪")
            return 2
        base = f"http://127.0.0.1:{app_port}"

        audit = r"""() => {
          const q=s=>document.querySelector(s);
          const R=e=>{if(typeof e==='string')e=q(e);if(!e)return null;const r=e.getBoundingClientRect();return {y:r.y,b:r.bottom,h:r.height,w:r.width,docY:r.top+scrollY,vis:e.checkVisibility()};};
          const main=q('#homeMain'), gift=q('#homeMain > .home-gift'), acts=q('#homeMain > .ia-group[data-group="ask"]'), quick=q('#homeQuick');
          const kids=main?[...main.children]:[];
          return {
            ox:document.documentElement.scrollWidth-document.documentElement.clientWidth,
            cls:main?.className||'',kids:kids.map(e=>e.className||e.id),
            actionsFirst:main?.classList.contains('home-actions-first')||false,
            quickBeforeGift:!!(quick&&gift&&kids.indexOf(quick)>=0&&kids.indexOf(quick)<kids.indexOf(gift)),
            actsAfterGift:!!(acts&&gift&&kids.indexOf(acts)>kids.indexOf(gift)),
            quickInsideActs:!!(acts&&quick&&quick.parentElement===acts),
            navY:q('#bottomNav').getBoundingClientRect().top,
            quick:R(quick),scene:R('.scene-bar'),daily:R('.daily-card'),checkin:R('#dailyCheckin'),firstOpt:R('.checkin-opt'),grid:R('#funcGrid'),more:R('#funcMoreBtn'),
            chips:[...document.querySelectorAll('.scene-chip')].filter(e=>e.checkVisibility()).length,
            primary:[...document.querySelectorAll('#funcGrid > .func-card')].filter(e=>e.checkVisibility()).map(e=>e.dataset.view),
            sy:scrollY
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
                page.wait_for_timeout(1600)
                d = page.evaluate(audit)
                print(label, d)
                quick_first = 360 <= vp["width"] <= 560
                if d["ox"] > 0:
                    failures.append(f"{label} 横向溢出 {d['ox']}")
                if d["actionsFirst"] != quick_first or d["quickBeforeGift"] != quick_first:
                    failures.append(f"{label} 快捷层前移边界错误：{d['cls']} {d['kids']}")
                if quick_first:
                    if not d["actsAfterGift"] or d["quickInsideActs"]:
                        failures.append(f"{label} 宫格未留在礼物后：{d['kids']}")
                else:
                    if not d["quickInsideActs"]:
                        failures.append(f"{label} 非前移态 homeQuick 未回到功能组：{d['kids']}")
                if d["chips"] != 5:
                    failures.append(f"{label} 心事直达 chip 数/可见性回归：{d['chips']}")
                if d["primary"] != ["renge", "tarot", "bazi", "huangli", "chat"]:
                    failures.append(f"{label} 主宫格收合态变化：{d['primary']}")
                if not d["firstOpt"] or not d["firstOpt"]["vis"]:
                    failures.append(f"{label} 第一枚签选项不可见：{d['firstOpt']}")
                if vp["width"] == 390 and d["firstOpt"]["b"] >= d["navY"]:
                    failures.append(f"{label} 390 第一签仍未完整进首屏：{d['firstOpt']} nav={d['navY']}")
                if vp["width"] == 320 and d["firstOpt"]["b"] >= d["navY"] + 1:
                    failures.append(f"{label} 320 礼物优先后第一签仍未进首屏：{d['firstOpt']} nav={d['navY']}")

                if label == "mobile390":
                    improvement = page.evaluate(r"""() => {
                      const q=s=>document.querySelector(s),P=e=>e.getBoundingClientRect().top+scrollY;
                      const before={opt:P(q('.checkin-opt')),daily:P(q('.daily-card'))};
                      const main=q('#homeMain'),quick=q('#homeQuick'),acts=q('.ia-group[data-group="ask"]'),grid=q('#funcGrid'),gift=q('.home-gift');
                      acts.insertBefore(quick,grid);
                      main.insertBefore(acts,gift);
                      main.classList.remove('home-actions-first');
                      document.body.offsetHeight;
                      const after={opt:P(q('.checkin-opt')),daily:P(q('.daily-card'))};
                      return {newOpt:before.opt,newDaily:before.daily,oldOpt:after.opt,oldDaily:after.daily,
                        optGain:after.opt-before.opt,dailyGain:after.daily-before.daily};
                    }""")
                    print(label, "old-layout comparison", improvement)
                    if improvement["optGain"] < 180 or improvement["dailyGain"] < 180:
                        failures.append(f"{label} 相对旧双层导航上移不足：{improvement}")

                # 场景入口仍是真功能：解梦直达叶页；返回后更多玩法键盘展开。
                page.locator('.scene-chip[data-scene="dream"]').click()
                page.wait_for_selector('#view-dream.active', timeout=5000)
                page.locator('#viewBack').click()
                page.wait_for_timeout(260)
                page.focus('#funcMoreBtn')
                page.keyboard.press('Enter')
                page.wait_for_timeout(220)
                opened = page.evaluate(r"""() => ({
                  open:document.getElementById('funcGrid').classList.contains('more-open'),
                  aria:document.getElementById('funcMoreBtn').getAttribute('aria-expanded'),
                  taohua:document.querySelector('.func-card[data-view="taohua"]').checkVisibility(),
                  ox:document.documentElement.scrollWidth-document.documentElement.clientWidth
                })""")
                if not opened["open"] or opened["aria"] != "true" or not opened["taohua"] or opened["ox"] > 0:
                    failures.append(f"{label} 场景/更多玩法链路回归：{opened}")
                if errors:
                    failures.append(f"{label} 页面 JS 错误：" + " | ".join(errors[:3]))
                ctx.close()

            # 未建档首访仍礼物优先，且快捷层留在功能组里。
            ctx = browser.new_context(viewport={"width": 390, "height": 844}, service_workers="block")
            ctx.add_init_script("localStorage.setItem('xmguest','1');")
            page = ctx.new_page()
            errors = []
            page.on("pageerror", lambda e: errors.append(str(e)))
            page.goto(base + "/", wait_until="domcontentloaded")
            page.wait_for_timeout(1200)
            first = page.evaluate(r"""() => {
              const main=document.getElementById('homeMain'),quick=document.getElementById('homeQuick'),acts=document.querySelector('.ia-group[data-group="ask"]');
              return {cls:main.className,kids:[...main.children].map(e=>e.className||e.id),inside:quick.parentElement===acts,
                ox:document.documentElement.scrollWidth-document.documentElement.clientWidth};
            }""")
            print('first-run', first)
            if first["inside"] is not True or 'home-actions-first' in first["cls"] or first["ox"] > 0:
                failures.append(f"未建档首访被误重排：{first}")
            if errors:
                failures.append("first-run 页面 JS 错误：" + " | ".join(errors[:3]))
            ctx.close()
            browser.close()
    finally:
        srv.terminate()
        try:
            srv.wait(timeout=5)
        except subprocess.TimeoutExpired:
            srv.kill()

    if failures:
        print("probe_round208_home_quickstrip_content_first FAIL")
        for f in failures:
            print(" -", f)
        return 1
    print("probe_round208_home_quickstrip_content_first PASS desktop/mobile360/mobile390/narrow320/dark/first-run")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
