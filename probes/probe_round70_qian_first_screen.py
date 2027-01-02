#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""probe_round70_qian_first_screen.py — 第七十轮每日一签首屏回归。

判据：
1. 未抽签首访保留签筒图、七个主题与「一天一支」说明，主题不隐藏。
2. 320×568 下主题为两行（4+3），「摇一支今日签」完整落在底部导航前。
3. 主题触控高度不缩到 44px 以下；极窄屏签筒图降到 64px。
4. 点主题、摇签、出签面与历史入口链路不回归。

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
        print("probe_round70_qian_first_screen SKIP-ENV: playwright 未安装")
        return 2
    app_port = next((p for p in range(9056, 9085) if free_port(p)), None)
    if app_port is None:
        print("probe_round70_qian_first_screen SKIP-ENV: 无空闲端口")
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
            print("probe_round70_qian_first_screen SKIP-ENV: 服务未就绪")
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
                ctx.add_init_script(seed)
                page = ctx.new_page()
                errors: list[str] = []
                page.on("pageerror", lambda e: errors.append(str(e)))
                page.goto(base + "/?view=qian", wait_until="domcontentloaded")
                page.wait_for_selector(".qian-draw", timeout=15000)
                page.wait_for_timeout(180)
                state = page.evaluate(r"""() => {
                  const q=s=>document.querySelector(s);
                  const R=n=>{if(!n)return null;const r=n.getBoundingClientRect();
                    return {x:r.x,y:r.y,b:r.bottom,w:r.width,h:r.height,vis:n.checkVisibility(),txt:(n.innerText||'').trim()};};
                  const chips=[...document.querySelectorAll('.qian-tpick')].map(R);
                  const nav=q('.bottom-nav')?.getBoundingClientRect();
                  return {ox:document.documentElement.scrollWidth-document.documentElement.clientWidth,
                    img:R(q('.qian-tube-img')),title:R(q('.qian-tube-t')),chips,
                    rows:[...new Set(chips.map(x=>Math.round(x.y)))].length,
                    firstRow:chips.filter(x=>Math.round(x.y)===Math.round(chips[0]?.y||0)).length,
                    draw:R(q('.qian-draw')),note:R(q('.qian-note')),navY:nav?nav.top:0};
                }""")
                if state["ox"] > 0:
                    failures.append(f"{label} 每日一签横向溢出：{state}")
                if len(state["chips"]) != 7 or any(not x["vis"] or x["h"] < 43.5 for x in state["chips"]):
                    failures.append(f"{label} 主题 chips 可见性/触控回归：{state}")
                if not state["img"] or not state["img"]["vis"] or not state["note"] or not state["note"]["vis"]:
                    failures.append(f"{label} 签筒视觉或规则说明缺失：{state}")
                if label == "narrow320":
                    if state["rows"] != 2 or state["firstRow"] != 4:
                        failures.append(f"窄屏主题未按 4+3 两行排列：{state}")
                    if state["img"]["w"] > 65:
                        failures.append(f"窄屏签筒图未降密度：{state}")
                    if not state["draw"] or state["draw"]["b"] >= state["navY"]:
                        failures.append(f"窄屏摇签 CTA 未完整落在底部导航前：{state}")
                if label == "mobile390" and (not state["draw"] or state["draw"]["b"] >= state["navY"]):
                    failures.append(f"390 摇签 CTA 未完整落在底部导航前：{state}")
                if errors:
                    failures.append(label + " 页面 JS 错误：" + " | ".join(errors[:3]))
                ctx.close()

            ctx = browser.new_context(viewport={"width": 320, "height": 568})
            ctx.add_init_script(expanded_seed())
            page = ctx.new_page()
            page.goto(base + "/?view=qian", wait_until="domcontentloaded")
            page.wait_for_selector(".qian-draw", timeout=15000)
            page.evaluate("document.querySelector('[data-t=\"事业\"]').click()")
            picked = page.evaluate("() => document.querySelector('[data-t=\"事业\"]').className")
            if "is-on" not in picked:
                failures.append(f"主题点选状态回归：{picked}")
            page.evaluate("document.querySelector('.qian-draw').click()")
            page.wait_for_selector(".qian-slip", timeout=15000)
            drawn = page.evaluate(r"""() => ({
              topic:(document.querySelector('.qian-topic-tag')||{}).innerText||'',
              hist:!!document.querySelector('.qian-hist'),
              share:!!document.querySelector('[data-qian="share"]')})""")
            if "事业" not in drawn["topic"] or not drawn["hist"] or not drawn["share"]:
                failures.append(f"摇签结果链路回归：{drawn}")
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
        print("probe_round70_qian_first_screen FAIL")
        for f in failures:
            print(" -", f)
        return 1
    print("probe_round70_qian_first_screen PASS desktop/mobile/narrow/dark")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
