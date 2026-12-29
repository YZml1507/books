#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""R86 首页移动场景入口触控/密度回归。

判据：
1. ≤560px 五个 scene-chip 全部直出且高 ≥44px；≥561px 不受移动密度规则污染。
2. 320/390px 品牌行收成单行 tagline，账号钮与主题钮不重叠；首个功能入口不因 chip 加高而后移。
3. 320×568 第五主入口至少有 8px 续滚线索；560×700 五个 chip 同排。
4. 鼠标/键盘点 scene-chip 仍直达对应视图；无横向溢出、无页面 JS 错误，深色不回退。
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

VPS = (
    ("desktop1280", {"width": 1280, "height": 800}, ""),
    ("boundary561", {"width": 561, "height": 700}, ""),
    ("mobile560", {"width": 560, "height": 700}, ""),
    ("mobile390", {"width": 390, "height": 844}, ""),
    ("narrow320", {"width": 320, "height": 568}, ""),
    ("narrow280", {"width": 280, "height": 568}, ""),
    ("mobile390-dark", {"width": 390, "height": 844}, "dark"),
)


def seed(theme=""):
    # 已建档、已见过新人条，但不触发回访横幅：本轮测量的是首页基础密度。
    lines = [
        "localStorage.setItem('xmguest','1');",
        "localStorage.setItem('welcomed','1');",
        "localStorage.setItem('birthdayGifted','1');",
        "localStorage.setItem('me',JSON.stringify({y:1995,m:5,d:20,h:9,g:'女',n:'阿雪'}));",
    ]
    if theme:
        lines.append("localStorage.setItem('uiTheme','%s');" % theme)
    return "\n".join(lines)


