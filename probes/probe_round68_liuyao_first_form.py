#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""probe_round68_liuyao_first_form.py — 第六十八轮六爻首填回归。

判据：
1. 默认铜钱起卦：年月日/时辰与时辰对照一起隐藏，问题仍可见，固定编号抽屉可见。
2. 390×667 / 320×568 下「摇一卦」完整落在底部导航前。
3. 切时间起卦：年月日时辰、时辰对照恢复；固定编号抽屉隐藏；窄屏四字段一行不溢出。
4. coins 提交不带年月日、可带 seed；time 提交仍带年月日时辰。

退出码：0 全绿；1 有回归；2 环境不可用。
"""
from __future__ import annotations

import http.client
import json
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
        print("probe_round68_liuyao_first_form SKIP-ENV: playwright 未安装")
        return 2
    app_port = next((p for p in range(8996, 9025) if free_port(p)), None)
    if app_port is None:
        print("probe_round68_liuyao_first_form SKIP-ENV: 无空闲端口")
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
            print("probe_round68_liuyao_first_form SKIP-ENV: 服务未就绪")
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
                page.goto(base + "/?view=liuyao", wait_until="domcontentloaded")
                page.wait_for_timeout(600)
                state = page.evaluate(r"""() => {
                  const q=s=>document.querySelector(s);
                  const R=n=>{if(!n)return null;const r=n.getBoundingClientRect();
                    return {x:r.x,y:r.y,b:r.bottom,w:r.width,h:r.height,c:n.clientWidth,s:n.scrollWidth};};
                  const nav=q('.bottom-nav')?.getBoundingClientRect();
                  return {
                    ox:document.documentElement.scrollWidth-document.documentElement.clientWidth,
                    methodVis:q('#ly_method')?.checkVisibility(),qVis:q('#ly_question')?.checkVisibility(),
                    hourVis:q('#ly_hour')?.checkVisibility(),cheatVis:q('#ly_hour_cheat')?.checkVisibility(),
                    seedVis:q('#lySeedDrawer')?.checkVisibility(),seedSummary:q('#lySeedDrawer summary')?.innerText.trim()||'',
                    seedOpen:q('#lySeedDrawer')?.open,submit:R(q('#lySubmit')),navY:nav?nav.top:0
                  };
                }""")
                if state["ox"] > 0:
                    failures.append(f"{label} 六爻首填横向溢出：{state}")
                if not (state["methodVis"] and state["qVis"] and state["seedVis"]) or \
                        state["hourVis"] or state["cheatVis"] or state["seedOpen"]:
                    failures.append(f"{label} 铜钱起卦可见性回归：{state}")
                if state["seedSummary"] != "高级：固定编号":
                    failures.append(f"{label} 固定编号抽屉命名回归：{state}")
                if label in ("mobile390", "narrow320") and \
                        (not state["submit"] or state["submit"]["b"] >= state["navY"]):
                    failures.append(f"{label} 六爻主 CTA 未完整落在底部导航前：{state}")
                page.select_option("#ly_method", "time")
                page.wait_for_timeout(160)
                timed = page.evaluate(r"""() => {
                  const q=s=>document.querySelector(s);
                  const R=n=>{const r=n.getBoundingClientRect();return {x:r.x,y:r.y,w:r.width,h:r.height,c:n.clientWidth,s:n.scrollWidth,vis:n.checkVisibility()};};
                  return {ox:document.documentElement.scrollWidth-document.documentElement.clientWidth,
                    fields:['ly_year','ly_month','ly_day','ly_hour'].map(id=>({id,...R(document.getElementById(id))})),
                    cheatVis:q('#ly_hour_cheat')?.checkVisibility(),seedVis:q('#lySeedDrawer')?.checkVisibility()};
                }""")
                if timed["ox"] > 0 or not timed["cheatVis"] or timed["seedVis"] or \
                        any(not x["vis"] for x in timed["fields"]):
                    failures.append(f"{label} 时间起卦可见性回归：{timed}")
                if label in ("mobile390", "narrow320"):
                    ys = {round(x["y"], 1) for x in timed["fields"]}
                    if len(ys) != 1 or any(x["s"] > x["c"] + 1 for x in timed["fields"]):
                        failures.append(f"{label} 时间起卦四字段密度回归：{timed}")
                if errors:
                    failures.append(label + " 页面 JS 错误：" + " | ".join(errors[:3]))
                ctx.close()

            ctx = browser.new_context(viewport={"width": 320, "height": 568})
            ctx.add_init_script(expanded_seed())
            page = ctx.new_page()
            caps: list[dict] = []
            def capture(req):
                if "/api/liuyao" in req.url and req.method == "POST" and req.post_data:
                    try:
                        caps.append(json.loads(req.post_data))
                    except Exception:
                        pass
            page.on("request", capture)
            page.goto(base + "/?view=liuyao", wait_until="domcontentloaded")
            page.wait_for_timeout(600)
            page.evaluate("document.querySelector('#lySeedDrawer').open=true")
            page.fill("#ly_seed", "7")
            page.fill("#ly_question", "工作会顺利吗")
            page.evaluate("document.querySelector('#lySubmit').click()")
            page.wait_for_selector("#lyResult .ly-result-card", timeout=12000)
            page.select_option("#ly_method", "time")
            page.wait_for_timeout(150)
            page.fill("#ly_question", "感情会顺利吗")
            page.evaluate("document.querySelector('#lySubmit').click()")
            page.wait_for_timeout(800)
            if len(caps) < 2:
                failures.append(f"六爻两次提交未完整捕获：{caps}")
            else:
                coins, timed = caps[0], caps[-1]
                if coins.get("method") != "coins" or coins.get("seed") != 7 or \
                        any(k in coins for k in ("year", "month", "day", "hour")):
                    failures.append(f"coins payload 回归：{coins}")
                if timed.get("method") != "time" or not all(
                        isinstance(timed.get(k), int) for k in ("year", "month", "day", "hour")):
                    failures.append(f"time payload 回归：{timed}")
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
        print("probe_round68_liuyao_first_form FAIL")
        for f in failures:
            print(" -", f)
        return 1
    print("probe_round68_liuyao_first_form PASS desktop/mobile/narrow/dark")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
