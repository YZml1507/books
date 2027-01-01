#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""probe_round75_futureletter_layout.py — 第七十五轮未来信排版/主题切换回归。

判据：
1. 空 .fl-pend 不作为 flex item 换行，未来信入口与相邻手账行同为 44px。
2. 未来信 hover 与签册行一致：安静底色/边框，不整行变粉、无位移/粉影。
3. 窄屏在途/找回元信息按正文缩进、竖排且不出现孤悬分隔符。
4. 展开 19 张功能卡后连续切换日/夜/系统主题，卡片不空白、不消失。
5. 写信弹层在 320×568/深色下无横向溢出，输入与主按钮保持可读触控。

退出码：0 全绿；1 有回归；2 环境不可用。
"""
from __future__ import annotations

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


def main() -> int:
    try:
        from playwright.sync_api import sync_playwright
    except ImportError:
        print("probe_round75_futureletter_layout SKIP-ENV: playwright 未安装")
        return 2
    app_port = next((p for p in range(9200, 9235) if free_port(p)), None)
    if app_port is None:
        print("probe_round75_futureletter_layout SKIP-ENV: 无空闲端口")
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
            print("probe_round75_futureletter_layout SKIP-ENV: 服务未就绪")
            return 2
        base = f"http://127.0.0.1:{app_port}"

        with sync_playwright() as pw:
            browser = pw.chromium.launch()

            def open_home(ctx):
                page = ctx.new_page()
                errors: list[str] = []
                page.on("pageerror", lambda e: errors.append(str(e)))
                page.goto(base + "/", wait_until="domcontentloaded")
                page.wait_for_timeout(1300)
                page.evaluate("() => { const d=document.querySelector('.ck-journal'); if(d)d.open=true }")
                page.wait_for_timeout(120)
                return page, errors

            # 空态：幻影 flex 行消失；hover 与签册行同族。
            for label, vp, dark in (
                ("desktop", {"width": 1280, "height": 800}, False),
                ("mobile390", {"width": 390, "height": 844}, False),
                ("narrow320-dark", {"width": 320, "height": 568}, True),
            ):
                seed = expanded_seed()
                if dark:
                    seed += "\nlocalStorage.setItem('uiTheme','dark');"
                ctx = browser.new_context(viewport=vp)
                ctx.add_init_script(seed)
                page, errors = open_home(ctx)
                st = page.evaluate(r"""() => {
                  const q=s=>document.querySelector(s);const rr=e=>e?Math.round(e.getBoundingClientRect().height):0;
                  return {ox:document.documentElement.scrollWidth-document.documentElement.clientWidth,
                    flH:rr(q('.ck-fl')),sumH:rr(q('.ck-fl-sum')),albumH:rr(q('.ck-group-journal ~ .ck-album')),
                    pend:getComputedStyle(q('.fl-pend')).display,
                    theme:document.documentElement.dataset.theme||'aa'};
                }""")
                if st["flH"] != st["sumH"] or st["sumH"] != 44 or st["albumH"] != 44:
                    failures.append(f"{label} 未来信空态行高不一致：{st}")
                if st["pend"] != "none":
                    failures.append(f"{label} 空 .fl-pend 未隐藏：{st}")
                if st["ox"] > 0:
                    failures.append(f"{label} 横向溢出：{st['ox']}")
                if dark and st["theme"] != "dark":
                    failures.append(f"{label} 深色主题未应用：{st}")

                page.evaluate("() => { const a=document.querySelector('.ck-group-journal ~ .ck-album>summary'); if(a) a.scrollIntoView({block:'center'}); }")
                page.hover(".ck-group-journal ~ .ck-album>summary")
                page.wait_for_timeout(100)
                alb = page.evaluate(r"""() => { const cs=getComputedStyle(document.querySelector('.ck-group-journal ~ .ck-album>summary'));
                  return {color:cs.color,bg:cs.backgroundColor,border:cs.borderColor,transform:cs.transform,shadow:cs.boxShadow}; }""")
                page.mouse.move(4, 4)
                page.wait_for_timeout(100)
                page.evaluate("() => { const f=document.querySelector('.ck-fl-sum'); if(f) f.scrollIntoView({block:'center'}); }")
                page.hover(".ck-fl-sum")
                page.wait_for_timeout(100)
                fl = page.evaluate(r"""() => { const cs=getComputedStyle(document.querySelector('.ck-fl-sum'));
                  return {color:cs.color,bg:cs.backgroundColor,border:cs.borderColor,transform:cs.transform,shadow:cs.boxShadow}; }""")
                if fl["color"] != alb["color"]:
                    failures.append(f"{label} 未来信 hover 文字色与手账行不同族：fl={fl} album={alb}")
                if fl["transform"] != "none" or fl["shadow"] != "none":
                    failures.append(f"{label} 未来信 hover 几何/粉影回归：{fl}")
                if errors:
                    failures.append(label + " JS 错误：" + " | ".join(errors[:2]))
                ctx.close()

            # 在途/找回元信息：窄屏按正文缩进，竖排且无孤悬分隔符。
            future = ("localStorage.setItem('futureLetters',JSON.stringify(["
                      "{id:'a',text:'test',created:'2026-12-01',deliver:'2027-01-15',opened:false}]));")
            corrupt = "localStorage.setItem('futureLetters:corrupt','junk');"
            for label, extra, expect_sep in (
                ("mobile390-pending", future, False),
                ("mobile390-both", future + corrupt, False),
            ):
                ctx = browser.new_context(viewport={"width": 390, "height": 844})
                ctx.add_init_script(expanded_seed() + "\n" + extra)
                page, errors = open_home(ctx)
                st = page.evaluate(r"""() => {
                  const q=s=>document.querySelector(s);const x=e=>e?Math.round(e.getBoundingClientRect().x):0;
                  const cs=getComputedStyle(q('.fl-pend'));
                  return {ox:document.documentElement.scrollWidth-document.documentElement.clientWidth,
                    direction:cs.flexDirection,padding:cs.paddingLeft,
                    sep:[...document.querySelectorAll('.fl-pend-sep')].map(e=>getComputedStyle(e).display),
                    recoverX:x(q('.fl-recover')),countX:x(q('.fl-pend-count')),
                    txt:q('.ck-fl')?.innerText||''};
                }""")
                if st["direction"] != "column" or st["padding"] != "38px":
                    failures.append(f"{label} 未来信元信息窄屏缩进/竖排错位：{st}")
                if any(x != "none" for x in st["sep"]):
                    failures.append(f"{label} 未来信分隔符孤悬残留：{st}")
                xs = [v for v in (st["recoverX"], st["countX"]) if v]
                if xs and any(abs(v - xs[0]) > 2 for v in xs):
                    failures.append(f"{label} 找回/在途左缘不齐：{st}")
                if xs and abs(xs[0] - 84) > 4:
                    failures.append(f"{label} 元信息未对齐正文左缘：{st}")
                if st["ox"] > 0:
                    failures.append(f"{label} 横向溢出：{st['ox']}")
                if errors:
                    failures.append(label + " JS 错误：" + " | ".join(errors[:2]))
                ctx.close()

            # 写信弹层窄屏深色边界：不自作主张重构，但关键触控/字号/溢出不回归。
            ctx = browser.new_context(viewport={"width": 320, "height": 568})
            ctx.add_init_script(expanded_seed() + "\nlocalStorage.setItem('uiTheme','dark');")
            page, errors = open_home(ctx)
            page.click("#flWrite")
            page.wait_for_selector("#flText", timeout=5000)
            page.select_option("#flWhen", "__custom")
            page.wait_for_timeout(150)
            st = page.evaluate(r"""() => {
              const q=s=>document.querySelector(s);const rr=e=>e?Object.fromEntries(['w','h','b'].map(k=>[k,Math.round(e.getBoundingClientRect()[k==='w'?'width':k==='h'?'height':'bottom'])])):null;
              return {ox:document.documentElement.scrollWidth-document.documentElement.clientWidth,
                font:getComputedStyle(q('#flText')).fontSize,send:rr(q('#flSend')),
                date:rr(q('#flDate')),theme:document.documentElement.dataset.theme||'aa'};
            }""")
            if st["ox"] > 0 or st["font"] != "16px" or not st["send"] or st["send"]["h"] < 44 or not st["date"] or st["date"]["h"] < 44:
                failures.append(f"写信弹层窄屏深色边界回归：{st}")
            if errors:
                failures.append("写信弹层 JS 错误：" + " | ".join(errors[:2]))
            ctx.close()

            # 日夜间/系统主题切换：展开 18 张功能卡后不得出现整行空白。
            ctx = browser.new_context(viewport={"width": 390, "height": 844})
            ctx.add_init_script("localStorage.setItem('xmguest','1');")
            page = ctx.new_page()
            errors = []
            page.on("pageerror", lambda e: errors.append(str(e)))
            page.goto(base + "/", wait_until="domcontentloaded")
            page.wait_for_timeout(1300)
            page.click("#funcMoreBtn")
            page.wait_for_timeout(350)
            for cycle in range(3):
                page.click("#themeToggle")
                for wait_ms, tag in ((80, "early"), (520, "settled")):
                    page.wait_for_timeout(wait_ms)
                    rows = page.evaluate(r"""() => [...document.querySelectorAll('#funcGrid .func-card')].map(e=>{
                      const r=e.getBoundingClientRect(),cs=getComputedStyle(e);
                      return {w:r.width,h:r.height,op:cs.opacity,vis:cs.visibility,txt:(e.innerText||'').trim()};})""")
                    bad = [r for r in rows if r["w"] < 20 or r["h"] < 20 or r["op"] == "0" or r["vis"] != "visible" or not r["txt"]]
                    if len(rows) != 18 or bad:
                        failures.append(f"主题切换 cycle{cycle}-{tag} 功能卡空白：n={len(rows)} bad={bad[:3]}")
            if errors:
                failures.append("主题切换 JS 错误：" + " | ".join(errors[:2]))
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
        print("probe_round75_futureletter_layout FAIL")
        for f in failures:
            print(" -", f)
        return 1
    print("probe_round75_futureletter_layout PASS empty/hover/meta/modal/theme desktop mobile narrow dark")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
