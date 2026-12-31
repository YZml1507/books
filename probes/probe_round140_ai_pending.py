"""probe_round140_ai_pending.py — 第140轮 AI 补充上下文状态回归闸。

用户可见口径：
  1. AI 异步补写时在结果卡内出现非交互 pending 占位，不再弹 fixed toast。
  2. AI 到达后 pending 原位替换成正式 AI 块。
  3. AI 任务 404/失败后 pending 被撤掉，只留下既有轻提示，不留空壳。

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

APP_PORT_CANDIDATES = list(range(8620, 8640))
AI_TEXT = "第140轮后来补上的AI解读"


def free_port(p: int) -> bool:
    with socket.socket() as s:
        return s.connect_ex(("127.0.0.1", p)) != 0


def wait_true(page, js: str, timeout_ms: int = 10000) -> bool:
    deadline = time.time() + timeout_ms / 1000
    while time.time() < deadline:
        try:
            if page.evaluate(js):
                return True
        except Exception:
            pass
        page.wait_for_timeout(180)
    return False


def main() -> int:
    try:
        from playwright.sync_api import sync_playwright
    except ImportError:
        print("probe_round140_ai_pending SKIP-ENV: playwright 未安装")
        return 2
    app_port = next((p for p in APP_PORT_CANDIDATES if free_port(p)), None)
    if app_port is None:
        print("probe_round140_ai_pending SKIP-ENV: 无空闲端口")
        return 2

    env = dict(os.environ)
    env["PYTHONPATH"] = os.pathsep.join([ROOT, os.path.join(ROOT, "src")])
    env["PYTHONIOENCODING"] = "utf-8"
    env["BOOKS_LLM_DISABLE"] = "1"
    env["BOOKS_PAIPAN_HISTORY_DISABLE"] = "1"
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
                c = http.client.HTTPConnection("127.0.0.1", app_port, timeout=3)
                c.request("GET", "/api/health")
                if c.getresponse().status == 200:
                    break
            except Exception:
                time.sleep(0.4)
        else:
            print("probe_round140_ai_pending SKIP-ENV: 服务未就绪")
            return 2

        with sync_playwright() as pw:
            browser = pw.chromium.launch()
            ctx = browser.new_context(viewport={"width": 390, "height": 844}, is_mobile=True)
            ctx.add_init_script(
                "try { localStorage.setItem('xmguest','1');"
                "localStorage.setItem('welcomed','1'); } catch(e) {}")
            page = ctx.new_page()
            errors: list[str] = []
            page.on("pageerror", lambda e: errors.append(str(e)))
            base = f"http://127.0.0.1:{app_port}"

            ai_state = {"bazi_calls": 0, "ai_calls": 0}

            def bazi_route(route):
                resp = route.fetch()
                j = resp.json()
                ai_state["bazi_calls"] += 1
                j["ai_task_id"] = "r140-ai" if ai_state["bazi_calls"] == 1 else "r140-404"
                route.fulfill(response=resp, json=j)

            def ai_done_route(route):
                ai_state["ai_calls"] += 1
                if ai_state["ai_calls"] < 3:
                    route.fulfill(status=200, content_type="application/json",
                                  json={"status": "pending"})
                else:
                    route.fulfill(status=200, content_type="application/json",
                                  json={"status": "done", "text": AI_TEXT})

            page.route("**/api/bazi", bazi_route)
            page.route("**/api/ai/r140-ai", ai_done_route)
            page.route("**/api/ai/r140-404", lambda route: route.fulfill(
                status=404, content_type="application/json", json={"detail": "not found"}))

            page.goto(base + "/?view=bazi", wait_until="load")
            page.wait_for_timeout(900)
            page.fill("#year", "1990")
            page.fill("#month", "5")
            page.fill("#day", "15")
            page.select_option("#gender", "女")
            page.click("#submit")

            if not wait_true(page, "() => !!document.querySelector('#result .ai-polish-pending')", 7000):
                failures.append("AI 轮询开始后结果卡内没有 pending 占位")
            else:
                early = page.evaluate("""() => ({
                  text: document.querySelector('#result .ai-polish-pending').innerText,
                  interactive: !!document.querySelector('#result .ai-polish-pending button,#result .ai-polish-pending a,#result .ai-polish-pending [role="button"]'),
                  toast: [...document.querySelectorAll('.toast-item')].map(x => x.innerText).join('|')
                })""")
                print("pending 早期态：", early)
                if "正在补" not in early["text"] or "先看上面的结果" not in early["text"]:
                    failures.append(f"pending 文案不透明：{early['text']}")
                if early["interactive"]:
                    failures.append("pending 占位含有可交互控件")
                if "小满又补了一句" in early["toast"]:
                    failures.append("pending 阶段仍出现旧 fixed toast")

            if not wait_true(page, "() => (document.querySelector('#result .ai-polish') || {}).textContent && document.querySelector('#result .ai-polish').textContent.includes('第140轮后来补上的AI解读')", 10000):
                failures.append("AI done 后正式 AI 块未完整出现")
            final = page.evaluate("""() => ({
              pending: !!document.querySelector('#result .ai-polish-pending'),
              ai: (document.querySelector('#result .ai-polish') || {}).innerText || '',
              toast: [...document.querySelectorAll('.toast-item')].map(x => x.innerText).join('|')
            })""")
            print("AI 到达态：", {"pending": final["pending"], "ai_len": len(final["ai"]), "toast": final["toast"]})
            if final["pending"]:
                failures.append("AI 到达后 pending 占位未撤除/替换")
            if AI_TEXT not in final["ai"]:
                failures.append("正式 AI 块内容缺失")
            if "小满又补了一句" in final["toast"]:
                failures.append("AI 到达后仍弹旧 fixed toast")

            # 第二轮返回 404：pending 必须先出现、终态必须撤掉且只留轻提示。
            page.evaluate("document.getElementById('baziAdvanced').open = true")
            page.fill("#hour", "19")
            page.click("#submit")
            if not wait_true(page, "() => !!document.querySelector('#result .ai-polish-pending')", 7000):
                failures.append("404 分支轮询开始时没有 pending 占位")
            if not wait_true(page, "() => !!document.querySelector('#result .ai-polish-fail')", 10000):
                failures.append("404 后没有失败轻提示")
            terminal = page.evaluate("""() => ({
              pending: !!document.querySelector('#result .ai-polish-pending'),
              fail: (document.querySelector('#result .ai-polish-fail') || {}).innerText || ''
            })""")
            print("404 终态：", terminal)
            if terminal["pending"]:
                failures.append("404 后 pending 占位残留")
            if "没能留下来" not in terminal["fail"]:
                failures.append(f"404 轻提示文案异常：{terminal['fail']}")

            if errors:
                failures.append("页面 JS 错误：" + " | ".join(errors[:4]))
            browser.close()
    finally:
        srv.terminate()
        try:
            srv.wait(timeout=5)
        except Exception:
            srv.kill()

    if failures:
        print("probe_round140_ai_pending FAIL")
        for f in failures:
            print(" -", f)
        return 1
    print("probe_round140_ai_pending PASS")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
