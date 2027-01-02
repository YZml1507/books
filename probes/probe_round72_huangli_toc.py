#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""probe_round72_huangli_toc.py — 第七十二轮黄历深层功能目录回归。

判据：
1. 黄历日期快选后出现明确页内目录「查事吉凶 / 7天速览」，四视口可见且 44px 触控。
2. 320×568 下目录完整落在底部导航前，不造成横向溢出。
3. 动态结果尚未渲染时点击「查事吉凶」不静默失效；目标出现后真实滚动并聚焦 `#hlScenes`。
4. 场景 chip、自由问事和 7 天速览格子链路不回归。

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
        print("probe_round72_huangli_toc SKIP-ENV: playwright 未安装")
        return 2
    app_port = next((p for p in range(9120, 9150) if free_port(p)), None)
    if app_port is None:
        print("probe_round72_huangli_toc SKIP-ENV: 无空闲端口")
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
            print("probe_round72_huangli_toc SKIP-ENV: 服务未就绪")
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
                page.goto(base + "/?view=huangli", wait_until="domcontentloaded")
                page.wait_for_selector("#hlScenes", timeout=12000)
                # R205：结果卡变轻后渲染更快，入口仍有一次 550ms 入场
                # scale 动画；等动画落地再量 44px，不测中间帧。
                page.wait_for_timeout(650)
                state = page.evaluate(r"""() => {
                  const q=s=>document.querySelector(s);
                  const R=n=>{if(!n)return null;const r=n.getBoundingClientRect();
                    return {x:r.x,y:r.y,b:r.bottom,w:r.width,h:r.height,vis:n.checkVisibility(),txt:(n.innerText||'').trim().replace(/\n/g,'/').slice(0,35)}};
                  const nav=q('.bottom-nav')?.getBoundingClientRect();
                  return {ox:document.documentElement.scrollWidth-document.documentElement.clientWidth,
                    toc:R(q('.hl-toc')),label:R(q('.hl-toc .page-toc-label')),
                    chips:[...document.querySelectorAll('.hl-toc .page-toc-chip')].map(R),
                    scenes:R(q('#hlScenes')),ask:R(q('#hlAskInput')),week:R(q('#hlWeek')),
                    navY:nav?nav.top:0};
                }""")
                if not state["toc"] or not state["toc"]["vis"] or "快速直达" not in state["label"]["txt"]:
                    failures.append(f"{label} 黄历页内目录缺失：{state}")
                if len(state["chips"]) != 2 or any((not x["vis"]) or x["h"] < 43.5 for x in state["chips"]):
                    failures.append(f"{label} 黄历目录触控/可见性回归：{state}")
                if "查事吉凶" not in state["chips"][0]["txt"] or "7天速览" not in state["chips"][1]["txt"]:
                    failures.append(f"{label} 黄历目录命名回归：{state}")
                if label == "narrow320" and state["toc"]["b"] >= state["navY"]:
                    failures.append(f"窄屏黄历目录未完整落在底部导航前：{state}")
                if not all([state["scenes"]["vis"], state["ask"]["vis"], state["week"]["vis"]]):
                    failures.append(f"{label} 黄历深层目标未渲染：{state}")
                if state["ox"] > 0:
                    failures.append(f"{label} 黄历横向溢出：{state}")
                if errors:
                    failures.append(label + " 页面 JS 错误：" + " | ".join(errors[:3]))
                ctx.close()

            ctx = browser.new_context(viewport={"width": 320, "height": 568})
            ctx.add_init_script(expanded_seed())
            page = ctx.new_page()

            def delay_huangli(route):
                if "/api/huangli?" in route.request.url:
                    time.sleep(0.8)
                route.continue_()

            page.route("**/api/huangli?*", delay_huangli)
            page.goto(base + "/?view=huangli", wait_until="domcontentloaded")
            page.evaluate("document.querySelector('[data-toc-target=\"hlScenes\"]').click()")
            try:
                page.wait_for_function(
                    "() => document.querySelector('#hlScenes') && scrollY > 150 && document.activeElement === document.querySelector('#hlScenes')",
                    timeout=12000)
            except Exception:
                failures.append("动态目标未渲染时点击查事吉凶后未等待/滚动/聚焦")
            page.unroute("**/api/huangli?*", delay_huangli)
            page.wait_for_selector("#hlScenes .hl-scene", timeout=12000)
            before = page.evaluate("() => document.querySelector('#hlScenes').getBoundingClientRect().top")
            if before < -40 or before > 120:
                failures.append(f"查事吉凶跳转位置异常：top={before}")
            page.evaluate("document.querySelector('[data-scene=\"搬家\"]').click()")
            page.wait_for_selector("#hlVerdict", timeout=12000)
            verdict = page.evaluate("() => ({txt:document.querySelector('#hlVerdict')?.innerText||'',vis:document.querySelector('#hlVerdict')?.checkVisibility()})")
            if not verdict["vis"] or "搬家" not in verdict["txt"]:
                failures.append(f"场景 chip 判词链路回归：{verdict}")
            page.fill("#hlAskInput", "今天适不适合面试")
            page.evaluate("document.querySelector('#hlAskBtn').click()")
            page.wait_for_timeout(700)
            ask_txt = page.evaluate("() => document.querySelector('#hlVerdict')?.innerText||''")
            if "面试" not in ask_txt:
                failures.append(f"问一嘴链路回归：{ask_txt[:120]}")
            page.evaluate("document.querySelector('[data-toc-target=\"hlWeek\"]').click()")
            page.wait_for_timeout(700)
            week_state = page.evaluate(r"""() => ({
              scroll:scrollY,
              active:document.activeElement===document.querySelector('#hlWeek'),
              cells:document.querySelectorAll('.hl-week-cell').length,
              visible:document.querySelector('#hlWeek')?.checkVisibility()})""")
            if not week_state["visible"] or week_state["cells"] != 7 or not week_state["active"] or week_state["scroll"] < 150:
                failures.append(f"7天速览目录跳转回归：{week_state}")
            if week_state["cells"] == 7:
                page.evaluate("document.querySelectorAll('.hl-week-cell')[2].click()")
                page.wait_for_timeout(250)
                active = page.evaluate("() => document.querySelectorAll('.hl-week-cell')[2].classList.contains('active')")
                if not active:
                    failures.append("7天速览格子点击状态回归")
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
        print("probe_round72_huangli_toc FAIL")
        for f in failures:
            print(" -", f)
        return 1
    print("probe_round72_huangli_toc PASS desktop/mobile/narrow/dark")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
