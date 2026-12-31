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
# R154：中断 mock——首轮吐到一半后无 finish/[DONE] 干净 EOF；
# continuation 先复读 prefix 尾部，等探针确认气泡没丢字后再吐新尾巴。
CONT_PARTIAL = "先把这件事拆小一点，"
CONT_REPEAT = "拆小一点，"
CONT_TAIL = "今晚只做完最小的一步。"
CONT_EXPECTED = CONT_PARTIAL + CONT_TAIL
FAIL_PARTIAL = "先别急着一次做完，"
FAIL_EXPECTED = (FAIL_PARTIAL + "……\n\n"
                 "先说到这儿。想听后半段，就回我一句「继续」。")
USER_CONT_TAIL = "今晚先收拾桌面这一小块。"
FRZ_PARTIAL = "先把眼前这一小步走完，"
FRZ_BAD = "这事注定会好起来。"
FRZ_EXPECTED = ("我刚才那段说得不太稳，先不接着说了。"
                "你换个问法，我重新帮你拆。")
_CONT_REACHED = threading.Event()
_CONT_GATE = threading.Event()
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
        if "她这句「继续」" in user_msg and body.get("stream"):
            self.send_response(200)
            self.send_header("content-type", "text/event-stream")
            self.end_headers()
            _chunk = {"choices": [{"delta": {"content": USER_CONT_TAIL},
                                   "finish_reason": "stop"}]}
            self.wfile.write(("data: " + json.dumps(
                _chunk, ensure_ascii=False) + "\n\n").encode())
            self.wfile.write(b"data: [DONE]\n\n")
            self.wfile.flush()
            return
        if "测试续写冻结" in user_msg and body.get("stream"):
            self.send_response(200)
            self.send_header("content-type", "text/event-stream")
            self.end_headers()

            def _frz_piece(txt: str, finish=None):
                _chunk = {"choices": [{"delta": {"content": txt},
                                       "finish_reason": finish}]}
                self.wfile.write(("data: " + json.dumps(
                    _chunk, ensure_ascii=False) + "\n\n").encode())
                self.wfile.flush()

            if "刚才的回答在这里中断" in user_msg:
                # continuation 后半程吐出禁语：前端 publisher 冻结清空后，
                # 传输再断掉。外层绝不能拿最初 partial 做“正常中断收口”。
                _frz_piece(FRZ_BAD)
            else:
                for _p in ("先把眼前", "这一小步走完，"):
                    _frz_piece(_p)
            # 无 finish、无 [DONE]：两段都按断流处理。
            return
        if "测试续写冻结" in user_msg and not body.get("stream"):
            self.send_response(500)
            self.end_headers()
            return
        if "测试中断" in user_msg and body.get("stream"):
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

            if "刚才的回答在这里中断" in user_msg:
                if "测试中断失败" not in user_msg:
                    # 模型常见的复读尾部；逐字分片逼近真实 SSE。
                    # 后端 overlap 去重后只应追加新尾巴，且不能把已吐出的
                    # 复读字再“收回”。
                    for _cpiece in CONT_REPEAT:
                        _piece(_cpiece)
                    _CONT_REACHED.set()
                    _CONT_GATE.wait(4)
                    _piece(CONT_TAIL, "stop")
                    self.wfile.write(b"data: [DONE]\n\n")
                    self.wfile.flush()
                # 失败场景：continuation 零分片 EOF。
            else:
                if "测试中断失败" in user_msg:
                    for _p in ("先别急着", "一次做完，"):
                        _piece(_p)
                else:
                    for _p in ("先把这件事", "拆小一点，"):
                        _piece(_p)
                # 无 finish、无 [DONE] 的干净 EOF：模拟提供方断流。
            return
        if "测试中断失败" in user_msg and not body.get("stream"):
            # continuation 的 buffered 兜底也失败，验证外层保留 partial 收口。
            self.send_response(500)
            self.end_headers()
            return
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
    # 服务器上 web/llm_config.json 存在且优先于离散 env；probe 必须
    # 完全离线/闭环，不能让 continuation 真去打生产 fallback。
    import guji.llm_polish as _lp_probe
    _saved_read_llm_json = _lp_probe._read_llm_json
    _lp_probe._read_llm_json = lambda: {}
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

        # 7) R154：流式吐一半后 EOF——已露 partial 不许被另一段整稿替换；
        # continuation 必须携带已发文本、overlap 去重，且不走同题 buffered 重试。
        _HITS.clear()
        _CONT_REACHED.clear()
        _CONT_GATE.clear()
        r = client.post("/api/chat", json={
            "session_id": "probe-chat-e2e-cont",
            "message": "测试中断续写"})
        if r.status_code == 200 and "chat_task_id" in r.json():
            tid = r.json()["chat_task_id"]
            if not _CONT_REACHED.wait(4):
                fails.append("continuation request not reached")
                _CONT_GATE.set()
            else:
                time.sleep(0.25)
                mid = client.get(f"/api/ai/{tid}").json()
                if (mid.get("text") or "") != CONT_PARTIAL:
                    fails.append(f"visible partial changed mid-stream: {mid.get('text')!r}")
                if CONT_TAIL in (mid.get("text") or ""):
                    fails.append("continuation tail leaked before gate")
                _CONT_GATE.set()
            st = {}
            for _ in range(80):
                time.sleep(0.25)
                st = client.get(f"/api/ai/{tid}").json()
                if st.get("status") in ("done", "failed"):
                    break
            if st.get("status") != "done":
                fails.append(f"continuation poll not done: {st.get('status')}")
            elif st.get("text") != CONT_EXPECTED:
                fails.append(f"continuation reply mismatch: {st.get('text')!r}")
            elif CONT_REPEAT + CONT_REPEAT in st.get("text", ""):
                fails.append("continuation overlap duplicated")
            stream_hits = [h for h in _HITS if h.get("stream")]
            nonstream_hits = [h for h in _HITS if not h.get("stream")]
            cont_hits = [h for h in stream_hits
                         if "刚才的回答在这里中断" in json.dumps(h, ensure_ascii=False)]
            if len(cont_hits) != 1:
                fails.append(f"continuation stream hits: {len(cont_hits)}")
            elif CONT_PARTIAL not in json.dumps(cont_hits[0], ensure_ascii=False):
                fails.append("continuation prompt missing visible partial")
            if nonstream_hits:
                fails.append(f"visible partial triggered full retry: {len(nonstream_hits)}")
            if len(stream_hits) < 2:
                fails.append(f"interrupted+continuation stream hits: {len(stream_hits)}")
            try:
                from guji import llm_polish as _lp_inspect
                _sess_cont = _lp_inspect._chat_sessions.get(
                    "probe-chat-e2e-cont") or {}
                _hist_cont = json.dumps(_sess_cont.get("messages") or [],
                                        ensure_ascii=False)
                if "刚才的回答在这里中断" in _hist_cont:
                    fails.append("synthetic continuation instruction leaked into history")
            except Exception as _ehi:
                fails.append(f"history inspection failed: {type(_ehi).__name__}")
        else:
            fails.append("continuation post failed")

        # 8) R154：continuation 也失败时，不蒸发/不替换已显 partial，
        # 只追加一句诚实的中断收口。
        _HITS.clear()
        r = client.post("/api/chat", json={
            "session_id": "probe-chat-e2e-contfail",
            "message": "测试中断失败"})
        if r.status_code == 200 and "chat_task_id" in r.json():
            tid = r.json()["chat_task_id"]
            st = {}
            for _ in range(80):
                time.sleep(0.25)
                st = client.get(f"/api/ai/{tid}").json()
                if st.get("status") in ("done", "failed"):
                    break
            if st.get("status") != "done":
                fails.append(f"failed-continuation poll not done: {st.get('status')}")
            elif st.get("text") != FAIL_EXPECTED:
                fails.append(f"failed-continuation reply mismatch: {st.get('text')!r}")
            scoped = [h for h in _HITS
                      if "测试中断失败" in json.dumps(h, ensure_ascii=False)]
            original_retry = [h for h in scoped if not h.get("stream")
                              and "刚才的回答在这里中断" not in json.dumps(h, ensure_ascii=False)]
            if original_retry:
                fails.append("failed continuation fell back to original full retry")
            # 用户照提示回「继续」时，后端必须把原问题+已发末尾重新
            # 交给模型；这句提示不能是空头支票。
            _hit_n_before = len(_HITS)
            r2 = client.post("/api/chat", json={
                "session_id": "probe-chat-e2e-contfail",
                "message": "继续"})
            if r2.status_code == 200 and "chat_task_id" in r2.json():
                tid2 = r2.json()["chat_task_id"]
                st2 = {}
                for _ in range(80):
                    time.sleep(0.25)
                    st2 = client.get(f"/api/ai/{tid2}").json()
                    if st2.get("status") in ("done", "failed"):
                        break
                if st2.get("status") != "done":
                    fails.append(f"user continuation poll not done: {st2.get('status')}")
                elif st2.get("text") != USER_CONT_TAIL:
                    fails.append(f"user continuation reply mismatch: {st2.get('text')!r}")
                newhits = _HITS[_hit_n_before:]
                payload2 = json.dumps(newhits[-1] if newhits else {},
                                      ensure_ascii=False)
                if "她这句「继续」" not in payload2:
                    fails.append("user continuation hint missing")
                if FAIL_PARTIAL not in payload2 or "测试中断失败" not in payload2:
                    fails.append("user continuation missing original partial/question")
                try:
                    from guji import llm_polish as _lp_inspect2
                    _sess_uc = _lp_inspect2._chat_sessions.get(
                        "probe-chat-e2e-contfail") or {}
                    _hist_uc = json.dumps(_sess_uc.get("messages") or [],
                                          ensure_ascii=False)
                    if "她这句「继续」" in _hist_uc:
                        fails.append("user continuation instruction leaked into history")
                except Exception as _ehi2:
                    fails.append(f"user history inspection failed: {type(_ehi2).__name__}")
            else:
                fails.append("user continuation post failed")
        else:
            fails.append("failed-continuation post failed")

        # 8b) R154 安全边界：continuation 后半程触发冻结再断流时，
        # 被撤下的 partial 不能借“保留已读内容”重新上屏。
        r = client.post("/api/chat", json={
            "session_id": "probe-chat-e2e-contfreeze",
            "message": "测试续写冻结"})
        if r.status_code == 200 and "chat_task_id" in r.json():
            tidf = r.json()["chat_task_id"]
            stf = {}
            for _ in range(80):
                time.sleep(0.25)
                stf = client.get(f"/api/ai/{tidf}").json()
                if stf.get("status") in ("done", "failed"):
                    break
            if stf.get("status") != "done":
                fails.append(f"continuation-freeze poll not done: {stf.get('status')}")
            elif stf.get("text") != FRZ_EXPECTED:
                fails.append(f"continuation-freeze reply mismatch: {stf.get('text')!r}")
            if FRZ_PARTIAL in str(stf.get("text") or ""):
                fails.append("frozen partial resurfaced as normal interruption")
        else:
            fails.append("continuation-freeze post failed")

        # 9) 危机短路：罐头任务、mock 零命中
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
        _lp_probe._read_llm_json = _saved_read_llm_json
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
    print("PASS probe_chat_e2e  9/9 (task->poll->done / 三层注入+facts透传 / R141呼语净化 / R149c黄历纠偏 / R150a假抽纠偏 / R154自动续写+失败收口+用户继续+冻结边界 / 危机罐头零LLM)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
