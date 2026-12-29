#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""probe_round69_taohua_first_form.py — 第六十九轮桃花首填回归。

判据：
1. 默认首屏只暴露年月日/性别；时辰、历法、时辰对照在明确命名的选填抽屉内。
2. 390×667 / 320×568 下「测测桃花」完整落在底部导航前，四字段窄屏一行不裁切。
3. 抽屉展开后时辰/历法/时辰对照仍可用；点对照可填时辰并自动收起对照。
4. 提交 payload 保留 hour/hour_known/gender/lunar 语义。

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
        print("probe_round69_taohua_first_form SKIP-ENV: playwright 未安装")
        return 2
    app_port = next((p for p in range(9026, 9055) if free_port(p)), None)
    if app_port is None:
        print("probe_round69_taohua_first_form SKIP-ENV: 无空闲端口")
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
            print("probe_round69_taohua_first_form SKIP-ENV: 服务未就绪")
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
                page.goto(base + "/?view=taohua", wait_until="domcontentloaded")
                page.wait_for_timeout(650)
                state = page.evaluate(r"""() => {
                  const q=s=>document.querySelector(s);
                  const R=n=>{if(!n)return null;const r=n.getBoundingClientRect();
                    return {x:r.x,y:r.y,b:r.bottom,w:r.width,h:r.height,c:n.clientWidth,s:n.scrollWidth,vis:n.checkVisibility()};};
                  const nav=q('.bottom-nav')?.getBoundingClientRect();
                  return {
                    ox:document.documentElement.scrollWidth-document.documentElement.clientWidth,
                    fields:['th_year','th_month','th_day','th_gender'].map(id=>({id,...R(document.getElementById(id))})),
                    hourInMore:!!q('#thMore #th_hour'),calInMore:!!q('#thMore #th_cal'),
                    hourVis:q('#th_hour')?.checkVisibility(),calVis:q('#th_cal')?.checkVisibility(),
                    cheatVis:q('#th_hour_cheat')?.checkVisibility(),moreVis:q('#thMore')?.checkVisibility(),
                    moreOpen:q('#thMore')?.open,summary:q('#thMore summary')?.innerText.trim()||'',
                    submit:R(q('#thSubmit')),navY:nav?nav.top:0
                  };
                }""")
                if state["ox"] > 0:
                    failures.append(f"{label} 桃花首填横向溢出：{state}")
                if not state["hourInMore"] or not state["calInMore"] or \
                        state["hourVis"] or state["calVis"] or state["cheatVis"] or \
                        not state["moreVis"] or state["moreOpen"]:
                    failures.append(f"{label} 桃花选填抽屉可见性回归：{state}")
                if state["summary"] != "选填：时辰/历法":
                    failures.append(f"{label} 桃花抽屉命名回归：{state}")
                if any(not x["vis"] for x in state["fields"]):
                    failures.append(f"{label} 桃花必填字段未露出：{state}")
                if label in ("mobile390", "narrow320"):
                    ys = {round(x["y"], 1) for x in state["fields"]}
                    if len(ys) != 1 or any(x["s"] > x["c"] + 1 for x in state["fields"]):
                        failures.append(f"{label} 桃花四字段密度回归：{state}")
                    if not state["submit"] or state["submit"]["b"] >= state["navY"]:
                        failures.append(f"{label} 桃花主 CTA 未完整落在底部导航前：{state}")
                if errors:
                    failures.append(label + " 页面 JS 错误：" + " | ".join(errors[:3]))
                ctx.close()

            ctx = browser.new_context(viewport={"width": 320, "height": 568})
            ctx.add_init_script(expanded_seed())
            page = ctx.new_page()
            caps: list[dict] = []
            def capture(req):
                if "/api/taohua" in req.url and req.method == "POST" and req.post_data:
                    try:
                        caps.append(json.loads(req.post_data))
                    except Exception:
                        pass
            page.on("request", capture)
            page.goto(base + "/?view=taohua", wait_until="domcontentloaded")
            page.wait_for_timeout(650)
            page.select_option("#th_gender", "女")
            page.evaluate("document.querySelector('#thMore').open=true")
            page.wait_for_timeout(120)
            page.fill("#th_hour", "19")
            page.select_option("#th_cal", "lunar")
            page.wait_for_timeout(120)
            drawer = page.evaluate(r"""() => {
              const q=s=>document.querySelector(s);
              return {hourVis:q('#th_hour')?.checkVisibility(),calVis:q('#th_cal')?.checkVisibility(),
                leapVis:q('#f_th_leap')?.checkVisibility(),cheatVis:q('#th_hour_cheat')?.checkVisibility(),
                cheatInRow:!!q('.th-optional-row #th_hour_cheat')};
            }""")
            if not all(drawer.values()):
                failures.append(f"桃花抽屉展开后控件缺失：{drawer}")
            page.evaluate("document.querySelector('#th_hour_cheat').open=true")
            page.evaluate("document.querySelector('#th_hour_cheat [data-h=\"19\"]').click()")
            page.wait_for_timeout(120)
            picked = page.evaluate(r"""() => ({v:document.getElementById('th_hour').value,
              open:document.getElementById('th_hour_cheat').open})""")
            if picked != {"v": "19", "open": False}:
                failures.append(f"桃花时辰对照回填回归：{picked}")
            page.evaluate("document.querySelector('#thSubmit').click()")
            page.wait_for_selector("#thResult .th-result-card", timeout=12000)
            if not caps:
                failures.append("桃花提交 payload 未捕获")
            else:
                body = caps[-1]
                if body.get("hour") != 19 or body.get("hour_known") is not True or \
                        body.get("gender") != "女" or body.get("calendar_type") != "lunar" or \
                        not all(isinstance(body.get(k), int) for k in ("lunar_year", "lunar_month", "lunar_day")):
                    failures.append(f"桃花 payload 语义回归：{body}")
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
        print("probe_round69_taohua_first_form FAIL")
        for f in failures:
            print(" -", f)
        return 1
    print("probe_round69_taohua_first_form PASS desktop/mobile/narrow/dark")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
