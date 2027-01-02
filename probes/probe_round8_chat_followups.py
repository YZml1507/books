"""probe_round8_chat_followups.py — 第八轮聊天一键追问闭环回归闸。

用户可见口径：
  1. 出结果后点「聊聊这件事」，空态消失后仍能看到当前结果的轻量追问。
  2. 点追问 chip 不手工输入也能发出完整问题；390×667 下输入框不被挤出屏。
  3. 先测八字再测塔罗，追问塔罗时不拿旧八字 facts 串台，result_ref 跟随当前结果。
  4. 五行人格页聊结果不退成日签；敏感问句自动进聊时先被本地接住，不发 /api/chat。

退出码：0 全绿；1 有回归；2 环境不可用。
"""
from __future__ import annotations

import http.client
import json
import os
import socket
import subprocess
import sys
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
for _p in (ROOT, os.path.join(ROOT, "src")):
    if _p not in sys.path:
        sys.path.insert(0, _p)
try:
    sys.stdout.reconfigure(encoding="utf-8")
except Exception:
    pass

APP_PORT_CANDIDATES = list(range(8520, 8540))
MOCK_PORT_CANDIDATES = list(range(8540, 8560))
REPLY = "第八轮 mock 回复：追问这条已经接上了。"


def free_port(p: int) -> bool:
    with socket.socket() as s:
        return s.connect_ex(("127.0.0.1", p)) != 0


class MockLLM(BaseHTTPRequestHandler):
    def _json(self, code: int, obj: dict) -> None:
        body = json.dumps(obj, ensure_ascii=False).encode("utf-8")
        self.send_response(code)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_POST(self) -> None:  # noqa: N802
        raw = self.rfile.read(int(self.headers.get("Content-Length") or 0))
        if raw and not self.path.rstrip("/").endswith("/chat/completions"):
            self._json(404, {"error": "no route"})
            return
        self._json(200, {
            "id": "round8-mock",
            "object": "chat.completion",
            "choices": [{"index": 0, "message": {
                "role": "assistant", "content": REPLY},
                "finish_reason": "stop"}],
            "usage": {"prompt_tokens": 0, "completion_tokens": 0,
                      "total_tokens": 0},
        })

    def log_message(self, fmt, *args):  # noqa: A003
        return


def wait_true(page, js: str, timeout_ms: int = 15000) -> bool:
    deadline = time.time() + timeout_ms / 1000
    while time.time() < deadline:
        try:
            if page.evaluate(js):
                return True
        except Exception:
            pass
        page.wait_for_timeout(200)
    return False


