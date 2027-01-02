"""probe_round139_deep_boot.py — 第一百三十九轮 deep-link 启动壳闸。

覆盖：
  1. 有效 leaf 深链在 app.js 初始化前不再露出错误首页，显示诚实加载壳。
  2. 放行 app.js 后原目标视图接管并撤壳。
  3. 普通首页与坏链不进入 deep-boot；leaf 别名按 app.js 同口径归一。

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
        print("probe_round139_deep_boot SKIP-ENV: playwright 未安装")
        return 2
    app_port = next((p for p in range(9045, 9085) if free_port(p)), None)
    if app_port is None:
        print("probe_round139_deep_boot SKIP-ENV: 无空闲端口")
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
            print("probe_round139_deep_boot SKIP-ENV: 服务未就绪")
            return 2
        base = f"http://127.0.0.1:{app_port}"
        app_body = open(os.path.join(ROOT, "web/static/app.js"), "rb").read()
        cases = [
            ("home-no-boot", "/", False, "", "home"),
            ("query-tarot", "/?view=tarot", True, "tarot", "tarot"),
            ("query-account", "/?view=account", True, "account", "account"),
            ("share-target-huangli", "/?stext=%E4%BD%A0%E5%A5%BD", True, "huangli", "huangli"),
            ("path-huangli", "/huangli", True, "huangli", "huangli"),
            ("alias-research", "/?view=research", True, "read", "read"),
            ("bogus-no-boot", "/?view=bogus", False, "", "home"),
        ]
        with sync_playwright() as pw:
            browser = pw.chromium.launch()
            for label, path, expect_boot, deep_view, final_view in cases:
                ctx = browser.new_context(viewport={"width": 390, "height": 844})
                ctx.add_init_script(
                    "localStorage.setItem('xmguest','1');"
                    "localStorage.setItem('welcomed','1');")
                page = ctx.new_page()
                pending = []
                page.route("**/static/app.js*", lambda route: pending.append(route))
                page.goto(base + path, wait_until="commit")
                page.wait_for_selector("body", timeout=8000)
                for _ in range(30):
                    if pending:
                        break
                    page.wait_for_timeout(100)
                boot = page.evaluate(
                    "document.documentElement.classList.contains('deep-boot')")
                data_view = page.evaluate(
                    "document.documentElement.getAttribute('data-deep-view')||''")
                panel_visible = page.evaluate(
                    "!!document.getElementById('deepBootPanel') && "
                    "getComputedStyle(document.getElementById('deepBootPanel')).display !== 'none'")
                home_display = page.evaluate(
                    "getComputedStyle(document.getElementById('homeMain')).display")
                any_view_visible = page.evaluate(
                    "Array.prototype.some.call(document.querySelectorAll('.view'),"
                    "function(n){return getComputedStyle(n).display!=='none'})")
                home_link = page.evaluate(
                    "!!document.querySelector('#deepBootPanel a[href=\"/\"]')")
                print(label, "boot=", boot, "deep=", data_view,
                      "panel=", panel_visible, "home_display=", home_display,
                      "view_visible=", any_view_visible)
                if expect_boot:
                    if (not boot or data_view != deep_view or not panel_visible or
                            home_display != "none" or any_view_visible or not home_link):
                        failures.append(
                            f"{label} 启动壳异常 boot={boot} deep={data_view} "
                            f"panel={panel_visible} home={home_display} view={any_view_visible}")
                else:
                    if boot or panel_visible or home_display == "none":
                        failures.append(
                            f"{label} 非leaf深链误进/首页误入启动壳 boot={boot} "
                            f"panel={panel_visible} home={home_display}")
                if pending:
                    pending[0].fulfill(
                        body=app_body, content_type="application/javascript")
                page.wait_for_timeout(3200)
                final_body = page.evaluate("document.body.dataset.view || ''")
                final_active = page.evaluate(
                    "(v) => !!document.getElementById('view-' + v) && "
                    "document.getElementById('view-' + v).classList.contains('active')",
                    final_view)
                boot_after = page.evaluate(
                    "document.documentElement.classList.contains('deep-boot')")
                panel_after = page.evaluate(
                    "getComputedStyle(document.getElementById('deepBootPanel')).display !== 'none'")
                print(label, "final=", final_body, "active=", final_active,
                      "boot_after=", boot_after)
                if final_view == "home":
                    if final_body != "home" or boot_after or panel_after:
                        failures.append(
                            f"{label} 首页收尾异常 body={final_body} boot={boot_after}")
                elif final_body != final_view or not final_active or boot_after or panel_after:
                    failures.append(
                        f"{label} 目标接管异常 body={final_body} active={final_active} "
                        f"boot={boot_after} panel={panel_after}")
                ctx.close()
            browser.close()
    finally:
        srv.terminate()
        try:
            srv.wait(timeout=5)
        except subprocess.TimeoutExpired:
            srv.kill()
    if failures:
        print("probe_round139_deep_boot FAIL")
        for f in failures:
            print(" -", f)
        return 1
    print("probe_round139_deep_boot PASS")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
