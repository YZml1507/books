import gzip
import os
import sys
import time
import urllib.request

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
for _p in (ROOT, os.path.join(ROOT, "src")):
    if _p not in sys.path:
        sys.path.insert(0, _p)
from probes.probe_round126_progressive_account import start_server
from playwright.sync_api import sync_playwright

srv, BASE = start_server()
failures = []

idx = open(os.path.join(ROOT, "web", "static", "index.html"), encoding="utf-8").read()
app = open(os.path.join(ROOT, "web", "static", "app.js"), encoding="utf-8").read()
chunk_path = os.path.join(ROOT, "web", "static", "app_account.js")
chunk = open(chunk_path, encoding="utf-8").read() if os.path.exists(chunk_path) else ""
sw = open(os.path.join(ROOT, "web", "static", "sw.js"), encoding="utf-8").read()

static = {
    "chunkFile": bool(chunk),
    "loader": "function _loadAccountJs()" in app and "/static/app_account.js" in app,
    "entryLoad": "_ensureAccountChunk(viewId, true)" in app,
    "warmGate": "function warmAccountChunk()" in app and "load+8s" in app,
    "syncBridge": "xmaccount:pending" in app and "window.__acctDirtyPush = function ()" in app,
    "splitAccount": "document.getElementById('acctRegister')" not in app,
    "splitHistory": "async function loadPaipanHistory" not in app,
    "chunkAccount": "document.getElementById('acctRegister')" in chunk,
    "chunkHistory": "async function loadPaipanHistory" in chunk,
    "noDirectTag": "/static/app_account.js" not in idx,
    "swShell": "'/static/app_account.js'" in sw,
}
print("static", static)
for key, ok in static.items():
    if not ok:
        failures.append(f"R199静态钉扎缺失：{key}")

