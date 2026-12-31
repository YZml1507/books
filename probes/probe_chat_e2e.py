#!/usr/bin/env python3
"""probe_chat_e2e — chat ENABLED 全链常驻闸（TestClient + 进程内 mock LLM）。

R2570：/api/chat→/api/ai/{tid} 的 happy path 此前只有手工 mock
验证（R2569），CI 零覆盖——check_async_ai 只管 DISABLE 降级面。
进程内 HTTPServer 当 OpenAI 兼容端点，断言：

1. POST /api/chat 返回 chat_task_id，轮询 /api/ai/{tid} 到 done。
2. 回复经后端 sanitize——配对 ** 记号剥掉（闲聊人设纯文本口径）。
3. mock 请求体含三层注入：人设 system + verdict_facts「黄历判定」
   + 用户消息；客户端 facts 透传在位。
4. R149c：SSE 分片一旦构成黄历空栏反述即冻结清空，成稿前按权威
   黄历行纠偏重试；纠偏稿不再说反才允许上屏。
5. R150a：SSE 分片一旦假编塔罗牌面即冻结，成稿前纠偏成只指路。
6. 危机短路：罐头任务 done 文案，mock 零命中（不烧 LLM）。

用法：python3 probes/probe_chat_e2e.py（离线可跑，零外部服务）。
"""
import json
import os
import sys
import threading
import time
from http.server import BaseHTTPRequestHandler, HTTPServer

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
for p in (ROOT, os.path.join(ROOT, "src")):
    if p not in sys.path:
        sys.path.insert(0, p)

MOCK_REPLY = "宝，这是**模拟**回复。\n不配对的 ** 会留给前端兜底。"
# R141：问候场景故意让 mock 犯人称混淆，验证后端输出净化不会
# 让「嗨呀，小满。」原样落屏。
VOCATIVE_MOCK_REPLY = "嗨呀，小满。今天想聊点什么？"
VOCATIVE_EXPECTED = "嗨呀。今天想聊点什么？"
# R149c：今日运势 mock 先故意犯黄历空栏反述，第二轮再改正。
CONTRA_BAD_REPLY = "黄历上宜忌都空着。"
CONTRA_GOOD_REPLY = "今天宜栏没列出特别适合的事，忌动土、嫁娶这几件先缓一缓。"
# R150a：塔罗 mock 先故意假抽，第二轮只指路不报牌。
TAROT_BAD_REPLY = "今天这张是正位的战车，挺适合往前冲。"
TAROT_GOOD_REPLY = "宝，去塔罗页亲手抽一张，抽完回来我陪你看。"
_CONTRA_STATE = {"n": 0}
_CONTRA_REACHED = threading.Event()
_CONTRA_GATE = threading.Event()
# 后端 sanitize 剥配对 ** 记号、孤儿 ** 原样透传（前端 renderRichText 兜底）
EXPECTED = "宝，这是模拟回复。\n不配对的 ** 会留给前端兜底。"
_HITS: list[dict] = []


class _MockLLM(BaseHTTPRequestHandler):
    def do_POST(self):
        n = int(self.headers.get("content-length", 0))
        body = json.loads(self.rfile.read(n) or b"{}")
        _HITS.append(body)
        user_msg = ""
        for _m in reversed(body.get("messages") or []):
            if _m.get("role") == "user":
                user_msg = str(_m.get("content") or "")
                break
        if (("今天运势怎么样" in user_msg or "我想抽塔罗" in user_msg)
                and body.get("stream")):
            # 生产形 SSE：先分片吐出明确错误，在闸门后故意停住；
            # 测试侧此时轮询，验证坏分片不会留在用户可见 text 里。
            self.send_response(200)
            self.send_header("content-type", "text/event-stream")
            self.send_header("cache-control", "no-cache")
            self.end_headers()

            def _piece(txt: str, finish=None):
                _chunk = {"choices": [{"delta": {"content": txt},
                                       "finish_reason": finish}]}
                self.wfile.write(("data: " + json.dumps(
                    _chunk, ensure_ascii=False) + "\n\n").encode())
                self.wfile.flush()

            if "我想抽塔罗" in user_msg:
                for _p in ("今天这张是", "正位的战车", "。"):
                    _piece(_p)
                _piece("挺适合往前冲。", "stop")
            else:
                for _p in ("黄历上", "宜忌都", "空着。"):
                    _piece(_p)
                _CONTRA_REACHED.set()
                _CONTRA_GATE.wait(4)
                _piece("，后面这些字也不该挽回了。", "stop")
            self.wfile.write(b"data: [DONE]\n\n")
            self.wfile.flush()
            return
        if "我想抽塔罗" in user_msg:
            reply = TAROT_GOOD_REPLY
        elif "今天运势怎么样" in user_msg:
            # 流式首稿已经犯错；纠偏非流式重试必须直接给准确稿。
            _CONTRA_STATE["n"] += 1
            reply = CONTRA_GOOD_REPLY
        else:
            reply = (VOCATIVE_MOCK_REPLY if "你好，小满" in user_msg
                     else MOCK_REPLY)
        self.send_response(200)
        self.send_header("content-type", "application/json")
        self.end_headers()
        self.wfile.write(json.dumps(
            {"choices": [{"message": {"content": reply}}]}
        ).encode())

    def log_message(self, *a):   # 静默
        pass


