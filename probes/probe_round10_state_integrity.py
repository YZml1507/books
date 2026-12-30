"""probe_round10_state_integrity.py — 第十轮账号边界与异步结果接续回归闸。

用户可见口径：
  1. 同一台设备换账号后，上一任聊天、结果卡、表单原句、内存事实和 histLock 不留痕迹。
  2. 异步 AI 解读到达后会写回结果缓存与本机镜像，刷新/回看仍在。
  3. AI 任务 404/过期不再静默消失；隐藏页补写结果时不跨页乱弹 toast。
  4. 黄历 390×667 下 7 天速览可读可横滑，主题钮不遮分享图。
  5. 游客没有云端拉回可等，生日表单不再无故延迟约 5 秒。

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

APP_PORT_CANDIDATES = list(range(8580, 8600))
AI_TEXT = "这是后来补上的AI解读"


def free_port(p: int) -> bool:
    with socket.socket() as s:
        return s.connect_ex(("127.0.0.1", p)) != 0


def wait_true(page, js: str, timeout_ms: int = 12000) -> bool:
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
        print("probe_round10_state_integrity SKIP-ENV: playwright 未安装")
        return 2
    app_port = next((p for p in APP_PORT_CANDIDATES if free_port(p)), None)
    if app_port is None:
        print("probe_round10_state_integrity SKIP-ENV: 无空闲端口")
        return 2

    env = dict(os.environ)
    env["PYTHONPATH"] = os.pathsep.join([ROOT, os.path.join(ROOT, "src")])
    env["PYTHONIOENCODING"] = "utf-8"
    env["BOOKS_LLM_DISABLE"] = "1"
    # 本探针只验证前端镜像/状态，不需要服务端台账；禁写避免污染共享测试库。
    env["BOOKS_PAIPAN_HISTORY_DISABLE"] = "1"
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
            print("probe_round10_state_integrity SKIP-ENV: 服务未就绪")
            return 2

        with sync_playwright() as pw:
            browser = pw.chromium.launch()
            ctx = browser.new_context(viewport={"width": 390, "height": 667})
            ctx.add_init_script(
                "() => { try { localStorage.setItem('xmguest','1'); } catch(e) {} }")
            page = ctx.new_page()
            errors: list[str] = []
            page.on("pageerror", lambda e: errors.append(str(e)))
            base = f"http://127.0.0.1:{app_port}"
            page.goto(base + "/", wait_until="load")
            page.wait_for_timeout(900)

            # R127：游客没有 xmaccount，dailyAsk 也不再自动占位；
            # 它等用户点封面表达拆礼物意图后才出现。
            daily_state = page.evaluate(
                "() => ({hidden: document.getElementById('dailyAsk').hidden,"
                "acct: localStorage.getItem('xmaccount')})")
            print("游客生日表单：", daily_state)
            if not daily_state["hidden"] or daily_state["acct"] is not None:
                failures.append(f"游客生日表单未按需收起或账号态异常：{daily_state}")

            suffix = str(int(time.time() * 1000))[-8:]
            nick_a = "r10a" + suffix
            nick_b = "r10b" + suffix

            def register(nick: str) -> bool:
                page.evaluate("() => showView('account')")
                page.wait_for_timeout(120)
                if page.evaluate(
                    "() => document.getElementById('acctLogged') && "
                    "!document.getElementById('acctLogged').hidden"):
                    page.click("#acctLogout")
                    page.wait_for_timeout(300)
                page.click("#acctTabReg")
                page.fill("#acctNick", nick)
                page.fill("#acctPass", "abc12345")
                page.fill("#acctY", "1990")
                page.fill("#acctM", "5")
                page.fill("#acctD", "15")
                page.click("#acctGF")
                page.click("#acctGo")
                return wait_true(
                    page,
                    "() => (localStorage.getItem('xmaccount') || '').includes(" +
                    repr(nick) + ")",
                    10000)

            if not register(nick_a):
                failures.append("第十轮探针账号 A 注册失败")
            else:
                # 在 A 名下种下“看得见的私密状态”：DOM、表单、内存与 legacy 锁。
                page.evaluate("""() => {
                  localStorage.setItem('histLock', 'legacy-pin');
                  document.getElementById('chatFlow').innerHTML = '<div>私密聊天内容</div>';
                  const _ce0 = document.querySelector('.chat-empty');
                  if (_ce0) _ce0.innerHTML = '<div>私密聊天偏好</div>';
                  const _sc0 = document.querySelector('.side-chat');
                  const _ir0 = _sc0 && _sc0.querySelector('.chat-input-row');
                  if (_sc0 && _ir0 && !document.querySelector('#chatTools')) {
                    const _t0 = document.createElement('details');
                    _t0.id = 'chatTools';
                    _t0.innerHTML = '<summary>小满记得</summary><div>私密工具记忆</div>';
                    _sc0.insertBefore(_t0, _ir0);
                  }
                  document.getElementById('result').innerHTML = '<div>私密八字内容</div>';
                  document.getElementById('dmResult').innerHTML = '<div>私密梦境内容</div>';
                  document.getElementById('question').value = '私密切问句';
                  document.getElementById('dm_text').value = '私密切梦';
                  LAST_RESULT.bazi = {json:{x:1},question:'私密切问句',body:{},ts:Date.now()};
                  CHAT_LAST_FACTS = ['私密切事实'];
                  AI_PENDING.result = 'task-a';
                }""")
                epoch_before = page.evaluate("() => _OWNER_EPOCH")
                if not register(nick_b):
                    failures.append("第十轮探针账号 B 注册失败")
                page.wait_for_timeout(1000)
                sweep = page.evaluate("""() => ({
                  epoch: _OWNER_EPOCH,
                  histLock: localStorage.getItem('histLock'),
                  chatHtml: document.getElementById('chatFlow').innerHTML,
                  emptyHtml: (document.querySelector('.chat-empty') || {}).innerHTML || '',
                  sideHtml: (document.querySelector('.side-chat') || {}).textContent || '',
                  result: document.getElementById('result').innerText,
                  dm: document.getElementById('dmResult').innerText,
                  q: document.getElementById('question').value,
                  dmt: document.getElementById('dm_text').value,
                  lr: Object.keys(LAST_RESULT).length,
                  facts: CHAT_LAST_FACTS.length,
                  pend: Object.keys(AI_PENDING).length,
                  owner: localStorage.getItem('xmaccount:owner')
                })""")
                print("换号清扫：", sweep)
                if sweep["epoch"] <= epoch_before:
                    failures.append("换号未推进 _OWNER_EPOCH，旧请求晚到仍可复活数据")
                if sweep["histLock"] is not None:
                    failures.append("换号后 histLock legacy PIN 仍残留")
                for bad in ("私密聊天内容", "私密聊天偏好", "私密工具记忆", "私密八字内容", "私密梦境内容"):
                    if bad in (sweep["chatHtml"] + sweep["emptyHtml"] + sweep["sideHtml"] + sweep["result"] + sweep["dm"]):
                        failures.append(f"换号后 DOM 仍暴露：{bad}")
                if sweep["q"] or sweep["dmt"]:
                    failures.append("换号后私密表单原句仍残留")
                if sweep["lr"] or sweep["facts"] or sweep["pend"]:
                    failures.append(
                        f"换号后内存态未清：LAST_RESULT={sweep['lr']} "
                        f"facts={sweep['facts']} pending={sweep['pend']}")
                # 网络层换代契约：请求发出后 owner epoch 一变，晚到响应必须
                # 以 ownerChanged 丢弃，不能继续进入各功能的写档/渲染路径。
                stale_api = page.evaluate("""async () => {
                  const pr = api('/api/health', {silent:true})
                    .then(() => ({thrown: false}))
                    .catch(e => ({thrown: true, owner: !!(e && e.ownerChanged)}));
                  _OWNER_EPOCH++;
                  return await pr;
                }""")
                print("换代请求：", stale_api)
                if not stale_api["thrown"] or not stale_api["owner"]:
                    failures.append(f"owner epoch 未丢弃晚到响应：{stale_api}")

            # 异步 AI 回写：拦截真实八字响应补 task id，再让任务完成。
            ai_call_count = {"n": 0}

            def bazi_route(route):
                resp = route.fetch()
                j = resp.json()
                ai_call_count["n"] += 1
                j["ai_task_id"] = "probe-ai" if ai_call_count["n"] == 1 else "probe-404"
                route.fulfill(response=resp, json=j)

            page.route("**/api/bazi", bazi_route)
            page.route(
                "**/api/ai/probe-ai",
                lambda route: route.fulfill(
                    status=200, content_type="application/json",
                    json={"status": "done", "text": AI_TEXT}))
            page.route(
                "**/api/ai/probe-404",
                lambda route: route.fulfill(
                    status=404, content_type="application/json",
                    json={"detail": "not found"}))

            page.evaluate("() => showView('bazi')")
            page.fill("#year", "1990")
            page.fill("#month", "5")
            page.fill("#day", "15")
            page.select_option("#gender", "女")
            page.click("#submit")
            if not wait_true(page, "() => !!document.querySelector('#result .ai-polish')", 10000):
                failures.append("异步 AI 块未插入八字结果")
            wb = page.evaluate("""() => ({
              ss: (JSON.parse(sessionStorage.getItem('lastResult:bazi') || 'null') || {}).json || {},
              mirrorKeys: Object.keys(localStorage).filter(k => k.indexOf('paipan_mirror_v1') === 0),
              mirrorHit: Object.keys(localStorage).filter(k => k.indexOf('paipan_mirror_v1') === 0)
                .some(k => (localStorage.getItem(k) || '').includes('这是后来补上的AI解读'))
            })""")
            print("AI 回写：", {"ss": bool(wb["ss"].get("ai_polish")), "mirrorHit": wb["mirrorHit"]})
            if wb["ss"].get("ai_polish") != AI_TEXT:
                failures.append("异步 AI 未回写 lastResult/sessionStorage")
            if not wb["mirrorHit"]:
                failures.append("异步 AI 未回写排盘本机镜像")
            else:
                mirror_renders = page.evaluate("""() => {
                  const key = Object.keys(localStorage).find(k => k.indexOf('paipan_mirror_v1') === 0);
                  const m = JSON.parse(localStorage.getItem(key) || 'null');
                  const rec = m && Object.values(m.details || {}).find(x => (x.type || 'bazi') === 'bazi');
                  return !!(rec && buildBaziResult(rec.result).includes('ai-polish'));
                }""")
                if not mirror_renders:
                    failures.append("镜像里的 AI 解读不能随回看重建")

            # 同 viewKey 被新盘接管后，旧任务回包不得借“最新同品类”写入新结果。
            stale_guard = page.evaluate("""() => {
              LAST_RESULT.bazi = {json:{fresh:true},question:'',body:{},ts:Date.now()};
              sessionStorage.setItem('lastResult:bazi', JSON.stringify(LAST_RESULT.bazi));
              _writebackAiPolish('result', '旧串场补文', 'probe-ai');
              return {
                ss: (sessionStorage.getItem('lastResult:bazi') || '').includes('旧串场补文'),
                mirror: Object.keys(localStorage).filter(k => k.indexOf('paipan_mirror_v1') === 0)
                  .some(k => (localStorage.getItem(k) || '').includes('旧串场补文'))
              };
            }""")
            if stale_guard["ss"] or stale_guard["mirror"]:
                failures.append(f"旧 AI 任务串写到新结果：{stale_guard}")

            # 第二次测算返回 404：轮询终态必须在结果旁留轻提示，而不是静默消失。
            page.evaluate("document.getElementById('baziAdvanced').open = true")
            page.fill("#hour", "19")
            page.select_option("#gender", "女")
            page.click("#submit")
            if not wait_true(page, "() => !!document.querySelector('#result .ai-polish-fail')", 10000):
                failures.append("AI 任务 404 后没有轻量失败提示")
            else:
                note = page.evaluate(
                    "() => document.querySelector('#result .ai-polish-fail').textContent")
                print("AI 404 提示：", note)
                if "没能留下来" not in note:
                    failures.append(f"AI 404 提示文案异常：{note}")

            # 隐藏页可以补写结果（回来能看到），但不能跨页弹 toast。
            page.evaluate("""() => {
              document.querySelectorAll('.toast-item').forEach(x => x.remove());
              showView('huangli');
              insertAiPolish('qmResult', '隐藏页补文');
            }""")
            cross = page.evaluate("""() => ({
              toasts: document.querySelectorAll('.toast-item').length,
              has: !!document.querySelector('#qmResult .ai-polish')
            })""")
            print("跨页提示：", cross)
            if cross["toasts"] != 0 or not cross["has"]:
                failures.append(f"隐藏页 AI 补写/toast 边界异常：{cross}")

            # 黄历：7 天速览格子可读、容器可横滑；主题钮不遮分享图。
            page.click('.hl-chip[data-hloffset="0"]')
            if not wait_true(page, "() => document.querySelectorAll('.hl-week-cell').length === 7", 10000):
                failures.append("黄历 7 天速览未生成")
            else:
                page.wait_for_timeout(700)  # themeToggle top 有过渡
                hl = page.evaluate("""() => {
                  const w = document.querySelector('.hl-week');
                  const cells = [...document.querySelectorAll('.hl-week-cell')].map(n => {
                    const x = n.getBoundingClientRect(); return {w: x.width};
                  });
                  // R36 回归校准：首个格子可能是「宜 —」占位，宽度天然只有
                  // 两三字；可读性应看一周内真正宜项的最宽文本，而不是惩罚空占位。
                  const yi = [...document.querySelectorAll('.hl-week-yi')]
                    .sort((a, b) => b.getBoundingClientRect().width - a.getBoundingClientRect().width)[0];
                  const a = document.getElementById('themeToggle').getBoundingClientRect();
                  const sh = document.getElementById('shareHuangli');
                  const s = sh ? sh.getBoundingClientRect() : null;
                  return {
                    wcw: w.clientWidth, wsw: w.scrollWidth,
                    minCell: Math.min(...cells.map(x => x.w)),
                    yiW: yi ? yi.getBoundingClientRect().width : 0,
                    inter: !!(s && !(a.right < s.left || a.left > s.right || a.bottom < s.top || a.top > s.bottom)),
                    share: !!sh
                  };
                }""")
                print("黄历布局：", hl)
                if not hl["share"]:
                    failures.append("黄历分享图按钮未生成")
                if hl["minCell"] < 80 or hl["yiW"] < 65 or hl["wsw"] <= hl["wcw"]:
                    failures.append(f"黄历 7 天速览仍不可读/不可横滑：{hl}")
                if hl["inter"]:
                    failures.append("主题切换钮仍与黄历分享图重叠")

            # 静态钉扎：聊天后台/断网超时分支必须清 pending。
            app_js = open(os.path.join(ROOT, "web", "static", "app.js"), encoding="utf-8").read()
            gate_branch = app_js[app_js.find("function _pollChatReply"):app_js.find("/* R218a-02", app_js.find("function _pollChatReply"))]
            if "后台/断网暂停取数，预算照走" not in gate_branch or "_chatPendingClear(tid);" not in gate_branch.split("后台/断网暂停取数，预算照走", 1)[1].split("api('/api/ai/'", 1)[0]:
                failures.append("_pollChatReply 后台超时分支缺 _chatPendingClear(tid)")

            if errors:
                failures.append("浏览器 JS 错误：" + " | ".join(errors[:3]))
            browser.close()
    finally:
        srv.terminate()
        try:
            srv.wait(timeout=8)
        except Exception:
            srv.kill()

    if failures:
        print("probe_round10_state_integrity FAIL")
        for x in failures:
            print(" -", x)
        return 1
    print("probe_round10_state_integrity PASS")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
