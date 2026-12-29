#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""probe_round65_bazi_first_form.py — 第六十五轮八字首填表单回归。

判据：
1. 出生地继续留在主表单；hour/question 收进 #baziAdvanced 且位于分钟前。
2. 抽屉关闭时主 CTA 在 390×667 / 320×568 都完整落在底部导航前。
3. 320px 年月日性别一行可读，日期两位数不裁切。
4. 打开抽屉后 hour → question → hour_cheat → minute 顺序可达；对照表点选仍填值并收起。
5. hour/question 虽在关闭抽屉内，填写后仍随 /api/bazi 提交。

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
        print("probe_round65_bazi_first_form SKIP-ENV: playwright 未安装")
        return 2
    app_port = next((p for p in range(8906, 8935) if free_port(p)), None)
    if app_port is None:
        print("probe_round65_bazi_first_form SKIP-ENV: 无空闲端口")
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
            print("probe_round65_bazi_first_form SKIP-ENV: 服务未就绪")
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
                page.goto(base + "/?view=bazi", wait_until="domcontentloaded")
                page.wait_for_timeout(500)
                state = page.evaluate(r"""() => {
                  const q=s=>document.querySelector(s);
                  const R=n=>{if(!n)return null;const r=n.getBoundingClientRect();
                    return {x:r.x,y:r.y,b:r.bottom,w:r.width,h:r.height,c:n.clientWidth,s:n.scrollWidth};};
                  const nav=q('.bottom-nav')?.getBoundingClientRect();
                  const ids=['year','month','day','gender'];
                  return {
                    ox:document.documentElement.scrollWidth-document.documentElement.clientWidth,
                    summary:q('#baziAdvanced summary')?.innerText.trim()||'',
                    locIn:!!q('#location')?.closest('details'),
                    qIn:!!q('#question')?.closest('#baziAdvanced'),
                    hourIn:!!q('#hour')?.closest('#baziAdvanced'),
                    qBeforeMinute:q('#question')?.compareDocumentPosition(q('#minute'))===4,
                    qVis:q('#question')?.checkVisibility(),
                    submit:R(q('#submit')),drawer:R(q('#baziAdvanced')),
                    navY:nav?nav.top:0,
                    ctrls:ids.map(id=>{const n=document.getElementById(id);return {id,...R(n)}}),
                    genderText:q('#gender option')?.innerText||''
                  };
                }""")
                if state["ox"] > 0:
                    failures.append(f"{label} 八字首填横向溢出：{state}")
                if state["summary"] != "选填：时辰/问题 · 更多设置" or \
                        state["locIn"] or not state["qIn"] or not state["hourIn"] or \
                        not state["qBeforeMinute"] or state["qVis"]:
                    failures.append(f"{label} 选填抽屉结构/出生地策略回归：{state}")
                if state["genderText"] != "性别":
                    failures.append(f"{label} 窄行性别占位仍过长：{state}")
                if label in ("mobile390", "narrow320"):
                    if not state["submit"] or state["submit"]["b"] >= state["navY"]:
                        failures.append(f"{label} 主 CTA 未完整落在底部导航前：{state}")
                if label == "narrow320":
                    ys = {round(x["y"], 1) for x in state["ctrls"]}
                    if len(ys) != 1:
                        failures.append(f"{label} 年月日性别未保持一行：{state['ctrls']}")
                    for x in state["ctrls"]:
                        if x["id"] in ("year", "month", "day") and x["s"] > x["c"] + 1:
                            failures.append(f"{label} 日期输入裁切：{state['ctrls']}")
                # 打开抽屉后顺序与对照表行为。
                page.evaluate("document.querySelector('#baziAdvanced').open=true")
                page.wait_for_timeout(120)
                order = page.evaluate(r"""() => {
                  const q=s=>document.querySelector(s),R=n=>n.getBoundingClientRect().y;
                  return {hour:R(q('#hour')),q:R(q('#question')),cheat:R(q('#hour_cheat')),minute:R(q('#minute')),
                    hourVis:q('#hour').checkVisibility(),qVis:q('#question').checkVisibility(),cheatVis:q('#hour_cheat').checkVisibility(),
                    parent:q('#hour_cheat')?.closest('.bazi-optional-row')? 'optional':'other'};
                }""")
                if not (order["hourVis"] and order["qVis"] and order["cheatVis"] and
                        order["hour"] <= order["q"] + 1 and
                        order["q"] < order["cheat"] < order["minute"] and
                        order["parent"] == "optional"):
                    failures.append(f"{label} 选填抽屉内部顺序/时辰对照挂载回归：{order}")
                page.evaluate("document.querySelector('#hour_cheat').open=true")
                page.evaluate("document.querySelector('#hour_cheat .hour-pick[data-h=\"19\"]').click()")
                cheat = page.evaluate("() => ({open:document.querySelector('#hour_cheat').open,hour:document.querySelector('#hour').value})")
                if cheat != {"open": False, "hour": "19"}:
                    failures.append(f"{label} 时辰对照点选回归：{cheat}")
                if errors:
                    failures.append(label + " 页面 JS 错误：" + " | ".join(errors[:3]))
                ctx.close()

            # 提交载荷：抽屉内的 hour/question 仍是同一个表单字段。
            ctx = browser.new_context(viewport={"width": 320, "height": 568})
            ctx.add_init_script(expanded_seed())
            page = ctx.new_page()
            caps: list[dict] = []
            def capture(req):
                if "/api/bazi" in req.url and req.method == "POST" and req.post_data:
                    try:
                        caps.append(json.loads(req.post_data))
                    except Exception:
                        pass
            page.on("request", capture)
            page.goto(base + "/?view=bazi", wait_until="domcontentloaded")
            page.wait_for_timeout(500)
            page.select_option("#gender", "女")
            page.evaluate("document.querySelector('#baziAdvanced').open=true")
            page.fill("#hour", "19")
            page.fill("#question", "最近感情怎么样")
            page.evaluate("document.querySelector('#submit').click()")
            page.wait_for_selector("#result .result-actions", timeout=15000)
            if not caps or caps[-1].get("hour") != 19 or caps[-1].get("question") != "最近感情怎么样":
                failures.append(f"抽屉内 hour/question 未随提交发送：{caps}")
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
        print("probe_round65_bazi_first_form FAIL")
        for f in failures:
            print(" -", f)
        return 1
    print("probe_round65_bazi_first_form PASS desktop/mobile/narrow/dark")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
