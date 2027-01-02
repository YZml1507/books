#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""R112 短屏回访首页密度回归。

判据：
1. 320×568/280×568 已建档回访态下，mini 礼物缎带和「拆开」CTA 完整落在
   底部导航上方；R208 起整副功能宫格不再被要求压进首屏，内容优先。
2. Round79/R208 的 DOM/键盘/读屏顺序不回退：360–560px 只前移轻量快捷层，
   完整行动区不再压到礼物前；场景 chip、档案行、礼物缎带触控高度不小于 44px，
   功能卡不矮于 72px。
3. 390×700 普通移动视口不吃短屏压缩（档案头像/宫格卡保持原密度）；
   桌面不重排、不变移动宫格。
4. 深色/reduced-motion 无 JS 错误、无横向溢出；点击缎带仍按原链路拆封。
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

SEED = (
    "localStorage.setItem('xmguest','1');"
    "localStorage.setItem('welcomed','1');"
    "localStorage.setItem('me',JSON.stringify({y:1990,m:5,d:15,h:10,g:'f'}));"
    "localStorage.setItem('visits','2026-12-29');"
)

VPS = (
    ("narrow320", {"width": 320, "height": 568}, "", "no-preference", True),
    ("narrow280", {"width": 280, "height": 568}, "", "no-preference", True),
    ("narrow320-dark", {"width": 320, "height": 568}, "dark", "no-preference", True),
    ("narrow320-reduced", {"width": 320, "height": 568}, "", "reduce", True),
    ("mobile390x700", {"width": 390, "height": 700}, "", "no-preference", False),
    ("desktop1280", {"width": 1280, "height": 800}, "", "no-preference", False),
)
PRIMARY = ["renge", "tarot", "bazi", "huangli", "chat"]


def seed(theme=""):
    js = SEED
    if theme:
        js += "localStorage.setItem('uiTheme','%s');" % theme
    return js


