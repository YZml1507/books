"""probe_round137_chat_entry_copy.py — 第一百三十七轮用户直报修复闸。

覆盖：
  1. 慢加载时桌面聊天 FAB 早点击不再丢失：app.js 就绪后应重放并打开侧栏。
  2. 慢加载时移动底部导航原有重放能力不回归。
  3. 初始化完成后桌面 FAB 开/关/重开仍正常。
  4. 未来信说明只保留草稿与日期事实，不再出现拟人化隐私承诺长句。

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
        print("probe_round137_chat_entry_copy SKIP-ENV: playwright 未安装")
        return 2
    app_port = next((p for p in range(8880, 8915) if free_port(p)), None)
    if app_port is None:
        print("probe_round137_chat_entry_copy SKIP-ENV: 无空闲端口")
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
            print("probe_round137_chat_entry_copy SKIP-ENV: 服务未就绪")
            return 2
        base = f"http://127.0.0.1:{app_port}"
        app_body = open(os.path.join(ROOT, "web/static/app.js"), "rb").read()
        with sync_playwright() as pw:
            browser = pw.chromium.launch()

            # 慢加载窗口：请求被路由吊住，入口已经渲染但 app.js 尚未初始化。
            for label, viewport, selector, path in (
                ("desktop", {"width": 1280, "height": 800}, "#recentToggle", "/"),
                ("desktop-deep", {"width": 1280, "height": 800}, "#recentToggle", "/?view=tarot"),
                ("mobile", {"width": 390, "height": 844}, '[data-bnav="chat"]', "/"),
            ):
                ctx = browser.new_context(viewport=viewport)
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
                ready_before = page.evaluate("!!window.__setRecentSidebar")
                page.click(selector, timeout=3000)
                page.wait_for_timeout(250)
                early_open = page.evaluate(
                    "document.getElementById('recentSidebar') && "
                    "document.getElementById('recentSidebar').classList.contains('open')")
                if pending:
                    pending[0].fulfill(
                        body=app_body, content_type="application/javascript")
                page.wait_for_timeout(2600)
                late_open = page.evaluate(
                    "document.getElementById('recentSidebar') && "
                    "document.getElementById('recentSidebar').classList.contains('open')")
                if ready_before or early_open or not late_open:
                    failures.append(
                        f"{label} 慢加载聊天入口重放异常 ready={ready_before} "
                        f"early={early_open} late={late_open}")

                if label == "desktop":
                    # 初始化完成后普通开/关/重开路径不应受 click-ahead 影响。
                    page.click("#recentToggle")
                    page.wait_for_timeout(320)
                    closed = page.evaluate(
                        "!document.getElementById('recentSidebar').classList.contains('open')")
                    page.click("#recentToggle")
                    page.wait_for_timeout(320)
                    reopened = page.evaluate(
                        "document.getElementById('recentSidebar').classList.contains('open')")
                    if not closed or not reopened:
                        failures.append(
                            f"desktop 初始化后 FAB 关/重开异常 closed={closed} reopened={reopened}")
                ctx.close()

            # 未来信说明：只保留必要事实，删掉拟人化隐私承诺长句。
            ctx = browser.new_context(viewport={"width": 1280, "height": 800})
            ctx.add_init_script(
                "localStorage.setItem('xmguest','1');"
                "localStorage.setItem('welcomed','1');")
            page = ctx.new_page()
            page.goto(base + "/", wait_until="domcontentloaded")
            page.wait_for_timeout(1800)
            has_write = page.evaluate("!!document.getElementById('flWrite')")
            if not has_write:
                failures.append("未来信入口 flWrite 未渲染")
            else:
                page.evaluate("document.getElementById('flWrite').click()")
                page.wait_for_timeout(300)
                note = page.evaluate(
                    "(document.querySelector('.fl-note')||{}).textContent || ''")
                if note != "没写完会自动存草稿；寄出后日期不能改。":
                    failures.append(f"未来信说明未简化：{note!r}")
                if "小满也偷看不了" in note or "日子就定啦" in note:
                    failures.append(f"未来信旧拟人解释残留：{note!r}")
            ctx.close()
            browser.close()
    finally:
        srv.terminate()
        try:
            srv.wait(timeout=5)
        except subprocess.TimeoutExpired:
            srv.kill()
    if failures:
        print("probe_round137_chat_entry_copy FAIL")
        for f in failures:
            print(" -", f)
        return 1
    print("probe_round137_chat_entry_copy PASS")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
