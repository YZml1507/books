#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""probe_round67_oracle_first_screen.py — 第六十七轮替你决定首屏回归。

判据：
1. 页内目录、掷筊/灵魂原型两个入口、示例 chips 和一日一问提示不消失。
2. 390×667 / 320×568 下「掷筊问一问」完整落在底部导航前。
3. 320px 目录说明与两个入口同排；示例 chips 不再吃全局按钮 20px 外边距。
4. 输入框 rows=2 但保留 60 字上限/可写；窄屏装饰图不挤压说明文字。
5. 示例 chip 仍回填问题，点击主按钮仍出掷筊结果。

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
        print("probe_round67_oracle_first_screen SKIP-ENV: playwright 未安装")
        return 2
    app_port = next((p for p in range(8966, 8995) if free_port(p)), None)
    if app_port is None:
        print("probe_round67_oracle_first_screen SKIP-ENV: 无空闲端口")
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
            print("probe_round67_oracle_first_screen SKIP-ENV: 服务未就绪")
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
                page.goto(base + "/?view=oracle", wait_until="domcontentloaded")
                page.wait_for_timeout(500)
                state = page.evaluate(r"""() => {
                  const q=s=>document.querySelector(s);
                  const R=n=>{if(!n)return null;const r=n.getBoundingClientRect();
                    return {x:r.x,y:r.y,b:r.bottom,w:r.width,h:r.height};};
                  const nav=q('.bottom-nav')?.getBoundingClientRect();
                  const tocKids=Array.from(document.querySelectorAll('#view-oracle .page-toc > *')).map(n=>({t:n.innerText,...R(n)}));
                  return {
                    ox:document.documentElement.scrollWidth-document.documentElement.clientWidth,
                    subtitle:q('#view-oracle .card-sub')?.innerText.trim()||'',
                    rows:q('#orText')?.getAttribute('rows'),maxlen:q('#orText')?.getAttribute('maxlength'),
                    toc:R(q('#view-oracle .page-toc')),tocKids,
                    chips:R(q('.or-chips')),
                    chipPos:Array.from(document.querySelectorAll('.or-chip')).map(n=>({t:n.innerText,...R(n),mt:getComputedStyle(n).marginTop})),
                    iconVis:q('.or-icon')?.checkVisibility(),submit:R(q('#orSubmit')),navY:nav?nav.top:0,
                    submitUse:q('#orSubmit use')?.getAttribute('href')||''
                  };
                }""")
                if state["ox"] > 0:
                    failures.append(f"{label} oracle 首屏横向溢出：{state}")
                if state["subtitle"] != "掷筊 · 一天一问" or state["rows"] != "2" or state["maxlen"] != "60":
                    failures.append(f"{label} oracle 标题/输入框配置回归：{state}")
                if len(state["tocKids"]) != 3 or "掷筊问事" not in str(state["tocKids"]) or "灵魂原型小测" not in str(state["tocKids"]):
                    failures.append(f"{label} oracle 页内目录入口缺失：{state['tocKids']}")
                if label in ("mobile390", "narrow320") and \
                        (not state["submit"] or state["submit"]["b"] >= state["navY"]):
                    failures.append(f"{label} 掷筊主 CTA 未完整落在底部导航前：{state}")
                if label == "narrow320":
                    centers = [x["y"] + x["h"] / 2 for x in state["tocKids"]]
                    if max(centers) - min(centers) > 14:
                        failures.append(f"{label} oracle 窄屏目录未同排：{state['tocKids']}")
                if label in ("mobile390", "narrow320"):
                    if state["iconVis"]:
                        failures.append(f"{label} 窄屏装饰图仍挤压说明文字：{state}")
                    if any(x["mt"] != "0px" or x["h"] < 43.5 for x in state["chipPos"]):
                        failures.append(f"{label} oracle 示例 chip 外边距/命中回归：{state['chipPos']}")
                if state["submitUse"] != "#i-oracle":
                    failures.append(f"{label} 掷筊按钮本地图标回归：{state}")
                page.evaluate("document.querySelector('.or-chip').click()")
                filled = page.evaluate("document.querySelector('#orText').value")
                if filled != "要不要主动找他":
                    failures.append(f"{label} oracle 示例 chip 回填回归：{filled}")
                page.evaluate("document.querySelector('#orSubmit').click()")
                page.wait_for_selector("#orResult .or-stage, #orResult .or-result, #orResult .sm-card", timeout=5000)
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
        print("probe_round67_oracle_first_screen FAIL")
        for f in failures:
            print(" -", f)
        return 1
    print("probe_round67_oracle_first_screen PASS desktop/mobile/narrow/dark")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
