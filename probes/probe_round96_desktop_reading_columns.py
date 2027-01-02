#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""probe_round96_desktop_reading_columns.py — 第九十六轮桌面阅读栏回归。

判据：
1. ≥681px：解梦面板收成约 640px、掷筊面板收成约 560px、账号卡收成约 430px，并居中。
2. 680px 及以下仍吃满可用宽度；320/390 不出现横向溢出，移动布局不被误伤。
3. 面板内 textarea/主按钮不越界；注册模式生辰与性别控件仍在账号卡内。
4. 登录墙自身的 430px 账号卡不被 #view-account 规则误改。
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


def rect_expr(sel: str) -> str:
    return """(() => {
      const n=document.querySelector(%s); if(!n) return null;
      const r=n.getBoundingClientRect();
      return {x:r.x,y:r.y,w:r.width,h:r.height,b:r.bottom,r:r.right,
        vis:n.checkVisibility(),ox:document.documentElement.scrollWidth-document.documentElement.clientWidth};
    })()""" % (repr(sel),)


def main() -> int:
    try:
        from playwright.sync_api import sync_playwright
    except ImportError:
        print("probe_round96_desktop_reading_columns SKIP-ENV: playwright 未安装")
        return 2
    app_port = next((p for p in range(9220, 9250) if free_port(p)), None)
    if app_port is None:
        print("probe_round96_desktop_reading_columns SKIP-ENV: 无空闲端口")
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
            print("probe_round96_desktop_reading_columns SKIP-ENV: 服务未就绪")
            return 2
        base = f"http://127.0.0.1:{app_port}"

        cases = {
            "dream": (".dm-panel", "#dm_text", "#dmSubmit", 640),
            "oracle": (".or-panel", "#orText", "#orSubmit", 560),
            "account": (".acct-card", "#acctNick", "#acctGo", 430),
        }
        with sync_playwright() as pw:
            browser = pw.chromium.launch()
            for label, vp in (
                ("desktop1280", {"width": 1280, "height": 800}),
                ("boundary681", {"width": 681, "height": 800}),
                ("below680", {"width": 680, "height": 800}),
                ("mobile390", {"width": 390, "height": 844}),
                ("narrow320", {"width": 320, "height": 568}),
            ):
                ctx = browser.new_context(
                    viewport=vp, service_workers="block",
                    timezone_id="Asia/Shanghai")
                ctx.add_init_script(expanded_seed())
                errors: list[str] = []
                for view, (panel_sel, input_sel, btn_sel, cap) in cases.items():
                    page = ctx.new_page()
                    page.on("pageerror", lambda e: errors.append(str(e)))
                    page.goto(base + "/?view=" + view, wait_until="domcontentloaded")
                    page.wait_for_selector(panel_sel, timeout=10000)
                    page.wait_for_timeout(260)
                    st = page.evaluate(r"""([panelSel,inputSel,btnSel]) => {
                      const q=s=>document.querySelector(s);
                      const R=n=>{if(!n)return null;const r=n.getBoundingClientRect();
                        return {x:r.x,w:r.width,h:r.height,r:r.right,vis:n.checkVisibility()}};
                      return {panel:R(q(panelSel)),input:R(q(inputSel)),btn:R(q(btnSel)),card:R(q('.view.active>.card')),
                        ox:document.documentElement.scrollWidth-document.documentElement.clientWidth,
                        vw:innerWidth};
                    }""", [panel_sel, input_sel, btn_sel])
                    if not st["panel"] or not st["panel"]["vis"]:
                        failures.append(f"{label}/{view} 面板不可见：{st}")
                        page.close()
                        continue
                    if st["ox"] > 0:
                        failures.append(f"{label}/{view} 横向溢出：{st}")
                    wide = vp["width"] >= 681
                    if wide:
                        # max-width 是上限而不是强行拉宽：681px 边界处卡内可用宽
                        # 可能不足 640px，只允许“不超过 cap”；1280px 桌面必须真的收满到 cap。
                        if st["panel"]["w"] > cap + 1.5:
                            failures.append(f"{label}/{view} 桌面栏宽超过 cap={cap}：{st}")
                        if vp["width"] >= 1000 and abs(st["panel"]["w"] - cap) > 1.5:
                            failures.append(f"{label}/{view} 宽桌面栏宽回归 cap={cap}：{st}")
                        center_delta = abs((st["panel"]["x"] + st["panel"]["w"] / 2) - (vp["width"] / 2))
                        if center_delta > 2.5:
                            failures.append(f"{label}/{view} 桌面栏未居中：{st}")
                    else:
                        # 小屏仍是容器内满宽（不是 1000px 长条，也不是固定桌面栏宽）。
                        if abs(st["panel"]["w"] - cap) < 1.5:
                            failures.append(f"{label}/{view} 小屏误用桌面栏宽：{st}")
                    if st["input"] and st["input"]["r"] > st["panel"]["r"] + 0.5:
                        failures.append(f"{label}/{view} 输入越出面板：{st}")
                    if st["btn"] and st["btn"]["r"] > st["panel"]["r"] + 0.5:
                        failures.append(f"{label}/{view} 主按钮越出面板：{st}")
                    page.close()

                # 注册模式：生辰/性别控件也必须留在 430px 栏内。
                if label == "desktop1280":
                    page = ctx.new_page()
                    page.goto(base + "/?view=account", wait_until="domcontentloaded")
                    page.locator("#acctTabReg").click()
                    page.wait_for_timeout(200)
                    reg = page.evaluate(r"""() => {
                      const R=s=>{const n=document.querySelector(s);const r=n.getBoundingClientRect();
                        return {x:r.x,w:r.width,r:r.right,vis:n.checkVisibility()}};
                      const card=R('.acct-card');
                      return {card,nick:R('#acctNick'),birth:R('#acctBirthBox'),
                        y:R('#acctY'),h:R('#acctH'),gender:R('#acctGenderBox'),go:R('#acctGo'),
                        ox:document.documentElement.scrollWidth-document.documentElement.clientWidth};
                    }""")
                    for key in ("nick", "birth", "y", "h", "gender", "go"):
                        if reg[key]["r"] > reg["card"]["r"] + 0.5:
                            failures.append(f"注册控件越出账号栏 {key}：{reg}")
                    if reg["ox"] > 0:
                        failures.append(f"注册模式横向溢出：{reg}")
                    page.close()
                if errors:
                    failures.append(label + " 页面 JS 错误：" + " | ".join(errors[:3]))
                ctx.close()

            # 未登录登录墙仍按原规则 430px：本轮只作用归位后的 #view-account。
            wctx = browser.new_context(
                viewport={"width": 1280, "height": 800}, service_workers="block")
            wp = wctx.new_page()
            wp.goto(base + "/", wait_until="domcontentloaded")
            wp.wait_for_selector("#authWall:not([hidden]) #accountCard", timeout=10000)
            wall = wp.evaluate(rect_expr("#authWall #accountCard"))
            if not wall or abs(wall["w"] - 430) > 1.5:
                failures.append(f"登录墙账号卡宽度被误改：{wall}")
            wctx.close()

            # 深色下居中栏仍可见且无横向溢出。
            dctx = browser.new_context(
                viewport={"width": 1280, "height": 800}, service_workers="block",
                timezone_id="Asia/Shanghai")
            dctx.add_init_script(expanded_seed() + "\nlocalStorage.setItem('uiTheme','dark');")
            dp = dctx.new_page()
            dp.goto(base + "/?view=dream", wait_until="domcontentloaded")
            dp.wait_for_selector(".dm-panel", timeout=10000)
            dp.wait_for_timeout(420)
            dark = dp.evaluate(rect_expr(".dm-panel"))
            if not dark or abs(dark["w"] - 640) > 1.5 or dark["ox"] > 0:
                failures.append(f"深色解梦栏宽/溢出回归：{dark}")
            dctx.close()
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
        print("probe_round96_desktop_reading_columns FAIL")
        for f in failures:
            print(" -", f)
        return 1
    print("probe_round96_desktop_reading_columns PASS desktop/boundary/mobile/dark")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
