#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""probe_round60_firstscreen_density.py — 第六十轮首页首屏密度回归。

判据：
1. 「更多玩法」吃掉全局 button margin，和 grid 同排入口对齐，不再跌到底部导航后。
2. R79 后移动入口改为约 52px 紧凑文本行；390×844 首屏底部导航前完整看到「更多玩法」。
3. 1280×800 桌面「更多玩法」完整落在首屏内；320×568 至少前四个主入口完整可见，第五入口露出续滚线索。
4. 压缩只发生在空白密度/导航形态：头像/场景入口/功能顺序/键盘开合/触达尺寸与横向溢出契约不回退。

退出码：0 全绿；1 有回归；2 环境不可用。
"""
from __future__ import annotations

import http.client
import os
import socket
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

EXPECTED_VISIBLE = ["renge", "tarot", "bazi", "huangli", "chat"]


def free_port(p: int) -> bool:
    with socket.socket() as s:
        return s.connect_ex(("127.0.0.1", p)) != 0


def seed_script(theme: str = "") -> str:
    js = (
        "localStorage.setItem('xmguest','1');"
        "localStorage.setItem('welcomed','1');"
        "localStorage.setItem('me',JSON.stringify({y:1995,m:5,d:20,h:9,g:'女',n:'阿雪'}));"
    )
    if theme:
        js += f"localStorage.setItem('uiTheme','{theme}');"
    return js


def main() -> int:
    try:
        from playwright.sync_api import sync_playwright
    except ImportError:
        print("probe_round60_firstscreen_density SKIP-ENV: playwright 未安装")
        return 2
    app_port = next((p for p in range(8876, 8905) if free_port(p)), None)
    if app_port is None:
        print("probe_round60_firstscreen_density SKIP-ENV: 无空闲端口")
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
            print("probe_round60_firstscreen_density SKIP-ENV: 服务未就绪")
            return 2
        base = f"http://127.0.0.1:{app_port}"

        audit_js = r"""() => {
          const R=e=>{const x=e.getBoundingClientRect();return{x:x.x,y:x.y,w:x.width,h:x.height,right:x.right,bottom:x.bottom}};
          const btn=document.getElementById('funcMoreBtn');
          const nav=document.querySelector('.bottom-nav');
          const first=document.querySelector('#funcGrid > .func-card');
          const cover=document.querySelector('.daily-cover');
          const face=document.querySelector('.daily-acct-face');
          const grid=document.getElementById('funcGrid');
          const name=btn.querySelector('.func-name');
          const cs=getComputedStyle(btn), gs=getComputedStyle(grid), fs=getComputedStyle(first);
          return {
            vw:innerWidth,vh:innerHeight,
            overflow:document.documentElement.scrollWidth-document.documentElement.clientWidth,
            btn:{...R(btn),marginTop:cs.marginTop,justify:cs.justifyContent,padTop:cs.paddingTop,
              text:btn.innerText,expanded:btn.getAttribute('aria-expanded')},
            nav:{...R(nav),display:getComputedStyle(nav).display},
            first:{...R(first),padTop:fs.paddingTop,padBottom:fs.paddingBottom},
            grid:{gap:gs.gap,...R(grid)},
            cover:{...R(cover),minHeight:getComputedStyle(cover).minHeight},
            face:face?{...R(face)}:null,
            name:name?{...R(name),text:name.textContent}:null,
            visible:[...document.querySelectorAll('#funcGrid > .func-card')].filter(e=>e.checkVisibility()).map(e=>e.dataset.view),
            chips:[...document.querySelectorAll('.scene-chip')].filter(e=>e.checkVisibility()).length,
            scene:{scrollW:document.querySelector('.scene-bar').scrollWidth,clientW:document.querySelector('.scene-bar').clientWidth}
          };
        }"""

        with sync_playwright() as pw:
            browser = pw.chromium.launch()
            for label, vp, theme in (
                ("desktop1280", {"width": 1280, "height": 800}, ""),
                ("mobile390", {"width": 390, "height": 844}, ""),
                ("narrow320", {"width": 320, "height": 568}, ""),
                ("mobile390-dark", {"width": 390, "height": 844}, "dark"),
            ):
                ctx = browser.new_context(viewport=vp)
                ctx.add_init_script(seed_script(theme))
                page = ctx.new_page()
                errors: list[str] = []
                page.on("pageerror", lambda e: errors.append(str(e)))
                page.goto(base + "/", wait_until="domcontentloaded")
                page.wait_for_timeout(1600)
                d = page.evaluate(audit_js)
                if d["overflow"] > 0:
                    failures.append(f"{label} 横向溢出 {d['overflow']}")
                if d["visible"] != EXPECTED_VISIBLE:
                    failures.append(f"{label} 主入口顺序回归：{d['visible']}")
                if d["chips"] != 5 or d["scene"]["scrollW"] > d["scene"]["clientW"] + 1:
                    failures.append(f"{label} 场景入口回归：{d['chips']} {d['scene']}")
                mobile = vp["width"] <= 560
                if mobile:
                    # R112：窄且矮（≤640px 高）的回访首屏有意的密度覆盖——
                    # 迷你礼物优先露出，宫格收为 8px gap / 6px padding。
                    short_mobile = vp["height"] <= 640
                    want_gap = "8px" if short_mobile else "10px"
                    want_pad = "6px" if short_mobile else "9px"
                    min_h = 72 if short_mobile else 78
                    if d["grid"]["gap"] != want_gap or d["first"]["padTop"] != want_pad or not (min_h <= d["first"]["h"] <= 94):
                        failures.append(f"{label} R90/R112 服务宫格样式未生效：grid={d['grid']} first={d['first']}")
                elif d["grid"]["gap"] != "12px" or d["first"]["padTop"] != "16px":
                    failures.append(f"{label} 桌面密度样式回退：grid={d['grid']} first={d['first']}")
                b = d["btn"]
                if b["marginTop"] != "0px":
                    failures.append(f"{label} 更多玩法仍吃全局外边距：{b}")
                if b["h"] < 44 or d["first"]["h"] < 44:
                    failures.append(f"{label} 触达高度被压坏：btn={b['h']} card={d['first']['h']}")
                if label.startswith("mobile"):
                    nav_top = d["nav"]["y"]
                    if b["bottom"] >= nav_top:
                        failures.append(f"{label} 更多玩法未完整落在底部导航前：{b} nav={d['nav']}")
                    if not d["name"] or nav_top - d["name"]["y"] < 8:
                        failures.append(f"{label} 更多玩法标题未形成可见线索：{d['name']} nav={d['nav']}")
                    if not d["face"] or abs(d["face"]["w"] - 36) > 1:
                        failures.append(f"{label} 移动账号头像尺寸回归：{d['face']}")
                    if d["cover"]["h"] > 136:
                        failures.append(f"{label} 移动封套高度回弹：{d['cover']}")
                if label == "desktop1280":
                    if b["bottom"] > d["vh"] + 1:
                        failures.append(f"{label} 桌面更多玩法仍被首屏裁切：{b} vh={d['vh']}")
                    if d["cover"]["h"] > 195:
                        failures.append(f"{label} 桌面封套死空白回弹：{d['cover']}")
                    if not d["face"] or abs(d["face"]["w"] - 36) > 1:
                        failures.append(f"{label} 桌面账号头像尺寸回归：{d['face']}")
                if label == "narrow320":
                    nav_top = d["nav"]["y"]
                    rows = page.evaluate(r"""() => ['renge','tarot','bazi','huangli','chat'].map(v=>{
                      const e=document.querySelector(`.func-card[data-view="${v}"]`);const r=e.getBoundingClientRect();return {v,y:r.y,b:r.bottom,h:r.height};
                    })""")
                    for row in rows:
                        if row["b"] >= nav_top + 1:
                            failures.append(f"{label} 窄屏主入口宫格未完整进首屏：{row} nav={d['nav']}")
                # 键盘开合仍必须可用；详细顺序由 round59 探针钉。
                page.focus("#funcMoreBtn")
                page.keyboard.press("Enter")
                page.wait_for_timeout(220)
                opened = page.evaluate("({open:document.getElementById('funcGrid').classList.contains('more-open'),aria:document.getElementById('funcMoreBtn').getAttribute('aria-expanded'),overflow:document.documentElement.scrollWidth-document.documentElement.clientWidth})")
                if not opened["open"] or opened["aria"] != "true" or opened["overflow"] > 0:
                    failures.append(f"{label} 更多玩法键盘展开回归：{opened}")
                if errors:
                    failures.append(label + " 页面 JS 错误：" + " | ".join(errors[:3]))
                ctx.close()
            browser.close()
    finally:
        try:
            srv.terminate()
            srv.wait(timeout=5)
        except Exception:
            try:
                srv.kill()
            except Exception:
                pass
    if failures:
        print("probe_round60_firstscreen_density FAIL")
        for f in failures:
            print(" -", f)
        return 1
    print("probe_round60_firstscreen_density PASS desktop/mobile/narrow/dark")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
