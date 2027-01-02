#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""probe_round98_result_reading_columns.py — 第九十八轮结果阅读栏回归。

判据：
1. ≥681px 宽桌面：#dmResult 收成 640px，#orResult/#sqResult 收成 560px，并与输入栏同轴居中。
2. max-width 是上限而非强制宽度：681px 边界不得超过 cap；≤680px/手机端保持原流体布局。
3. 空态、正常结果、安全结果都在同一结果槽宽度内，提交前后不跳宽。
4. 真实解梦/掷筊/灵魂小测结果内容不越界，无横向溢出，深色不回归。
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
        print("probe_round98_result_reading_columns SKIP-ENV: playwright 未安装")
        return 2
    app_port = next((p for p in range(9280, 9310) if free_port(p)), None)
    if app_port is None:
        print("probe_round98_result_reading_columns SKIP-ENV: 无空闲端口")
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
            print("probe_round98_result_reading_columns SKIP-ENV: 服务未就绪")
            return 2
        base = f"http://127.0.0.1:{app_port}"

        measure_js = r"""(sels) => {
          const R=s=>{const n=document.querySelector(s);if(!n)return null;
            const r=n.getBoundingClientRect();
            return {x:r.x,w:r.width,h:r.height,r:r.right,vis:n.checkVisibility()}};
          const out={ox:document.documentElement.scrollWidth-document.documentElement.clientWidth,vw:innerWidth};
          for (const [k,s] of Object.entries(sels)) out[k]=R(s);
          return out;
        }"""

        def check_slot(label: str, view: str, st: dict, res_key: str, cap: int, vpw: int) -> None:
            res = st.get(res_key)
            if not res or not res["vis"]:
                failures.append(f"{label}/{view} 结果槽不可见：{st}")
                return
            if st["ox"] > 0:
                failures.append(f"{label}/{view} 横向溢出：{st}")
            if vpw >= 681:
                if res["w"] > cap + 1.5:
                    failures.append(f"{label}/{view} 桌面结果槽超过 cap={cap}：{st}")
                if vpw >= 1000 and abs(res["w"] - cap) > 1.5:
                    failures.append(f"{label}/{view} 宽桌面结果槽未收成 cap={cap}：{st}")
                center_delta = abs((res["x"] + res["w"] / 2) - (vpw / 2))
                if center_delta > 2.5:
                    failures.append(f"{label}/{view} 桌面结果槽未居中：{st}")
            else:
                panel = st.get("panel")
                if panel and abs(res["w"] - panel["w"]) > 1.5:
                    failures.append(f"{label}/{view} 小屏结果槽未跟输入栏同宽：{st}")
                if abs(res["w"] - cap) < 1.5:
                    failures.append(f"{label}/{view} 小屏误用桌面 cap={cap}：{st}")

        with sync_playwright() as pw:
            browser = pw.chromium.launch()
            for label, vp, theme in (
                ("desktop1280", {"width": 1280, "height": 800}, ""),
                ("boundary681", {"width": 681, "height": 800}, ""),
                ("below680", {"width": 680, "height": 800}, ""),
                ("mobile390", {"width": 390, "height": 844}, ""),
                ("narrow320-dark", {"width": 320, "height": 568}, "dark"),
            ):
                ctx = browser.new_context(
                    viewport=vp, service_workers="block",
                    timezone_id="Asia/Shanghai")
                seed = expanded_seed()
                if theme:
                    seed += "\nlocalStorage.setItem('uiTheme','dark');"
                ctx.add_init_script(seed)
                errors: list[str] = []

                # 解梦：先量空态，再提交真实结果；结果槽宽度不得跳变。
                page = ctx.new_page()
                page.on("pageerror", lambda e: errors.append(str(e)))
                page.goto(base + "/?view=dream", wait_until="domcontentloaded")
                page.wait_for_selector(".dm-panel", timeout=10000)
                page.wait_for_timeout(280)
                sels = {"panel": ".dm-panel", "res": "#dmResult", "inner": "#dmResult .ph-empty"}
                empty = page.evaluate(measure_js, sels)
                check_slot(label, "dream-empty", empty, "res", 640, vp["width"])
                page.fill("#dm_text", "梦见自己在很高的楼上找不到出口，醒来有点慌")
                page.click("#dmSubmit")
                page.wait_for_selector("#dmResult .dream-card", timeout=10000)
                page.wait_for_timeout(360)
                got = page.evaluate(measure_js, {
                    "panel": ".dm-panel", "res": "#dmResult",
                    "inner": "#dmResult .dream-card"})
                check_slot(label, "dream-result", got, "res", 640, vp["width"])
                if abs(got["res"]["w"] - empty["res"]["w"]) > 1.5:
                    failures.append(f"{label}/dream 提交前后结果槽跳宽：{empty} -> {got}")
                if got["inner"] and got["inner"]["r"] > got["res"]["r"] + 0.5:
                    failures.append(f"{label}/dream 结果卡越出结果槽：{got}")
                page.close()

                # 掷筊：空态与安全回退共用同一 560px 结果槽。
                page = ctx.new_page()
                page.on("pageerror", lambda e: errors.append(str(e)))
                page.goto(base + "/?view=oracle", wait_until="domcontentloaded")
                page.wait_for_selector(".or-panel", timeout=10000)
                page.wait_for_timeout(280)
                empty_or = page.evaluate(measure_js, {
                    "panel": ".or-panel", "res": "#orResult", "inner": "#orResult .ph-empty"})
                check_slot(label, "oracle-empty", empty_or, "res", 560, vp["width"])
                page.fill("#orText", "要不要辞职？")
                page.click("#orSubmit")
                page.wait_for_selector("#orVerdict", timeout=10000)
                page.wait_for_timeout(1100)
                got_or = page.evaluate(measure_js, {
                    "panel": ".or-panel", "res": "#orResult", "inner": "#orVerdict"})
                check_slot(label, "oracle-result", got_or, "res", 560, vp["width"])
                if abs(got_or["res"]["w"] - empty_or["res"]["w"]) > 1.5:
                    failures.append(f"{label}/oracle 提交前后结果槽跳宽：{empty_or} -> {got_or}")
                if got_or["inner"] and got_or["inner"]["r"] > got_or["res"]["r"] + 0.5:
                    failures.append(f"{label}/oracle 判词越出结果槽：{got_or}")

                # 灵魂小测：答题栏本来就是 560px，结果卡也必须同栏。
                # R204 后先展开明示入口，再测完整答题结果。
                page.click("#sqToggle")
                page.wait_for_selector("#sqStage .sq-opt", timeout=10000)
                for _ in range(8):
                    page.evaluate("document.querySelector('.sq-opt')?.click()")
                    page.wait_for_timeout(330)
                page.wait_for_selector("#sqResult .sq-card", timeout=10000)
                page.wait_for_timeout(300)
                sq = page.evaluate(measure_js, {
                    "panel": "#sqPanel", "res": "#sqResult", "inner": "#sqResult .sq-card"})
                check_slot(label, "soul-result", sq, "res", 560, vp["width"])
                if sq["inner"] and sq["inner"]["r"] > sq["res"]["r"] + 0.5:
                    failures.append(f"{label}/soul 结果卡越出结果槽：{sq}")
                page.close()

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
        print("probe_round98_result_reading_columns FAIL")
        for f in failures:
            print(" -", f)
        return 1
    print("probe_round98_result_reading_columns PASS desktop/boundary/mobile/dark result-columns")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
