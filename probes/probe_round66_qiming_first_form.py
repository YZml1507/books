#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""probe_round66_qiming_first_form.py — 第六十六轮五行起名首填回归。

判据：
1. 主表单首层只留姓氏/性别/年月日；qm_hour/qm_cal/qm_avoid 收进 #qmMore。
2. 390×667 / 320×568 关闭抽屉时「起一个名」完整落在底部导航前。
3. 移动端姓氏+性别一行、年月日一行，无横向溢出或输入裁切。
4. 打开抽屉后时辰/历法/避讳字/时辰对照可达，点选对照仍填值并收起。
5. 抽屉内 hour/avoid 填写后仍随 /api/qiming 提交。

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
        print("probe_round66_qiming_first_form SKIP-ENV: playwright 未安装")
        return 2
    app_port = next((p for p in range(8936, 8965) if free_port(p)), None)
    if app_port is None:
        print("probe_round66_qiming_first_form SKIP-ENV: 无空闲端口")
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
            print("probe_round66_qiming_first_form SKIP-ENV: 服务未就绪")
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
                page.goto(base + "/?view=qiming", wait_until="domcontentloaded")
                page.wait_for_timeout(500)
                state = page.evaluate(r"""() => {
                  const q=s=>document.querySelector(s);
                  const R=n=>{if(!n)return null;const r=n.getBoundingClientRect();
                    return {x:r.x,y:r.y,b:r.bottom,w:r.width,h:r.height,c:n.clientWidth,s:n.scrollWidth};};
                  const nav=q('.bottom-nav')?.getBoundingClientRect();
                  const ids=['qm_surname','qm_year','qm_month','qm_day','qm_gender'];
                  return {
                    ox:document.documentElement.scrollWidth-document.documentElement.clientWidth,
                    summary:q('#qmMore summary')?.innerText.trim()||'',
                    hourIn:!!q('#qm_hour')?.closest('#qmMore'),
                    calIn:!!q('#qm_cal')?.closest('#qmMore'),
                    avoidIn:!!q('#qm_avoid')?.closest('#qmMore'),
                    hourVis:q('#qm_hour')?.checkVisibility(),
                    submit:R(q('#qmSubmit')),more:R(q('#qmMore')),fav:R(q('#qmFavRow')),navY:nav?nav.top:0,
                    ctrls:ids.map(id=>{const n=document.getElementById(id);return {id,...R(n)}})
                  };
                }""")
                if state["ox"] > 0:
                    failures.append(f"{label} 起名首填横向溢出：{state}")
                if state["summary"] != "选填：时辰/历法/避讳字" or \
                        not state["hourIn"] or not state["calIn"] or not state["avoidIn"] or state["hourVis"]:
                    failures.append(f"{label} 起名选填抽屉结构回归：{state}")
                if label in ("mobile390", "narrow320") and \
                        (not state["submit"] or state["submit"]["b"] >= state["navY"]):
                    failures.append(f"{label} 起名主 CTA 未完整落在底部导航前：{state}")
                if state["fav"] and state["fav"]["h"] and \
                        state["submit"]["y"] >= state["fav"]["y"]:
                    failures.append(f"{label} 心水名单压到了主 CTA 前：{state}")
                if label in ("mobile390", "narrow320"):
                    byid = {x["id"]: x for x in state["ctrls"]}
                    same_identity = round(byid["qm_surname"]["y"], 1) == round(byid["qm_gender"]["y"], 1)
                    birth_ys = {round(byid[k]["y"], 1) for k in ("qm_year", "qm_month", "qm_day")}
                    if not same_identity or len(birth_ys) != 1 or \
                            round(byid["qm_surname"]["y"], 1) in birth_ys:
                        failures.append(f"{label} 起名两行表单分组回归：{state['ctrls']}")
                    for x in state["ctrls"]:
                        if x["s"] > x["c"] + 1:
                            failures.append(f"{label} 起名输入内容裁切：{state['ctrls']}")
                page.evaluate("document.querySelector('#qmMore').open=true")
                page.wait_for_timeout(120)
                order = page.evaluate(r"""() => {
                  const q=s=>document.querySelector(s),R=n=>n.getBoundingClientRect().y;
                  return {hour:R(q('#qm_hour')),cal:R(q('#qm_cal')),avoid:R(q('#qm_avoid')),cheat:R(q('#qm_hour_cheat')),
                    vis:q('#qm_hour').checkVisibility()&&q('#qm_cal').checkVisibility()&&q('#qm_avoid').checkVisibility()&&q('#qm_hour_cheat').checkVisibility(),
                    parent:q('#qm_hour_cheat')?.closest('.qm-optional-row')?'optional':'other'};
                }""")
                if not (order["vis"] and order["parent"] == "optional" and
                        order["hour"] <= order["cal"] + 1 and
                        order["cal"] <= order["avoid"] + 1 and
                        order["avoid"] < order["cheat"]):
                    failures.append(f"{label} 起名抽屉内部顺序/时辰对照挂载回归：{order}")
                page.evaluate("document.querySelector('#qm_hour_cheat').open=true")
                page.evaluate("document.querySelector('#qm_hour_cheat .hour-pick[data-h=\"19\"]').click()")
                cheat = page.evaluate("() => ({open:document.querySelector('#qm_hour_cheat').open,hour:document.querySelector('#qm_hour').value})")
                if cheat != {"open": False, "hour": "19"}:
                    failures.append(f"{label} 起名时辰对照点选回归：{cheat}")
                if errors:
                    failures.append(label + " 页面 JS 错误：" + " | ".join(errors[:3]))
                ctx.close()

            ctx = browser.new_context(viewport={"width": 320, "height": 568})
            ctx.add_init_script(expanded_seed())
            page = ctx.new_page()
            caps: list[dict] = []
            def capture(req):
                if "/api/qiming" in req.url and req.method == "POST" and req.post_data:
                    try:
                        caps.append(json.loads(req.post_data))
                    except Exception:
                        pass
            page.on("request", capture)
            page.goto(base + "/?view=qiming", wait_until="domcontentloaded")
            page.wait_for_timeout(500)
            page.fill("#qm_surname", "李")
            page.fill("#qm_year", "1990")
            page.fill("#qm_month", "5")
            page.fill("#qm_day", "15")
            page.select_option("#qm_gender", "女")
            page.evaluate("document.querySelector('#qmMore').open=true")
            page.fill("#qm_hour", "19")
            page.fill("#qm_avoid", "春")
            page.evaluate("document.querySelector('#qmSubmit').click()")
            page.wait_for_selector("#qmResult .qm-name-card, #qmResult .qm-names-h, #qmResult .qm-score", timeout=15000)
            if not caps or caps[-1].get("hour") != 19 or caps[-1].get("avoid_chars") != "春":
                failures.append(f"抽屉内 hour/avoid 未随起名提交：{caps}")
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
        print("probe_round66_qiming_first_form FAIL")
        for f in failures:
            print(" -", f)
        return 1
    print("probe_round66_qiming_first_form PASS desktop/mobile/narrow/dark")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