def main() -> int:
    try:
        from playwright.sync_api import sync_playwright
    except ImportError:
        print("probe_round86_scene_touch_density SKIP-ENV: playwright 未安装")
        return 2
    app_port = next((p for p in range(9396, 9435) if free_port(p)), None)
    if app_port is None:
        print("probe_round86_scene_touch_density SKIP-ENV: 无空闲端口")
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
            print("probe_round86_scene_touch_density SKIP-ENV: 服务未就绪")
            return 2
        base = f"http://127.0.0.1:{app_port}"

        audit = r"""() => {
          const q=s=>document.querySelector(s);
          const R=e=>{if(!e)return null;const r=e.getBoundingClientRect();return {x:r.x,y:r.y,b:r.bottom,r:r.right,h:r.height,w:r.width,vis:e.checkVisibility(),display:getComputedStyle(e).display};};
          return {
            ox:document.documentElement.scrollWidth-document.documentElement.clientWidth,
            vw:innerWidth,
            brand:R(q('.brand')), tag:R(q('.brand-tagline')), acct:R(q('.daily-acct')), themeToggle:R(q('.theme-toggle')),
            chips:[...document.querySelectorAll('.scene-chip')].map(e=>({...R(e),text:e.innerText,subDisplay:getComputedStyle(e.querySelector('i')).display})),
            renge:R(q('.func-card[data-view="renge"]')), tarot:R(q('.func-card[data-view="tarot"]')),
            chat:R(q('.func-card[data-view="chat"]')), more:R(q('#funcMoreBtn')), nav:R(q('#bottomNav')),
            primary:[...document.querySelectorAll('#funcGrid > .func-card')].filter(e=>e.checkVisibility()).map(e=>e.dataset.view),
            gridDisplay:getComputedStyle(q('#funcGrid')).display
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
                page.wait_for_timeout(1400)
                d = page.evaluate(audit)
                mobile = vp["width"] <= 560
                if d["ox"] > 0:
                    failures.append(f"{label} 横向溢出 {d['ox']}")
                if len(d["chips"]) != 5 or any(not c["vis"] for c in d["chips"]):
                    failures.append(f"{label} 五个场景入口未直出：{d['chips']}")
                if any(c["h"] < 44 for c in d["chips"]):
                    failures.append(f"{label} 场景入口低于 44px：{[c['h'] for c in d['chips']]}")
                if d["primary"] != ["renge", "tarot", "bazi", "huangli", "chat"]:
                    failures.append(f"{label} 主入口顺序/数量回归：{d['primary']}")
                if mobile:
                    if any(c["subDisplay"] != "none" for c in d["chips"]):
                        failures.append(f"{label} 移动副标题未按既有规则隐藏：{[c['subDisplay'] for c in d['chips']]}")
                    if d["tag"]["h"] > 21:
                        failures.append(f"{label} tagline 仍多行：{d['tag']}")
                    if d["acct"]["r"] > d["themeToggle"]["x"] - 2:
                        failures.append(f"{label} 账号钮碰到主题钮：acct={d['acct']} theme={d['themeToggle']}")
                    if vp["width"] == 560:
                        ys = {round(c["y"], 1) for c in d["chips"]}
                        if len(ys) != 1:
                            failures.append(f"{label} 560px 五场景未同排：{ys}")
                        if d["renge"]["y"] > 226:
                            failures.append(f"{label} 560px 功能行被压后：{d['renge']}")
                    if vp["width"] == 390:
                        if d["brand"]["h"] > 53 or d["renge"]["y"] > 264:
                            failures.append(f"{label} 390 首页密度回归：brand={d['brand']} renge={d['renge']}")
                    if vp["width"] == 320:
                        if d["brand"]["h"] > 53 or d["renge"]["y"] > 264:
                            failures.append(f"{label} 320 首页密度回归：brand={d['brand']} renge={d['renge']}")
                        peek = d["nav"]["y"] - d["chat"]["y"]
                        if peek < 8:
                            failures.append(f"{label} 320 第五入口续滚线索不足：peek={peek} chat={d['chat']} nav={d['nav']}")
                else:
                    if any(c["subDisplay"] == "none" for c in d["chips"]):
                        failures.append(f"{label} ≥561px 副标题被移动规则污染：{[c['subDisplay'] for c in d['chips']]}")
                    if d["gridDisplay"] != "grid" or d["renge"]["h"] < 100:
                        failures.append(f"{label} ≥561px 桌面网格被污染：{d['gridDisplay']} {d['renge']}")
                # 鼠标路径：昨晚做梦仍直达解梦。
                page.click('.scene-chip[data-scene="dream"]')
                page.wait_for_timeout(250)
                dest = page.evaluate(r"""() => ({hidden:document.getElementById('view-dream').hidden,vis:document.getElementById('view-dream').checkVisibility()})""")
                if dest["hidden"] or not dest["vis"]:
                    failures.append(f"{label} 点击昨晚做梦未直达解梦：{dest}")
                page.click("#viewBack")
                page.wait_for_timeout(220)
                # 键盘路径：挑个日子仍直达黄历。
                page.focus('.scene-chip[data-scene="huangli"]')
                page.keyboard.press("Enter")
                page.wait_for_timeout(250)
                dest = page.evaluate(r"""() => ({hidden:document.getElementById('view-huangli').hidden,vis:document.getElementById('view-huangli').checkVisibility()})""")
                if dest["hidden"] or not dest["vis"]:
                    failures.append(f"{label} 键盘挑个日子未直达黄历：{dest}")
                if errors:
                    failures.append(f"{label} 页面 JS 错误：" + " | ".join(errors[:3]))
                ctx.close()
            browser.close()
    finally:
        srv.terminate()
        try:
            srv.wait(timeout=5)
        except subprocess.TimeoutExpired:
            srv.kill()

    if failures:
        print("probe_round86_scene_touch_density FAIL")
        for f in failures:
            print(" -", f)
        return 1
    print("probe_round86_scene_touch_density PASS desktop/boundary/mobile/narrow/extra-narrow/dark")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