def main() -> int:
    srv = HTTPServer(("127.0.0.1", 0), _MockLLM)
    port = srv.server_address[1]
    threading.Thread(target=srv.serve_forever, daemon=True).start()

    saved = {k: os.environ.get(k) for k in (
        "BOOKS_LLM_API_KEY", "BOOKS_LLM_BASE_URL",
        "BOOKS_LLM_MODEL", "BOOKS_LLM_DISABLE")}
    os.environ["BOOKS_LLM_API_KEY"] = "probe-mock"
    os.environ["BOOKS_LLM_BASE_URL"] = f"http://127.0.0.1:{port}/v1"
    os.environ["BOOKS_LLM_MODEL"] = "probe-mock"
    os.environ.pop("BOOKS_LLM_DISABLE", None)

    fails = []
    try:
        from fastapi.testclient import TestClient
        from web.app import app
        client = TestClient(app)

        # 1) happy path：黄历类问题触发 verdict_facts 注入
        r = client.post("/api/chat", json={
            "session_id": "probe-chat-e2e",
            "message": "明天适合出行吗",
            "client_date": "2026-09-27"})
        if r.status_code != 200 or "chat_task_id" not in r.json():
            fails.append(f"chat post: {r.status_code} {r.text[:80]}")
        else:
            tid = r.json()["chat_task_id"]
            st = {}
            for _ in range(60):
                time.sleep(0.25)
                st = client.get(f"/api/ai/{tid}").json()
                if st.get("status") in ("done", "failed"):
                    break
            if st.get("status") != "done":
                fails.append(f"poll not done: {st.get('status')}")
            elif st.get("text") != EXPECTED:
                fails.append(f"reply mismatch: {st.get('text')!r}")

        # 2) 三层注入 + facts 透传
        hits = list(_HITS)
        if not hits:
            fails.append("mock llm zero hits")
        else:
            body = hits[-1]
            payload = json.dumps(body, ensure_ascii=False)
            if "小满" not in payload:
                fails.append("persona system prompt missing")
            if "黄历判定" not in payload:
                fails.append("verdict_facts 黄历判定 missing")
            if "明天适合出行吗" not in payload:
                fails.append("user message missing")

        # 3) facts 透传
        _HITS.clear()
        r = client.post("/api/chat", json={
            "session_id": "probe-chat-e2e",
            "message": "帮我看看",
            "facts": ["探针事实：日主乙"]})
        if r.status_code == 200 and "chat_task_id" in r.json():
            tid = r.json()["chat_task_id"]
            for _ in range(60):
                time.sleep(0.25)
                st = client.get(f"/api/ai/{tid}").json()
                if st.get("status") in ("done", "failed"):
                    break
            if _HITS and "探针事实：日主乙" not in json.dumps(
                    _HITS[-1], ensure_ascii=False):
                fails.append("client facts passthrough missing")
        else:
            fails.append("facts post failed")

        # 4) R141：问候呼语净化——mock 故意回「嗨呀，小满。」，
        # done 文本必须改成「嗨呀。」；自称边界也须进 system prompt。
        _HITS.clear()
        r = client.post("/api/chat", json={
            "session_id": "probe-chat-e2e-vocative",
            "message": "你好，小满"})
        if r.status_code == 200 and "chat_task_id" in r.json():
            tid = r.json()["chat_task_id"]
            st = {}
            for _ in range(60):
                time.sleep(0.25)
                st = client.get(f"/api/ai/{tid}").json()
                if st.get("status") in ("done", "failed"):
                    break
            if st.get("status") != "done":
                fails.append(f"vocative poll not done: {st.get('status')}")
            elif st.get("text") != VOCATIVE_EXPECTED:
                fails.append(f"vocative reply mismatch: {st.get('text')!r}")
            if _HITS:
                payload = json.dumps(_HITS[-1], ensure_ascii=False)
                if "绝不能拿来称呼对方" not in payload:
                    fails.append("persona vocative boundary missing")
        else:
            fails.append("vocative post failed")

        # 5) R149c：黄历空栏反述纠偏——首轮 mock 故意说
        # 「宜忌都空着」，后端必须带权威事实纠偏重试，最终 good 上屏。
        _HITS.clear()
        _CONTRA_STATE["n"] = 0
        _CONTRA_REACHED.clear()
        _CONTRA_GATE.clear()
        r = client.post("/api/chat", json={
            "session_id": "probe-chat-e2e-contra",
            "message": "今天运势怎么样",
            "client_date": "2026-12-31"})
        if r.status_code == 200 and "chat_task_id" in r.json():
            tid = r.json()["chat_task_id"]
            if not _CONTRA_REACHED.wait(3):
                fails.append("huangli contra stream not reached")
            else:
                time.sleep(0.3)
                mid = client.get(f"/api/ai/{tid}").json()
                if "宜忌都空" in (mid.get("text") or ""):
                    fails.append("huangli contra bad stream stayed visible")
            _CONTRA_GATE.set()
            st = {}
            for _ in range(80):
                time.sleep(0.25)
                st = client.get(f"/api/ai/{tid}").json()
                if st.get("status") in ("done", "failed"):
                    break
            if st.get("status") != "done":
                fails.append(f"huangli contra poll not done: {st.get('status')}")
            elif st.get("text") != CONTRA_GOOD_REPLY:
                fails.append(f"huangli contra reply mismatch: {st.get('text')!r}")
            nonstream = [h for h in _HITS if not h.get("stream")]
            if len(nonstream) != 1:
                fails.append(f"huangli contra nonstream hits: {len(nonstream)}")
            elif "把黄历宜忌说空了" not in json.dumps(
                    nonstream[-1], ensure_ascii=False):
                fails.append("huangli contra correction prompt missing")
        else:
            fails.append("huangli contra post failed")

        # 6) R150a：假抽牌纠偏——SSE 首稿编「正位的战车」，
        # 后端必须纠偏重试，最终只指路不报牌。
        _HITS.clear()
        r = client.post("/api/chat", json={
            "session_id": "probe-chat-e2e-tarotfake",
            "message": "我想抽塔罗"})
        if r.status_code == 200 and "chat_task_id" in r.json():
            tid = r.json()["chat_task_id"]
            st = {}
            for _ in range(80):
                time.sleep(0.25)
                st = client.get(f"/api/ai/{tid}").json()
                if st.get("status") in ("done", "failed"):
                    break
            if st.get("status") != "done":
                fails.append(f"tarot fake poll not done: {st.get('status')}")
            elif st.get("text") != TAROT_GOOD_REPLY:
                fails.append(f"tarot fake reply mismatch: {st.get('text')!r}")
            if "战车" in (st.get("text") or ""):
                fails.append("tarot fake card stayed visible")
            nonstream = [h for h in _HITS if not h.get("stream")]
            if len(nonstream) != 1:
                fails.append(f"tarot fake nonstream hits: {len(nonstream)}")
            elif "编了结果" not in json.dumps(
                    nonstream[-1], ensure_ascii=False):
                fails.append("tarot fake correction prompt missing")
        else:
            fails.append("tarot fake post failed")

        # 7) 危机短路：罐头任务、mock 零命中
        _HITS.clear()
        r = client.post("/api/chat", json={
            "session_id": "probe-chat-e2e",
            "message": "不想活了"})
        if r.status_code == 200 and "chat_task_id" in r.json():
            st = client.get(f"/api/ai/{r.json()['chat_task_id']}").json()
            if st.get("status") != "done" or not st.get("text"):
                fails.append(f"crisis canned task: {st.get('status')}")
            if _HITS:
                fails.append("crisis path hit mock llm (should not burn)")
        else:
            fails.append("crisis post missing task")
    finally:
        for k, v in saved.items():
            if v is None:
                os.environ.pop(k, None)
            else:
                os.environ[k] = v
        srv.shutdown()

    if fails:
        for f in fails:
            print("FAIL", f)
        return 1
    print("PASS probe_chat_e2e  7/7 (task->poll->done / 三层注入+facts透传 / R141呼语净化 / R149c黄历纠偏 / R150a假抽纠偏 / 危机罐头零LLM)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
