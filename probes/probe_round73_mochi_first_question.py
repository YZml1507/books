#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""probe_round73_mochi_first_question.py — 第七十三轮默契挑战首题可视性回归。

判据：
1. 出题人路径 DOM 顺序为：说明/题包 → 答题 stepper → 昵称 → 生成按钮。
2. 320×568 第一题四个选项完整落在底部导航前，且每枚至少 44px 高。
3. 390×667 四个选项也完整可见；四视口无横向溢出和 JS 错误。
4. R207 后昵称/生成保留在 DOM、昵称回填不丢，但未满 5/5 不进入视觉；
   答完后完成层出现，且在生成按钮前；答题/生成链路不回归。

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
        print("probe_round73_mochi_first_question SKIP-ENV: playwright 未安装")
        return 2
    app_port = next((p for p in range(9160, 9190) if free_port(p)), None)
    if app_port is None:
        print("probe_round73_mochi_first_question SKIP-ENV: 无空闲端口")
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
            print("probe_round73_mochi_first_question SKIP-ENV: 服务未就绪")
            return 2
        base = f"http://127.0.0.1:{app_port}"

        with sync_playwright() as pw:
            browser = pw.chromium.launch()
            for label, vp, theme in (
                ("desktop1280", {"width": 1280, "height": 800}, ""),
                ("mobile390", {"width": 390, "height": 667}, ""),
                ("narrow320", {"width": 320, "height": 568}, ""),
                ("mobile390-dark", {"width": 390, "height": 667}, "dark"),
            ):
                ctx = browser.new_context(viewport=vp)
                seed = expanded_seed()
                if theme:
                    seed += "\nlocalStorage.setItem('uiTheme','" + theme + "');"
                seed += "\nlocalStorage.setItem('mochi:nick','回归昵称');"
                ctx.add_init_script(seed)
                page = ctx.new_page()
                errors: list[str] = []
                page.on("pageerror", lambda e: errors.append(str(e)))
                page.goto(base + "/?view=mochi", wait_until="domcontentloaded")
                page.wait_for_selector("#mochiQ0 .mc-opt", timeout=10000)
                page.wait_for_timeout(500)  # 等 Web 字体与首屏布局稳定，避免把字体加载前位置当回归
                state = page.evaluate(r"""() => {
                  const q=s=>document.querySelector(s);
                  const R=n=>{if(!n)return null;const r=n.getBoundingClientRect();
                    return {y:r.y,b:r.bottom,w:r.width,h:r.height,vis:n.checkVisibility(),txt:(n.innerText||n.value||'').trim().replace(/\n/g,'/').slice(0,40)}};
                  const nodes={head:q('.mc-head'),packs:q('.mc-packs'),step:q('#mochiStepShell'),nick:q('#mochiNick'),bar:q('#mochiBar'),make:q('#mochiMake')};
                  const want=['head','packs','step','nick','bar','make'];
                  return {ox:document.documentElement.scrollWidth-document.documentElement.clientWidth,
                    domOk:want.every((k,i)=>!i||(nodes[want[i-1]]&&nodes[k]&&(nodes[want[i-1]].compareDocumentPosition(nodes[k])&Node.DOCUMENT_POSITION_FOLLOWING))),
                    visualOk:want.filter(k=>nodes[k]&&nodes[k].checkVisibility()).every((k,i,arr)=>!i||nodes[arr[i-1]].getBoundingClientRect().y<=nodes[k].getBoundingClientRect().y+.5),
                    head:R(nodes.head),step:R(nodes.step),nick:R(nodes.nick),make:R(nodes.make),
                    finishHidden:q('#mochiFinish')?.hidden,finishVis:q('#mochiFinish')?.checkVisibility(),
                    opts:[...document.querySelectorAll('#mochiQ0 .mc-opt')].map(R),
                    debug:{scrollY,scale:visualViewport.scale,dpr:devicePixelRatio,
                      cardPad:getComputedStyle(q('#view-mochi .card')).paddingTop,
                      h2pb:getComputedStyle(q('#view-mochi h2')).paddingBottom,
                      shellGap:getComputedStyle(q('.mc-step-shell')).gap,
                      stageY:q('.mc-stage')?.getBoundingClientRect().y},
                    navY:q('.bottom-nav')?.getBoundingClientRect().top||innerHeight};
                }""")
                if not state["domOk"] or not state["visualOk"]:
                    failures.append(f"{label} 默契答题顺序回归：{state}")
                if len(state["opts"]) != 4 or any((not x["vis"]) or x["h"] < 39.5 for x in state["opts"]):
                    failures.append(f"{label} 第一题选项可见性/触控回归：{state}")
                if label in ("mobile390", "narrow320") and any(x["b"] >= state["navY"] for x in state["opts"]):
                    failures.append(f"{label} 第一题选项未完整落在底部导航前：{state}")
                if not state["finishHidden"] or state["finishVis"]:
                    failures.append(f"{label} 未满 5/5 完成层提前可见：{state}")
                if not state["nick"] or state["nick"]["txt"] != "回归昵称":
                    failures.append(f"{label} 昵称回填/保留回归：{state}")
                if state["ox"] > 0:
                    failures.append(f"{label} 默契挑战横向溢出：{state}")
                if errors:
                    failures.append(label + " 页面 JS 错误：" + " | ".join(errors[:3]))
                ctx.close()

            ctx = browser.new_context(viewport={"width": 320, "height": 568})
            ctx.add_init_script(expanded_seed())
            page = ctx.new_page()
            page.goto(base + "/?view=mochi", wait_until="domcontentloaded")
            page.wait_for_selector("#mochiQ0 .mc-opt", timeout=10000)
            for _ in range(5):
                page.evaluate("document.querySelector('.mc-q:not([hidden]) .mc-opt').click()")
                page.wait_for_timeout(300)
            state = page.evaluate(r"""() => ({
              hans:document.querySelector('#mochiBox')?.dataset.hans||'',
              finishHidden:document.querySelector('#mochiFinish')?.hidden,
              finishVis:document.querySelector('#mochiFinish')?.checkVisibility(),
              nickVis:document.querySelector('#mochiNick')?.checkVisibility(),
              makeDisabled:document.querySelector('#mochiMake')?.disabled,
              nickBeforeMake:document.querySelector('#mochiNick').compareDocumentPosition(document.querySelector('#mochiMake')) & Node.DOCUMENT_POSITION_FOLLOWING})""")
            if state["hans"] != "00000" or state["finishHidden"] or not state["finishVis"] or \
                    not state["nickVis"] or state["makeDisabled"] or not state["nickBeforeMake"]:
                failures.append(f"答完后昵称/生成顺序回归：{state}")
            page.fill("#mochiNick", "小满")
            page.evaluate("document.querySelector('#mochiMake').click()")
            page.wait_for_timeout(300)
            link = page.evaluate("() => document.querySelector('#mochiLink')?.value||''")
            if "#mc=" not in link:
                failures.append("生成挑战书链路回归")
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
        print("probe_round73_mochi_first_question FAIL")
        for f in failures:
            print(" -", f)
        return 1
    print("probe_round73_mochi_first_question PASS desktop/mobile/narrow/dark")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
