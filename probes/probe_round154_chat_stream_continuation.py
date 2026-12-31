"""probe_round154_chat_stream_continuation.py — 聊天断流续写浏览器回归闸。

用户可见口径：
1. 小满已经吐出的半句，在 provider 断流后不能突然变成另一段话。
2. continuation 复读尾部时不上屏重复字；终稿只补新尾巴。
3. done 时若终稿以已显文字为前缀，前端 append-only，原 DOM 文本节点不被推翻。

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

PORT_CANDIDATES = list(range(9488, 9504))
PARTIAL = "先把这件事拆小一点，"
REPEAT = "拆小一点，"
TAIL = "今晚只做完最小的一步。"
EXPECTED = PARTIAL + TAIL
HITS: list[dict] = []
CONT_REACHED = threading.Event()
CONT_GATE = threading.Event()


class MockLLM(BaseHTTPRequestHandler):
    def do_POST(self):
        n = int(self.headers.get("content-length", 0))
        body = json.loads(self.rfile.read(n) or b"{}")
        HITS.append(body)
        user_msg = ""
        for m in reversed(body.get("messages") or []):
            if m.get("role") == "user":
                user_msg = str(m.get("content") or "")
                break
        if "测试中断续写" not in user_msg:
            self.send_response(200)
            self.send_header("content-type", "application/json")
            self.end_headers()
            self.wfile.write(json.dumps(
                {"choices": [{"message": {"content": "普通 mock 回复"}}]}
            ).encode())
            return
        if not body.get("stream"):
            # 已经露出 partial 后，正确实现绝不应该再走同题 buffered 重试。
            self.send_response(500)
            self.end_headers()
            return
        self.send_response(200)
        self.send_header("content-type", "text/event-stream")
        self.send_header("cache-control", "no-cache")
        self.end_headers()

        def piece(txt: str, finish=None):
            chunk = {"choices": [{"delta": {"content": txt},
                                  "finish_reason": finish}]}
            self.wfile.write(("data: " + json.dumps(
                chunk, ensure_ascii=False) + "\n\n").encode())
            self.wfile.flush()

        try:
            if "刚才的回答在这里中断" in user_msg:
                # 逐字分片逼近真实 SSE；复读 overlap 不能先上屏再消失。
                for cpiece in REPEAT:
                    piece(cpiece)
                CONT_REACHED.set()
                CONT_GATE.wait(6)
                piece(TAIL, "stop")
                self.wfile.write(b"data: [DONE]\n\n")
                self.wfile.flush()
            else:
                piece("先把这件事")
                piece("拆小一点，")
                # 无 finish / 无 [DONE]：模拟 provider 断流。
        except (BrokenPipeError, ConnectionResetError):
            pass

    def log_message(self, *a):
        pass


def free_port(p: int) -> bool:
    with socket.socket() as s:
        return s.connect_ex(("127.0.0.1", p)) != 0


def main() -> int:
    try:
        from playwright.sync_api import sync_playwright
    except ImportError:
        print("probe_round154_chat_stream_continuation SKIP-ENV: playwright 未安装")
        return 2
    port = next((p for p in PORT_CANDIDATES if free_port(p)), None)
    if port is None:
        print("probe_round154_chat_stream_continuation SKIP-ENV: 无空闲端口")
        return 2

    mock = ThreadingHTTPServer(("127.0.0.1", 0), MockLLM)
    threading.Thread(target=mock.serve_forever, daemon=True).start()
    mock_port = mock.server_address[1]

    env = dict(os.environ)
    env["PYTHONPATH"] = os.pathsep.join([ROOT, os.path.join(ROOT, "src")])
    env["PYTHONIOENCODING"] = "utf-8"
    env.pop("BOOKS_LLM_DISABLE", None)
    env["BOOKS_LLM_API_KEY"] = "probe-mock"
    env["BOOKS_LLM_BASE_URL"] = f"http://127.0.0.1:{mock_port}/v1"
    env["BOOKS_LLM_MODEL"] = "probe-mock"
    env["BOOKS_PAIPAN_HISTORY_DISABLE"] = "1"
    srv = subprocess.Popen(
        [sys.executable, "-m", "uvicorn", "web.app:app",
         "--host", "127.0.0.1", "--port", str(port), "--log-level", "warning"],
        cwd=ROOT, env=env, stdout=subprocess.DEVNULL, stderr=subprocess.STDOUT)
    failures: list[str] = []
    try:
        deadline = time.time() + 45
        while time.time() < deadline:
            try:
                c = http.client.HTTPConnection("127.0.0.1", port, timeout=2)
                c.request("GET", "/api/health")
                if c.getresponse().status == 200:
                    break
            except Exception:
                time.sleep(0.4)
        else:
            print("probe_round154_chat_stream_continuation SKIP-ENV: 服务未就绪")
            return 2

        seed = (
            "localStorage.setItem('xmguest','1');"
            "localStorage.setItem('welcomed','1');"
            "localStorage.setItem('me',JSON.stringify({y:1990,m:5,d:15,h:10,g:'f'}));"
        )
        with sync_playwright() as pw:
            browser = pw.chromium.launch()
            ctx = browser.new_context(
                viewport={"width": 1280, "height": 800}, service_workers="block",
                timezone_id="Asia/Shanghai")
            ctx.add_init_script(seed)
            page = ctx.new_page()
            errors: list[str] = []
            page.on("pageerror", lambda e: errors.append(str(e)))
            page.goto(f"http://127.0.0.1:{port}/", wait_until="load")
            page.wait_for_selector("#recentToggle", timeout=10000)
            page.evaluate("() => document.getElementById('recentToggle').click()")
            page.wait_for_selector("#chatInput", timeout=8000)
            page.fill("#chatInput", "测试中断续写")
            page.evaluate("() => document.getElementById('chatSendBtn').click()")

            if not CONT_REACHED.wait(8):
                failures.append("continuation 请求未到达 mock")
                CONT_GATE.set()
            else:
                page.wait_for_timeout(500)
                mid = page.evaluate(
                    """() => {
                      const bs = [...document.querySelectorAll('.chat-ai')];
                      const b = bs[bs.length - 1];
                      window.__r154nodes = b ? [...b.childNodes] : [];
                      return b ? {text: b.innerText, nodes: b.childNodes.length,
                                  busy: b.getAttribute('aria-busy')} : null;
                    }""")
                print("continuation 闸门中：", mid)
                if not mid or PARTIAL not in mid["text"]:
                    failures.append(f"已显 partial 中断后丢失/改变：{mid}")
                if mid and TAIL in mid["text"]:
                    failures.append("continuation 新尾巴在闸门放开前提前上屏")
                if mid and REPEAT + REPEAT in mid["text"]:
                    failures.append("continuation 复读尾部已上屏")
            CONT_GATE.set()

            page.wait_for_function(
                """() => {
                  const bs = [...document.querySelectorAll('.chat-ai')];
                  const b = bs[bs.length - 1];
                  return b && b.innerText.includes('今晚只做完最小的一步') &&
                         !b.getAttribute('aria-busy');
                }""", timeout=15000)
            final = page.evaluate(
                """() => {
                  const bs = [...document.querySelectorAll('.chat-ai')];
                  const b = bs[bs.length - 1];
                  const kept = (window.__r154nodes || []).filter(n => n.parentNode === b).length;
                  return {text: b.innerText, kept,
                          before: (window.__r154nodes || []).length,
                          nodes: b.childNodes.length,
                          html: b.innerHTML};
                }""")
            print("终态：", final)
            if final["text"] != EXPECTED:
                failures.append(f"终稿不等于 partial+tail：{final['text']!r}")
            if REPEAT + REPEAT in final["text"]:
                failures.append("终稿复读 overlap 未去重")
            if final["before"] and final["kept"] != final["before"]:
                failures.append(
                    f"done 推翻了已显 DOM：保留 {final['kept']}/{final['before']}")
            if errors:
                failures.append("浏览器未捕获异常：" + errors[0][:180])
            browser.close()

        scoped_hits = [h for h in HITS
                       if "测试中断续写" in json.dumps(h, ensure_ascii=False)]
        stream_hits = [h for h in scoped_hits if h.get("stream")]
        nonstream_hits = [h for h in scoped_hits if not h.get("stream")]
        cont_hits = [h for h in stream_hits
                     if "刚才的回答在这里中断" in json.dumps(h, ensure_ascii=False)]
        if len(cont_hits) != 1:
            failures.append(f"continuation 请求数异常：{len(cont_hits)}")
        if nonstream_hits:
            failures.append(f"已露 partial 后仍发生 buffered 全量重试：{len(nonstream_hits)}")
        if len(stream_hits) < 2:
            failures.append(f"断流+续写 SSE 请求数异常：{len(stream_hits)}")
    finally:
        srv.terminate()
        try:
            srv.wait(timeout=10)
        except subprocess.TimeoutExpired:
            srv.kill()
        mock.shutdown()

    if failures:
        print("probe_round154_chat_stream_continuation FAIL:")
        for f in failures:
            print(" -", f)
        return 1
    print("probe_round154_chat_stream_continuation PASS: partial 不失、continuation overlap 去重、done append-only、无全量重试")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