def main() -> int:
    try:
        from playwright.sync_api import sync_playwright
    except ImportError:
        print("probe_round8_chat_followups SKIP-ENV: playwright 未安装")
        return 2
    app_port = next((p for p in APP_PORT_CANDIDATES if free_port(p)), None)
    mock_port = next((p for p in MOCK_PORT_CANDIDATES if free_port(p)), None)
    if app_port is None or mock_port is None:
        print("probe_round8_chat_followups SKIP-ENV: 无空闲端口")
        return 2

    mock = ThreadingHTTPServer(("127.0.0.1", mock_port), MockLLM)
    threading.Thread(target=mock.serve_forever, daemon=True).start()

    env = dict(os.environ)
    env["PYTHONPATH"] = os.pathsep.join([ROOT, os.path.join(ROOT, "src")])
    env["PYTHONIOENCODING"] = "utf-8"
    env.pop("BOOKS_LLM_DISABLE", None)
    env["BOOKS_LLM_API_KEY"] = "mock"
    env["BOOKS_LLM_BASE_URL"] = f"http://127.0.0.1:{mock_port}/v1"
    env["BOOKS_LLM_MODEL"] = "mock"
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
            print("probe_round8_chat_followups SKIP-ENV: 服务未就绪")
            return 2

        with sync_playwright() as pw:
            browser = pw.chromium.launch()
            ctx = browser.new_context(viewport={"width": 390, "height": 844})
            ctx.add_init_script(
                "() => { try { localStorage.setItem('xmguest','1'); } catch(e) {} }")
            page = ctx.new_page()
            errors: list[str] = []
            chat_payloads: list[dict] = []
            page.on("pageerror", lambda e: errors.append(str(e)))

            def on_request(req):
                if req.method == "POST" and req.url.rstrip("/").endswith("/api/chat"):
                    try:
                        chat_payloads.append(json.loads(req.post_data or "{}"))
                    except Exception:
                        chat_payloads.append({"_parse_error": True})

            page.on("request", on_request)
            base = f"http://127.0.0.1:{app_port}"
            page.goto(base + "/", wait_until="load")
            page.evaluate("() => localStorage.setItem('xmguest', '1')")
            page.reload(wait_until="load")
            page.wait_for_timeout(900)
            page.evaluate("() => window.__dailyCoverCleanup && window.__dailyCoverCleanup()")

            # 先出一张八字，让 CHAT_LAST_FACTS 驻留旧坐标；再出塔罗。
            page.evaluate("() => showView('bazi')")
            # R138：这个探针原本只选性别，从来不填年月日；R133 后
            #  required/text 日期语义让空表按设计被前端拦下。要测
            #  结果后的追问链，夹具必须先给出合法生日。
            page.fill('#year', '1990')
            page.fill('#month', '5')
            page.fill('#day', '15')
            page.select_option('#gender', '女')
            page.click("#submit")
            if not wait_true(
                page,
                "() => (document.querySelector('#result')?.textContent || '').length > 500",
                15000):
                failures.append("八字结果未生成")
            page.evaluate("() => showView('tarot')")
            page.click("#trQ1")
            if not wait_true(
                page,
                "() => (document.querySelector('#trResult')?.textContent || '').length > 300",
                15000):
                failures.append("塔罗结果未生成")

            old_pillars = page.evaluate(
                """() => (((JSON.parse(sessionStorage.getItem('lastResult:bazi') || '{}')
                  .json || {}).paipan || {}).render || '').split('　')[0]""")
            tarot_ref = page.evaluate(
                """() => (JSON.parse(sessionStorage.getItem('lastResult:tarot') || '{}')
                  .json || {}).result_ref || ''""")

            # 聊聊这件事：空态被移除后，追问条仍在输入区上方。
            entry_count = page.locator("#trResult [data-chat-entry]").count()
            if entry_count != 1:
                failures.append(f"塔罗聊天入口数异常：{entry_count}")
            else:
                page.click("#trResult [data-chat-entry]")
            if not wait_true(
                page,
                "() => (document.querySelector('#chatFlow')?.innerText || '').includes('第八轮 mock 回复')",
                15000):
                failures.append("首轮 mock 回复未落地")
            bar = page.evaluate(
                """() => { const b = document.querySelector('#chatFollowupBar');
                  const r = b.getBoundingClientRect();
                  return { hidden: b.hidden, h: r.height, chips: [...b.querySelectorAll('.chat-chip')]
                    .map(c => ({ text: c.textContent, ask: c.dataset.ask,
                      h: c.getBoundingClientRect().height })) }; }""")
            print(f"追问条：{bar}")
            if bar["hidden"] or len(bar["chips"]) != 2:
                failures.append("塔罗结果追问条未显示 2 枚追问")
            elif not any("这组牌最要我注意什么" in c["ask"] for c in bar["chips"]):
                failures.append("追问 data-ask 不含塔罗完整问题")
            if bar["h"] > 37:
                failures.append(f"追问条超高：{bar['h']}")
            if any(c["h"] < 24 for c in bar["chips"]):
                failures.append("追问 chip 触控高度低于 WCAG 底线")

            # 390×667：新增 chrome 不得把输入框挤出屏，也不能造成页面横溢。
            page.set_viewport_size({"width": 390, "height": 667})
            page.wait_for_timeout(300)
            geom = page.evaluate(
                """() => { const i = document.querySelector('#chatInput').getBoundingClientRect();
                  return { bottom: i.bottom, top: i.top, vw: innerWidth,
                    pageW: document.documentElement.scrollWidth }; }""")
            print(f"390×667 输入框几何：{geom}")
            if geom["bottom"] > 667 or geom["top"] < 0:
                failures.append(f"追问条挤出输入框：{geom}")
            if geom["pageW"] > geom["vw"]:
                failures.append(f"页面横向溢出：{geom}")

            # 一键追问：facts 必须是当前塔罗，不是先前八字的 CHAT_LAST_FACTS。
            before = len(chat_payloads)
            first_ask = bar["chips"][0]["ask"] if bar["chips"] else ""
            if first_ask:
                page.click("#chatFollowupBar .chat-chip")
            deadline = time.time() + 5
            while time.time() < deadline and len(chat_payloads) <= before:
                page.wait_for_timeout(100)
            if len(chat_payloads) <= before:
                failures.append("点击追问 chip 未发出 /api/chat")
                payload = {}
            else:
                payload = chat_payloads[-1]
            facts = payload.get("facts") or []
            if payload.get("message") != first_ask:
                failures.append("追问 chip 未发送完整 data-ask 问题")
            if not any(str(f).startswith("牌：") for f in facts):
                failures.append(f"追问 facts 未带塔罗牌坐标：{facts}")
            if old_pillars and any(old_pillars in str(f) for f in facts):
                failures.append("追问 facts 仍带旧八字 CHAT_LAST_FACTS 串台")
            if tarot_ref and payload.get("result_ref") != tarot_ref:
                failures.append("追问 result_ref 未跟随当前塔罗结果")

            # 敏感问句拼进自动首句时：本地接住，不再发 /api/chat。
            page.wait_for_timeout(1600)
            before_sensitive = len(chat_payloads)
            page.evaluate(
                """() => { LAST_RESULT.tarot.question = '他动手打我怎么办';
                  autoSendChatContext(); }""")
            page.wait_for_timeout(700)
            if len(chat_payloads) != before_sensitive:
                failures.append("敏感自动首句仍发起 /api/chat")
            if not page.evaluate(
                "() => (document.querySelector('#chatFlow')?.innerText || '').includes('愿意说出来已经很不容易')"):
                failures.append("敏感自动首句未出现本地接住文案")

            # 五行人格：结果存在 bazi 键，但用户仍在 renge 页；聊聊这件事不应退成日签。
            # 先收起聊天侧栏——它打开时主区按设计 inert，不能继续点功能页。
            if page.locator("#recentSidebar.open").count():
                page.click("#recentClose")
                page.wait_for_timeout(250)
            page.evaluate("() => showView('renge')")
            page.fill('#rg_year', '1990')
            page.fill('#rg_month', '5')
            page.fill('#rg_day', '15')
            page.select_option('#rg_gender', '女')
            page.click("#rgSubmit")
            if not wait_true(
                page,
                "() => !!document.querySelector('#rgResult .renge-card')",
                15000):
                failures.append("五行人格结果未生成")
            page.wait_for_timeout(1600)
            before_rg = len(chat_payloads)
            if page.locator("#rgResult [data-chat-entry]").count() != 1:
                failures.append("五行人格聊天入口缺失")
            else:
                page.click("#rgResult [data-chat-entry]")
            deadline = time.time() + 5
            while time.time() < deadline and len(chat_payloads) <= before_rg:
                page.wait_for_timeout(100)
            if len(chat_payloads) <= before_rg:
                failures.append("五行人格聊聊这件事未发出 /api/chat")
            else:
                rg_payload = chat_payloads[-1]
                if "我的八字是" not in str(rg_payload.get("message", "")):
                    failures.append(f"五行人格聊天退成非八字上下文：{rg_payload.get('message')}")
                if "今天的日签" in str(rg_payload.get("message", "")):
                    failures.append("五行人格聊天误退成日签")

            if errors:
                failures.append("页面 JS 错误：" + " | ".join(errors[:3]))
            ctx.close()
            browser.close()
    finally:
        srv.terminate()
        try:
            srv.wait(timeout=5)
        except subprocess.TimeoutExpired:
            srv.kill()
        mock.shutdown()
        mock.server_close()

    if failures:
        print("probe_round8_chat_followups FAIL")
        for f in failures:
            print(" -", f)
        return 1
    print("probe_round8_chat_followups PASS: 结果追问、上下文纠偏与敏感前置闸达标")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
