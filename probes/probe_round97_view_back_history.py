#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""probe_round97_view_back_history.py — 第九十七轮站内返回历史语义回归。

判据：
1. 首页 → 叶页后点站内返回是真正弹出当前页：回首页后 Forward 能恢复叶页；
   旧实现会新推首页导致 Forward 无叶页可恢复。
2. 站内返回后再按浏览器 Back，不会回到刚刚主动离开的叶页。
3. 冷启 ?view 深链仍借首页垫层回到铺内首页。
4. 叶页 → 叶页时 Back 是 reverse-chronological，回上一张叶页；首页由底部导航负责。
5. aria/焦点/移动端和无横向溢出不回归。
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
        print("probe_round97_view_back_history SKIP-ENV: playwright 未安装")
        return 2
    app_port = next((p for p in range(9250, 9280) if free_port(p)), None)
    if app_port is None:
        print("probe_round97_view_back_history SKIP-ENV: 无空闲端口")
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
            print("probe_round97_view_back_history SKIP-ENV: 服务未就绪")
            return 2
        base = f"http://127.0.0.1:{app_port}"

        with sync_playwright() as pw:
            browser = pw.chromium.launch()
            for label, vp, theme in (
                ("desktop1280", {"width": 1280, "height": 800}, ""),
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
                page = ctx.new_page()
                errors: list[str] = []
                page.on("pageerror", lambda e: errors.append(str(e)))
                page.goto(base + "/", wait_until="domcontentloaded")
                page.wait_for_timeout(650)
                # 先造一颗仍在站内的前序历史，避免测试浏览器 Back 时退回
                # Playwright 的 about:blank（那里 init script 访问 localStorage
                # 会产生与产品无关的噪声错误）。
                page.evaluate("showView('account')")
                page.wait_for_timeout(160)
                page.evaluate("showView('home')")
                page.wait_for_timeout(180)

                # 首页 → 塔罗：站内返回必须弹出当前页。Forward 恢复塔罗是
                # “没有新推首页”的直接证据；旧实现 push 首页后 Forward 无事发生。
                page.locator('.func-card[data-view="tarot"]').click()
                page.wait_for_timeout(260)
                if page.evaluate("document.body.dataset.view") != "tarot":
                    failures.append(f"{label} 进塔罗失败")
                aria = page.locator("#viewBack").get_attribute("aria-label")
                if aria != "返回上一页":
                    failures.append(f"{label} 返回 aria 语义回归：{aria}")
                page.locator("#viewBack").click()
                page.wait_for_timeout(360)
                home_state = page.evaluate(r"""() => ({
                  view:document.body.dataset.view,url:location.href,
                  hidden:document.getElementById('viewBack').hidden,
                  active:document.activeElement?.id || document.activeElement?.className || '',
                  ox:document.documentElement.scrollWidth-document.documentElement.clientWidth})""")
                if home_state["view"] != "home" or not home_state["hidden"]:
                    failures.append(f"{label} 站内返回未回首页：{home_state}")
                if home_state["active"] != "funcGrid" and "func-card" not in home_state["active"]:
                    failures.append(f"{label} 返回后焦点未落回功能区：{home_state}")
                if home_state["ox"] > 0:
                    failures.append(f"{label} 返回后横向溢出：{home_state}")
                page.go_forward()
                page.wait_for_timeout(300)
                fwd = page.evaluate("document.body.dataset.view")
                if fwd != "tarot":
                    failures.append(f"{label} Forward 未恢复塔罗（说明站内返回仍 push）：{fwd}")

                # 再回到首页后，浏览器 Back 不应把刚离开的塔罗拉回来。
                page.locator("#viewBack").click()
                page.wait_for_timeout(320)
                page.go_back()
                page.wait_for_timeout(320)
                after_back_url = page.evaluate("location.href")
                after_back_view = page.evaluate("document.body && document.body.dataset ? document.body.dataset.view : ''")
                if "view=tarot" in after_back_url or after_back_view == "tarot":
                    failures.append(f"{label} 浏览器 Back 复活刚离开的塔罗：{after_back_url}/{after_back_view}")
                page.close()

                # 叶页→叶页：Back 是最近屏幕逆序。另开干净页面，避免上一段
                # about:blank/外部历史影响断言；这里用同一套真实 showView
                # 路由模拟相关功能跳转，避免依赖屏幕外卡片点击位置。
                page = ctx.new_page()
                page.on("pageerror", lambda e: errors.append(str(e)))
                page.goto(base + "/", wait_until="domcontentloaded")
                page.wait_for_timeout(520)
                page.evaluate("showView('bazi')")
                page.wait_for_timeout(180)
                page.evaluate("showView('taohua')")
                page.wait_for_timeout(180)
                page.locator("#viewBack").click()
                page.wait_for_timeout(320)
                leaf_chain = page.evaluate(r"""() => ({
                  view:document.body.dataset.view,url:location.href})""")
                if leaf_chain["view"] != "bazi" or "view=bazi" not in leaf_chain["url"]:
                    failures.append(f"{label} 叶页链 Back 语义回归：{leaf_chain}")
                if errors:
                    failures.append(label + " 页面 JS 错误：" + " | ".join(errors[:3]))
                ctx.close()

            # 冷启深链：落地垫层仍保证站内返回留在铺内首页，Forward 能回深链页。
            ctx = browser.new_context(
                viewport={"width": 390, "height": 844},
                service_workers="block", timezone_id="Asia/Shanghai")
            ctx.add_init_script(expanded_seed())
            page = ctx.new_page()
            page.goto(base + "/?view=tarot", wait_until="domcontentloaded")
            page.wait_for_timeout(750)
            page.locator("#viewBack").click()
            page.wait_for_timeout(380)
            deep_home = page.evaluate("document.body.dataset.view")
            if deep_home != "home":
                failures.append(f"深链站内返回未落首页：{deep_home}")
            page.go_forward()
            page.wait_for_timeout(300)
            deep_fwd = page.evaluate("document.body.dataset.view")
            if deep_fwd != "tarot":
                failures.append(f"深链 Forward 未恢复塔罗：{deep_fwd}")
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
        print("probe_round97_view_back_history FAIL")
        for f in failures:
            print(" -", f)
        return 1
    print("probe_round97_view_back_history PASS home-leaf/deep-link/leaf-chain/mobile/dark")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
