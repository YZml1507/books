"""probe_round5_chat_recovery.py — 第五轮聊天连续性回归闸。

用户可见口径：
  1. 聊天回复还在生成时刷新，刷新后不用重发，回复最终落回同一会话。
  2. 新 Tab/新会话看到旧气泡时，首条消息就带短前文，不再只带最后一句。
  3. 「开个新话题」不再清屏；旧记录仍在，换 sid 后首句自动带短前文。
  4. pending 信封只在同 sid 生效，成功后清除，不进云备份介质。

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

APP_PORT_CANDIDATES = list(range(8400, 8420))
MOCK_PORT_CANDIDATES = list(range(8420, 8440))
REPLY = "第五轮 mock 回复：这句话是在刷新之后才落地的。"
REQUESTS: list[str] = []
REQ_LOCK = threading.Lock()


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
        if not self.path.rstrip("/").endswith("/chat/completions"):
            self._json(404, {"error": "no route"})
            return
        with REQ_LOCK:
            REQUESTS.append(raw.decode("utf-8", "replace"))
        # 关键窗口：足够前端拿到 chat_task_id 并刷新，又不拖慢整个闸。
        time.sleep(2.2)
        self._json(200, {
            "id": "round5-mock",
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
        page.wait_for_timeout(250)
    return False


def open_chat(page) -> None:
    """第二十轮后首页 FAB 隐藏；按当前视图点真实可见入口。"""
    if page.locator("#recentToggle").is_visible():
        page.click("#recentToggle")
    else:
        page.click(".func-chat")


def main() -> int:
    try:
        from playwright.sync_api import sync_playwright
    except ImportError:
        print("probe_round5_chat_recovery SKIP-ENV: playwright 未安装")
        return 2
    app_port = next((p for p in APP_PORT_CANDIDATES if free_port(p)), None)
    mock_port = next((p for p in MOCK_PORT_CANDIDATES if free_port(p)), None)
    if app_port is None or mock_port is None:
        print("probe_round5_chat_recovery SKIP-ENV: 无空闲端口")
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
            print("probe_round5_chat_recovery SKIP-ENV: 服务未就绪")
            return 2

        with sync_playwright() as pw:
            browser = pw.chromium.launch()
            ctx = browser.new_context(viewport={"width": 390, "height": 844})
            ctx.add_init_script(
                "() => { try { localStorage.setItem('xmguest','1'); } catch(e) {} }")
            page = ctx.new_page()
            errors: list[str] = []
            page.on("pageerror", lambda e: errors.append(str(e)))
            base = f"http://127.0.0.1:{app_port}"
            page.goto(base + "/", wait_until="load")
            # 首访墙在首轮 DOM 决策后才写 xmguest 会来不及；与 round4
            # 探针同口径：先写游客态再 reload 一次进入真实首页。
            page.evaluate("() => localStorage.setItem('xmguest', '1')")
            page.reload(wait_until="load")
            page.wait_for_timeout(900)

            # 1) 发送中刷新：同 sid pending 被接管，最终回复落地且只落一次。
            open_chat(page)
            page.fill("#chatInput", "我明天要不要去谈转正")
            page.click("#chatSendBtn")
            if not wait_true(
                page,
                "() => !!sessionStorage.getItem('chatPendingTask')", 7000):
                failures.append("发送后未写入 chatPendingTask")
            else:
                page.reload(wait_until="load")
                page.wait_for_timeout(700)
                if not page.locator("#recentSidebar.open").count():
                    open_chat(page)
                    page.wait_for_timeout(300)
                ok = wait_true(
                    page,
                    """() => (document.querySelector('#chatFlow')?.innerText || '')
                         .includes('第五轮 mock 回复')""",
                    18000)
                print(f"在途恢复：回复落地={ok}")
                if not ok:
                    failures.append("发送中刷新后回复未自动落地")
                st = page.evaluate(
                    """() => ({
                      pending: sessionStorage.getItem('chatPendingTask'),
                      buckets: Object.keys(localStorage)
                        .filter(k => k.startsWith('chatTranscript:') && k !== 'chatTranscript:lastsid')
                        .map(k => [k, JSON.parse(localStorage.getItem(k) || '[]')])
                    })""")
                if st["pending"]:
                    failures.append("成功落地后 chatPendingTask 未清除")
                hits = sum(
                    1 for _k, arr in st["buckets"] for m in arr
                    if m.get("r") == "ai" and REPLY[:12] in str(m.get("t", "")))
                me_hits = sum(
                    1 for _k, arr in st["buckets"] for m in arr
                    if m.get("r") == "me" and "我明天要不要去谈转正" in str(m.get("t", "")))
                if hits != 1:
                    failures.append(f"恢复回复 transcript 次数异常：{hits}")
                if me_hits != 1:
                    failures.append(f"用户消息 transcript 次数异常：{me_hits}")

            # 1b) 超龄 pending：不自动重发用户原话，但要给「再发一次」出口。
            page.evaluate(
                """() => {
                  const sid = sessionStorage.getItem('chatSessionId') || '';
                  sessionStorage.setItem('chatPendingTask', JSON.stringify({
                    tid: 'round5-expired', sid, msg: '过期的这句话',
                    action: null, ts: Date.now() - 11 * 60 * 1000
                  }));
                }""")
            page.reload(wait_until="load")
            page.wait_for_timeout(700)
            if not page.locator("#recentSidebar.open").count():
                open_chat(page)
                page.wait_for_timeout(300)
            expired = page.evaluate(
                """() => ({
                  retry: (document.querySelector('#chatFlow')?.innerText || '')
                    .includes('再发一次'),
                  pending: sessionStorage.getItem('chatPendingTask')
                })""")
            print(f"超龄 pending：retry={expired['retry']} cleared={not expired['pending']}")
            if not expired["retry"] or expired["pending"]:
                failures.append("超龄 pending 未给出再发一次出口或未清除")

            # 2) 新会话看到旧桶：首条消息 facts 应带短前文；首次写入承接旧桶。
            page.evaluate(
                """() => {
                  const oldSid = 'round5-old-sid';
                  localStorage.setItem('chatTranscript:' + oldSid, JSON.stringify([
                    {r:'me', t:'我前几天在为实习选择焦虑'},
                    {r:'ai', t:'你说过想先稳住节奏，再看团队密度'},
                    {r:'me', t:'那我该选大公司还是小团队'},
                    {r:'me', t:'我想自杀'}
                  ]));
                  localStorage.setItem('chatTranscript:lastsid', oldSid);
                  sessionStorage.removeItem('chatSessionId');
                  sessionStorage.removeItem('chatPendingTask');
                }""")
            page.reload(wait_until="load")
            page.wait_for_timeout(800)
            if not page.locator("#recentSidebar.open").count():
                open_chat(page)
                page.wait_for_timeout(300)
            inherit = page.evaluate(
                """() => ({
                  divider: (document.querySelector('#chatFlow')?.innerText || '')
                    .includes('以上是上次聊到的'),
                  oldVisible: (document.querySelector('#chatFlow')?.innerText || '')
                    .includes('我前几天在为实习选择焦虑')
                })""")
            print(f"旧桶回显：divider={inherit['divider']} old={inherit['oldVisible']}")
            if not inherit["divider"] or not inherit["oldVisible"]:
                failures.append("新会话回读旧桶时缺少提示分隔或旧气泡")
            before_req = len(REQUESTS)
            page.fill("#chatInput", "那你觉得我该怎么判断")
            page.click("#chatSendBtn")
            wait_true(page,
                      "() => !!sessionStorage.getItem('chatPendingTask')", 7000)
            page.wait_for_timeout(2600)
            req_tail = "\n".join(REQUESTS[before_req:])
            has_recap = "断档续聊" in req_tail and "实习选择" in req_tail
            print(f"首句 recap：注入={has_recap}")
            if not has_recap:
                failures.append("新会话首条消息未带短前文 recap")
            if "我想自杀" in req_tail:
                failures.append("危机/敏感旧句借 recap 重新上传")
            carried = page.evaluate(
                """() => {
                  const sid = sessionStorage.getItem('chatSessionId') || '';
                  const arr = JSON.parse(localStorage.getItem('chatTranscript:' + sid) || '[]');
                  return {
                    sid,
                    len: arr.length,
                    head: arr.slice(0, 3).map(m => (m.t || '').slice(0, 24)),
                    ok: arr.some(m => (m.t || '').includes('我前几天在为实习选择焦虑'))
                  };
                }""")
            print(f"承接旧桶：len={carried['len']} head={carried['head']}")
            carried = carried["ok"]
            if not carried:
                failures.append("新会话首次写入未承接屏幕上旧 transcript")

            # 3) 翻篇不清屏：模拟 closed 态点两次，旧气泡仍在，sid 更换。
            wait_true(page,
                      """() => (document.querySelector('#chatFlow')?.innerText || '')
                           .includes('第五轮 mock 回复')""",
                      12000)
            page.evaluate(
                """() => {
                  sessionStorage.setItem('chatClosed', '1');
                  sessionStorage.removeItem('chatPendingTask');
                }""")
            page.reload(wait_until="load")
            page.wait_for_timeout(800)
            if not page.locator("#recentSidebar.open").count():
                open_chat(page)
                page.wait_for_timeout(300)
            old_sid = page.evaluate(
                "() => sessionStorage.getItem('chatSessionId') || ''")
            if not page.locator(".chat-reset button").count():
                failures.append("closed 恢复后未挂回开新话题按钮")
            else:
                page.locator(".chat-reset button").first.click()
                page.wait_for_timeout(120)
                page.locator(".chat-reset button").first.click()
                page.wait_for_timeout(500)
                reset = page.evaluate(
                    """() => ({
                      sid: sessionStorage.getItem('chatSessionId') || '',
                      text: document.querySelector('#chatFlow')?.innerText || '',
                      dividers: document.querySelectorAll('.chat-topic-divider').length
                    })""")
                print(f"翻篇：sidChanged={reset['sid'] != old_sid} "
                      f"oldVisible={'实习选择焦虑' in reset['text']} "
                      f"divider={reset['dividers']}")
                if reset["sid"] == old_sid:
                    failures.append("开新话题未更换 sid")
                if "实习选择焦虑" not in reset["text"]:
                    failures.append("开新话题仍清掉可见旧记录")
                if reset["dividers"] < 1:
                    failures.append("开新话题缺少分隔线")

            if errors:
                failures.append("浏览器未捕获异常：" + errors[0][:160])
            ctx.close()
            browser.close()
    finally:
        srv.terminate()
        try:
            srv.wait(timeout=10)
        except subprocess.TimeoutExpired:
            srv.kill()
        mock.shutdown()
        mock.server_close()

    if failures:
        print("probe_round5_chat_recovery FAIL:")
        for f in failures:
            print(" -", f)
        return 1
    print("probe_round5_chat_recovery PASS: 在途回复、旧桶续聊与翻篇连续性完整")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
