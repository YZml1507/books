"""probe_round138_shell_click_ahead.py — 第一百三十八轮慢加载入口重放闸。

覆盖：
  1. 场景快捷条、更多玩法、顶部账号、主题切换在 app.js 初始化前点击不丢失。
  2. deep link 下底部导航作为全局 chrome 也能重放；首页类入口仍不误接管深链。
  3. 早点击有 early-tap 即时视觉反馈；初始化后真实处理器只执行一次业务语义。

退出码：0 全绿；1 有回归；2 环境不可用。
"""
from __future__ import annotations

import http.client
import os
import socket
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


def free_port(p: int) -> bool:
    with socket.socket() as s:
        return s.connect_ex(("127.0.0.1", p)) != 0


def main() -> int:
    try:
        from playwright.sync_api import sync_playwright
    except ImportError:
        print("probe_round138_shell_click_ahead SKIP-ENV: playwright 未安装")
        return 2
    app_port = next((p for p in range(9010, 9045) if free_port(p)), None)
    if app_port is None:
        print("probe_round138_shell_click_ahead SKIP-ENV: 无空闲端口")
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
        deadline = time.time() + 60
        while time.time() < deadline:
            try:
                c = http.client.HTTPConnection("127.0.0.1", app_port, timeout=2)
                c.request("GET", "/api/health")
                if c.getresponse().status == 200:
                    break
            except Exception:
                time.sleep(0.4)
        else:
            print("probe_round138_shell_click_ahead SKIP-ENV: 服务未就绪")
            return 2
        base = f"http://127.0.0.1:{app_port}"
        app_body = open(os.path.join(ROOT, "web/static/app.js"), "rb").read()
        cases = [
            ("scene-dream", "/", '.scene-chip[data-scene="dream"]',
             "document.getElementById('view-dream').classList.contains('active')"),
            ("more", "/", "#funcMoreBtn",
             "document.getElementById('funcGrid').classList.contains('more-open')"),
            ("account", "/", "#dailyAcct",
             "document.getElementById('view-account').classList.contains('active')"),
            ("theme", "/", "#themeToggle",
             "document.documentElement.getAttribute('data-theme')==='dark'"),
            ("deep-bnav-account", "/?view=tarot", '[data-bnav="account"]',
             "document.getElementById('view-account').classList.contains('active')"),
        ]
        with sync_playwright() as pw:
            browser = pw.chromium.launch()
            for label, path, selector, assertion in cases:
                ctx = browser.new_context(viewport={"width": 390, "height": 844})
                ctx.add_init_script(
                    "localStorage.setItem('xmguest','1');"
                    "localStorage.setItem('welcomed','1');")
                page = ctx.new_page()
                pending = []

                def hold_app(route):
                    pending.append(route)

                page.route("**/static/app.js*", hold_app)
                page.goto(base + path, wait_until="commit")
                page.wait_for_selector(selector, state="visible", timeout=8000)
                for _ in range(30):
                    if pending:
                        break
                    page.wait_for_timeout(100)
                ready_before = page.evaluate(
                    "!!(window.__funcCardsReady || window.__bottomNavReady || "
                    "window.__themeToggleReady || window.__dailyAcctReady)")
                page.click(selector, timeout=3000)
                page.wait_for_timeout(180)
                early_state = page.evaluate(assertion)
                early_feedback = page.evaluate(
                    "(sel) => !!document.querySelector(sel) && "
                    "document.querySelector(sel).classList.contains('early-tap')",
                    selector)
                if pending:
                    pending[0].fulfill(
                        body=app_body, content_type="application/javascript")
                page.wait_for_timeout(3200)
                late_state = page.evaluate(assertion)
                print(label, "ready=", ready_before,
                      "early=", early_state, "feedback=", early_feedback,
                      "late=", late_state)
                if ready_before or early_state or not early_feedback or not late_state:
                    failures.append(
                        f"{label} 慢加载入口重放异常 ready={ready_before} "
                        f"early={early_state} feedback={early_feedback} late={late_state}")
                ctx.close()

            # deep link 下首页类入口仍不许误接管：deep 壳里即使误露出
            # 场景快捷条，也不应在初始化后把用户从 tarot 拉去 dream。
            ctx = browser.new_context(viewport={"width": 390, "height": 844})
            ctx.add_init_script(
                "localStorage.setItem('xmguest','1');"
                "localStorage.setItem('welcomed','1');")
            page = ctx.new_page()
            pending = []
            page.route("**/static/app.js*", lambda route: pending.append(route))
            page.goto(base + "/?view=tarot", wait_until="commit")
            page.wait_for_selector('.scene-chip[data-scene="dream"]',
                                   state="visible", timeout=8000)
            for _ in range(30):
                if pending:
                    break
                page.wait_for_timeout(100)
            page.click('.scene-chip[data-scene="dream"]')
            if pending:
                pending[0].fulfill(
                    body=app_body, content_type="application/javascript")
            page.wait_for_timeout(2800)
            deep_view = page.evaluate("document.body.dataset.view")
            dream_active = page.evaluate(
                "document.getElementById('view-dream').classList.contains('active')")
            print("deep-scene-blocked", "view=", deep_view,
                  "dream_active=", dream_active)
            if deep_view != "tarot" or dream_active:
                failures.append(
                    f"deep link 首页场景入口误接管 view={deep_view} dream={dream_active}")
            ctx.close()
            browser.close()
    finally:
        srv.terminate()
        try:
            srv.wait(timeout=5)
        except subprocess.TimeoutExpired:
            srv.kill()
    if failures:
        print("probe_round138_shell_click_ahead FAIL")
        for f in failures:
            print(" -", f)
        return 1
    print("probe_round138_shell_click_ahead PASS")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