try:
    req = urllib.request.Request(
        BASE + "/static/app_account.js?v=r199",
        headers={"Accept-Encoding": "gzip"})
    resp = urllib.request.urlopen(req, timeout=10)
    wire = resp.read()
    raw = gzip.decompress(wire) if resp.headers.get("content-encoding") == "gzip" else wire
    serving = {
        "status": resp.status,
        "encoding": resp.headers.get("content-encoding"),
        "wire": len(wire),
        "raw": len(raw),
        "cache": resp.headers.get("cache-control"),
    }
    print("serving", serving)
    if serving["status"] != 200 or serving["encoding"] != "gzip":
        failures.append(f"app_account.js 未按压缩 JS 服务：{serving}")
    if serving["wire"] > 32000 or serving["raw"] > 90000:
        failures.append(f"app_account.js 未被服务端压缩：{serving}")
    if "immutable" not in (serving["cache"] or ""):
        failures.append(f"app_account.js 版本化 URL 未 immutable：{serving}")

    def conn_override(save=False, effective="4g", downlink=9.0, rtt=20):
        return """
          Object.defineProperty(navigator, 'connection', {
            configurable: true,
            value: { effectiveType: '%s', downlink: %s, rtt: %s, saveData: %s }
          });
        """ % (effective, downlink, rtt, "true" if save else "false")

    def chunk_state(page):
        return page.evaluate("""() => {
          const rs = performance.getEntriesByType('resource');
          const hl = document.getElementById('historyList');
          return {
            acctChunk: rs.some(r => r.name.includes('app_account.js')),
            acctReady: !!window.__acctReady,
            memLen: (document.getElementById('memBody') || {innerHTML:''}).innerHTML.length,
            acctStatus: (document.getElementById('acctStatus') || {textContent:''}).textContent,
            historyLen: hl ? hl.innerHTML.length : -1,
            historyText: hl ? hl.innerText : '',
            ox: document.documentElement.scrollWidth - innerWidth,
          };
        }""")

    def wait_for(page, pred, timeout=8000, label="condition"):
        deadline = time.time() + timeout / 1000
        while time.time() < deadline:
            if page.evaluate(pred):
                return True
            page.wait_for_timeout(100)
        failures.append(f"等待超时：{label}")
        return False

    with sync_playwright() as p:
        browser = p.chromium.launch(headless=True)

        def open_page(label, init=None, path=""):
            ctx = browser.new_context(
                viewport={"width": 390, "height": 700}, service_workers="block",
                locale="zh-CN", timezone_id="Asia/Shanghai")
            if init:
                ctx.add_init_script(init)
            page = ctx.new_page()
            errors = []
            page.on("pageerror", lambda e: errors.append(str(e)))
            page.goto(f"{BASE}{path}{'&' if path else '?'}r199={label}",
                      wait_until="load", timeout=30000)
            return ctx, page, errors

        # 正常网络首屏互动窗口不付账号/历史 chunk；互动窗口后空闲恢复
        # 云同步与账号能力。
        ctx, page, errors = open_page("first")
        page.wait_for_timeout(1400)
        early = chunk_state(page)
        print("first-early", early)
        if errors:
            failures.append(f"首屏 JS错误：{errors[:2]}")
        if early["acctChunk"] or early["acctReady"]:
            failures.append(f"首屏过早下载/执行账号 chunk：{early}")
        # load+8s 后再给 requestIdleCallback 2.5s 上限余量。
        page.wait_for_timeout(11200)
        idle = chunk_state(page)
        print("first-idle", idle)
        if errors:
            failures.append(f"空闲后 JS错误：{errors[:2]}")
        if not idle["acctChunk"] or not idle["acctReady"]:
            failures.append(f"正常网络空闲账号 chunk 未恢复：{idle}")
        if idle["ox"] != 0:
            failures.append(f"首屏横向溢出：{idle['ox']}")
        ctx.close()

        # 省流量永不自动拉，但用户真进「我的」必须立即可用：表单事件、
        # 记忆卡和注册链路都由 chunk 绑定。
        save_init = conn_override(save=True, effective="4g", downlink=9.0, rtt=20)
        ctx, page, errors = open_page("save-account", save_init)
        page.wait_for_timeout(1400)
        save_early = chunk_state(page)
        print("save-early", save_early)
        if save_early["acctChunk"] or save_early["acctReady"]:
            failures.append(f"saveData 首屏仍自动下载账号 chunk：{save_early}")
        page.evaluate("() => showView('account')")
        wait_for(page, "() => !!window.__acctReady", 8000, "saveData进账号加载chunk")
        acct_st = chunk_state(page)
        print("save-account", acct_st)
        if errors:
            failures.append(f"账号页 JS错误：{errors[:2]}")
        if not acct_st["acctChunk"] or not acct_st["acctReady"] or acct_st["memLen"] < 100:
            failures.append(f"账号 chunk 加载/记忆卡渲染失败：{acct_st}")
        nick = "r199" + str(int(time.time()))
        page.click("#acctTabReg")
        page.fill("#acctNick", nick)
        page.fill("#acctPass", "123456")
        page.click("#acctGo")
        wait_for(page, "() => !!localStorage.getItem('xmaccount')", 8000, "注册落登录态")
        reg_st = page.evaluate("""() => ({
          creds: !!localStorage.getItem('xmaccount'),
          status: document.getElementById('acctStatus').textContent,
          formHidden: document.getElementById('acctForm').hidden,
          loggedHidden: document.getElementById('acctLogged').hidden,
        })""")
        print("register", reg_st)
        if not reg_st["creds"] or reg_st["status"] != "已登录" or not reg_st["formHidden"] or reg_st["loggedHidden"]:
            failures.append(f"账号注册链路回归：{reg_st}")

        # 同一已登录设备新开页：saveData 下 chunk 不自动来；但若用户在
        # chunk 恢复前改了档案，轻量桥必须写 pending 并拉起账号模块，
        # 同步意图不得蒸发。
        page2 = ctx.new_page()
        errors2 = []
        page2.on("pageerror", lambda e: errors2.append(str(e)))
        page2.goto(f"{BASE}?r199=sync-bridge", wait_until="load", timeout=30000)
        page2.wait_for_timeout(1200)
        bridge_pre = chunk_state(page2)
        page2.evaluate("() => _meSave('me', { n: '桥' })")
        bridge_pending = page2.evaluate(
            "() => localStorage.getItem('xmaccount:pending')")
        wait_for(page2, "() => !!window.__acctReady", 8000, "档案早写拉起账号chunk")
        bridge_post = chunk_state(page2)
        print("sync-bridge", {"pre": bridge_pre, "pending": bridge_pending,
                              "post": {k: bridge_post[k] for k in ("acctChunk", "acctReady")}})
        if errors2:
            failures.append(f"同步桥 JS错误：{errors2[:2]}")
        if bridge_pre["acctChunk"] or bridge_pre["acctReady"]:
            failures.append(f"同步桥前提不成立（chunk已自动来）：{bridge_pre}")
        if bridge_pending != "1" or not bridge_post["acctChunk"] or not bridge_post["acctReady"]:
            failures.append(f"档案早写同步桥失败：pending={bridge_pending}, post={bridge_post}")
        page2.close()
        ctx.close()

        # 深链/F5 到排盘历史：即使省流量，用户明确 intent 也要立即按需
        # 加载，并完成空态/列表渲染，不能停在骨架或“在路上”。
        ctx, page, errors = open_page("deep-history", save_init, "?view=history")
        wait_for(page, "() => !!window.__acctReady", 8000, "深链历史加载chunk")
        wait_for(
            page,
            "() => (document.getElementById('historyList')||{innerText:''}).innerText.length > 20 || "
            "(document.getElementById('historyList')||{innerText:''}).innerText.includes('加载失败')",
            10000,
            "深链历史完成渲染")
        hist = chunk_state(page)
        print("deep-history", hist)
        if errors:
            failures.append(f"深链历史 JS错误：{errors[:2]}")
        if not hist["acctChunk"] or not hist["acctReady"]:
            failures.append(f"深链历史未加载账号 chunk：{hist}")
        if "加载失败" in hist["historyText"] or "在路上了" in hist["historyText"]:
            failures.append(f"深链历史卡在异常/加载态：{hist}")
        if not ("占卜记录" in hist["historyText"] or "回看" in hist["historyText"] or len(hist["historyText"]) > 20):
            failures.append(f"深链历史没有完成可见内容：{hist}")
        ctx.close()

        browser.close()
finally:
    try:
        srv.terminate()
    except Exception:
        pass

if failures:
    print("FAIL")
    for f in failures:
        print("-", f)
    raise SystemExit(1)
print("probe_round199_account_lazy_chunk PASS")