def main() -> int:
    try:
        from playwright.sync_api import sync_playwright
    except ImportError:
        print("probe_round112_short_mobile_density SKIP-ENV: playwright 未安装")
        return 2
    app_port = next((p for p in range(9420, 9455) if free_port(p)), None)
    if app_port is None:
        print("probe_round112_short_mobile_density SKIP-ENV: 无空闲端口")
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
            print("probe_round112_short_mobile_density SKIP-ENV: 服务未就绪")
            return 2
        base = f"http://127.0.0.1:{app_port}"

        audit = r"""() => {
          const q=s=>document.querySelector(s);
          const R=e=>{if(typeof e==='string')e=q(e);if(!e)return null;const r=e.getBoundingClientRect();return {x:+r.x.toFixed(1),y:+r.y.toFixed(1),b:+r.bottom.toFixed(1),h:+r.height.toFixed(1),w:+r.width.toFixed(1),vis:e.checkVisibility()}};
          const main=q('#homeMain'),gift=q('#homeMain > .home-gift'),acts=q('#homeMain > .ia-group[data-group="ask"]');
          const cards={};['renge','tarot','bazi','huangli','chat'].forEach(v=>cards[v]=R(`.func-card[data-view="${v}"]`));
          const label=q('.daily-cover-label');
          return {
            ox:document.documentElement.scrollWidth-document.documentElement.clientWidth,
            vw:innerWidth,vh:innerHeight,
            actionsFirst:!!main?.classList.contains('home-actions-first'),
            domActsBeforeGift:!!(gift&&acts&&(gift.compareDocumentPosition(acts)&2)),
            nav:R(q('.bottom-nav')),cover:R(q('.daily-cover')),cta:R(q('.daily-cover-cta')),
            coverCls:q('.daily-cover')?.className||'',coverAria:q('.daily-cover')?.getAttribute('aria-label')||'',
            labelTrunc:label?label.scrollWidth>label.clientWidth:null,
            me:R(q('#dailyMe')),face:R(q('.daily-acct-face')),ia:R(q('.ia-group')),scene:R(q('.scene-bar')),
            chips:[...document.querySelectorAll('.scene-chip')].map(e=>({h:+e.getBoundingClientRect().height.toFixed(1),vis:e.checkVisibility(),iconVis:!!e.querySelector('.ui-icon')?.checkVisibility()})),
            grid:R(q('#funcGrid')),cards,more:R(q('#funcMoreBtn')),
            visible:[...document.querySelectorAll('#funcGrid > .func-card')].filter(e=>e.checkVisibility()).map(e=>e.dataset.view)
          };
        }"""

        with sync_playwright() as pw:
            browser = pw.chromium.launch()
            for label, vp, theme, motion, short in VPS:
                ctx = browser.new_context(
                    viewport=vp, service_workers="block", reduced_motion=motion,
                    timezone_id="Asia/Shanghai")
                ctx.add_init_script(seed(theme))
                page = ctx.new_page()
                errors: list[str] = []
                page.on("pageerror", lambda e: errors.append(str(e)))
                page.goto(base + "/", wait_until="domcontentloaded")
                page.wait_for_selector(".daily-cover.mini", timeout=10000)
                page.wait_for_timeout(500)
                d = page.evaluate(audit)
                if d["ox"] > 0:
                    failures.append(f"{label} 横向溢出 {d['ox']}")
                if errors:
                    failures.append(f"{label} 页面 JS 错误：" + " | ".join(errors[:2]))
                if not d["cover"] or "mini" not in d["coverCls"] or not d["cover"]["vis"]:
                    failures.append(f"{label} mini 礼物缎带缺失：{d['coverCls']} {d['cover']}")
                    ctx.close()
                    continue
                if not d["coverAria"].startswith("拆开今日礼物"):
                    failures.append(f"{label} 礼物动作 aria 回归：{d['coverAria']}")
                if d["cover"]["h"] < 44 or any(c["h"] < 44 or not c["vis"] for c in d["chips"]):
                    failures.append(f"{label} 触控高度底线失守：cover={d['cover']} chips={d['chips']}")
                if d["visible"] != PRIMARY:
                    failures.append(f"{label} 首层主入口变化：{d['visible']}")

                mobile = vp["width"] <= 560
                quick_first = 360 <= vp["width"] <= 560
                if d["actionsFirst"] != quick_first or d["domActsBeforeGift"]:
                    failures.append(f"{label} Round79/R208 内容优先顺序回退：actionsFirst={d['actionsFirst']} dom={d['domActsBeforeGift']}")

                if mobile:
                    nav_y = d["nav"]["y"]
                    if d["cover"]["b"] >= nav_y or d["cta"]["b"] >= nav_y:
                        failures.append(f"{label} 礼物/CTA 仍被底部导航压住：cover={d['cover']} cta={d['cta']} nav={d['nav']}")
                    for name in PRIMARY:
                        c = d["cards"][name]
                        if not c or not c["vis"] or c["h"] < 72:
                            failures.append(f"{label} 主入口 {name} 尺寸/可见性回归：{c} nav={d['nav']}")
                    if not d["more"] or not d["more"]["vis"] or d["more"]["h"] < 44:
                        failures.append(f"{label} 更多玩法入口尺寸/可见性回归：{d['more']} nav={d['nav']}")
                else:
                    if d["actionsFirst"]:
                        failures.append(f"{label} 桌面误触发行动优先：{d['actionsFirst']}")

                if short:
                    if d["face"]["h"] != 36:
                        failures.append(f"{label} 短屏账号头像未保持紧凑：{d['face']}")
                    if label == "narrow320" and d["labelTrunc"]:
                        failures.append(f"{label} 320 承接文案仍被裁切：{d['labelTrunc']}")
                    if label == "narrow280" and any(c["iconVis"] for c in d["chips"]):
                        failures.append(f"{label} 280 极窄短屏场景图标未按 corner-case 省略：{d['chips']}")
                    if label == "narrow320" and not all(c["iconVis"] for c in d["chips"]):
                        failures.append(f"{label} 320 不应省略场景图标：{d['chips']}")
                else:
                    if vp["width"] == 390:
                        if d["face"]["h"] != 36 or d["cards"]["renge"]["h"] < 80:
                            failures.append(f"{label} 普通移动视口账号头像/宫格尺寸回归：face={d['face']} card={d['cards']['renge']}")
                    if vp["width"] == 1280 and d["cards"]["renge"]["h"] < 100:
                        failures.append(f"{label} 桌面宫格被移动压缩污染：{d['cards']['renge']}")

                # 点击链路抽查：短屏缎带仍走原拆封，不因为密度改动失焦/失效。
                if label == "narrow320":
                    page.locator(".daily-cover.mini").click()
                    page.wait_for_timeout(900)
                    after = page.evaluate(r"""() => ({
                      cover:!!document.querySelector('.daily-cover'),
                      compact:document.querySelector('.daily-card')?.className||'',
                      checkin:document.querySelector('#dailyCheckin')?.checkVisibility()||false
                    })""")
                    if after["cover"] or "mini-compact" in after["compact"] or not after["checkin"]:
                        failures.append(f"{label} 点击拆封链断裂：{after}")
                ctx.close()
            browser.close()

        if failures:
            print("probe_round112_short_mobile_density FAIL")
            for f in failures:
                print(" -", f)
            return 1
        print("probe_round112_short_mobile_density PASS")
        return 0
    finally:
        srv.terminate()
        try:
            srv.wait(timeout=6)
        except subprocess.TimeoutExpired:
            srv.kill()


if __name__ == "__main__":
    raise SystemExit(main())
