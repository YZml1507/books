"""probe_round4_continuity.py — 第四轮连续性回归闸。

用户可见口径：
  1. 云端自动拉回后页面不整页 reload，主题/档案在原地更新。
  2. 聊天、塔罗、解梦、黄历问一嘴的未发送输入刷新后恢复。
  3. 聊天发送后草稿立即清除；未发送草稿不进云备份。
  4. 二访首页紧凑、退出不重锁、同步冲突有可达出口。

退出码：0 全绿；1 有回归；2 环境不可用。
"""
from __future__ import annotations

import http.client
import json
import os
import socket
import subprocess
import sys
import time
import urllib.request
from datetime import datetime, timezone

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
for _p in (ROOT, os.path.join(ROOT, "src")):
    if _p not in sys.path:
        sys.path.insert(0, _p)
try:
    sys.stdout.reconfigure(encoding="utf-8")
except Exception:
    pass

PORT_CANDIDATES = list(range(8380, 8400))


def free_port(p: int) -> bool:
    with socket.socket() as s:
        return s.connect_ex(("127.0.0.1", p)) != 0


def post_json(base: str, path: str, obj: dict) -> dict:
    req = urllib.request.Request(
        base + path, data=json.dumps(obj).encode(),
        headers={"Content-Type": "application/json"})
    return json.loads(urllib.request.urlopen(req, timeout=10).read())


def open_chat(page) -> None:
    """按当前导航体系点真实可见聊天入口。"""
    if page.locator('[data-bnav="chat"]').is_visible():
        page.click('[data-bnav="chat"]')
    elif page.locator("#recentToggle").is_visible():
        page.click("#recentToggle")
    else:
        page.evaluate("() => showView('home')")
        page.wait_for_timeout(200)
        page.click(".func-chat")


def main() -> int:
    try:
        from playwright.sync_api import sync_playwright
    except ImportError:
        print("probe_round4_continuity SKIP-ENV: playwright 未安装")
        return 2
    port = next((p for p in PORT_CANDIDATES if free_port(p)), None)
    if port is None:
        print("probe_round4_continuity SKIP-ENV: 无空闲端口")
        return 2

    env = dict(os.environ)
    env["PYTHONPATH"] = os.pathsep.join([ROOT, os.path.join(ROOT, "src")])
    env["PYTHONIOENCODING"] = "utf-8"
    env["BOOKS_LLM_DISABLE"] = "1"
    srv = subprocess.Popen(
        [sys.executable, "-m", "uvicorn", "web.app:app",
         "--host", "127.0.0.1", "--port", str(port),
         "--log-level", "warning"],
        cwd=ROOT, env=env, stdout=subprocess.DEVNULL,
        stderr=subprocess.STDOUT)
    base = f"http://127.0.0.1:{port}"
    failures: list[str] = []
    try:
        deadline = time.time() + 90
        while time.time() < deadline:
            try:
                c = http.client.HTTPConnection("127.0.0.1", port, timeout=3)
                c.request("GET", "/api/health")
                if c.getresponse().status == 200:
                    break
            except Exception:
                time.sleep(0.5)
        else:
            print("probe_round4_continuity SKIP-ENV: 服务未就绪")
            return 2

        nick = "r4probe" + str(int(time.time()))[-7:]
        reg = post_json(base, "/api/account/register",
                        {"nickname": nick, "passcode": "246810"})
        if not reg.get("ok"):
            print("probe_round4_continuity SKIP-ENV: 注册探针账号失败")
            return 2
        payload = json.dumps({
            "app": "小满的解忧铺", "kind": "backup", "version": 1,
            "exported_at": datetime.now(timezone.utc).isoformat(),
            "browser": {
                "uiTheme": "dark",
                "me": json.dumps({
                    "n": "云端小鱼", "y": 2001, "m": 2, "d": 3,
                    "h": 9, "g": "f"}, ensure_ascii=False),
            },
            "records": [], "threads": [], "favorites": [],
        }, ensure_ascii=False)
        pushed = post_json(base, "/api/account/backup/push", {
            "nickname": nick, "passcode": "246810",
            "payload": payload, "base_updated_at": None})
        if not pushed.get("ok"):
            print("probe_round4_continuity SKIP-ENV: 云端种子备份失败")
            return 2

        with sync_playwright() as pw:
            browser = pw.chromium.launch()
            ctx = browser.new_context(viewport={"width": 390, "height": 844})
            ctx.add_init_script(
                """() => {
                  try {
                    localStorage.setItem('r4NavCount',
                      String((+localStorage.getItem('r4NavCount') || 0) + 1));
                  } catch (e) {}
                }""")
            page = ctx.new_page()
            errors: list[str] = []
            page.on("pageerror", lambda e: errors.append(str(e)))
            page.goto(base + "/", wait_until="load")
            page.evaluate(
                """([n]) => {
                  localStorage.setItem('xmaccount',
                    JSON.stringify({n, p: '246810'}));
                  localStorage.setItem('xmaccount:cloudts',
                    '2000-01-01T00:00:00+00:00');
                }""", [nick])
            page.reload(wait_until="load")
            page.evaluate("() => localStorage.setItem('r4NavCount', '0')")
            page.wait_for_timeout(6000)
            state = page.evaluate(
                """() => ({
                  theme: document.documentElement.getAttribute('data-theme'),
                  me: localStorage.getItem('me') || '',
                  nav: +(localStorage.getItem('r4NavCount') || 0),
                  cloudts: localStorage.getItem('xmaccount:cloudts') || ''
                })""")
            print(f"云端拉回：theme={state['theme']} nav={state['nav']} "
                  f"me={state['me']!r}")
            if state["theme"] != "dark":
                failures.append("云端主题没有就地生效")
            if '"y": 2001' not in state["me"] and '"y":2001' not in state["me"]:
                failures.append("云端档案没有就地生效")
            if state["nav"] != 0:
                failures.append(f"云端拉回触发了整页 reload：nav={state['nav']}")
            if state["cloudts"] != pushed.get("updated_at"):
                failures.append("云端版本基线未随拉回前移")

            # 未发送草稿：聊天先开栏再输入；静态/动态输入都覆盖。
            if not page.locator("#recentSidebar.open").count():
                open_chat(page)
                page.wait_for_timeout(400)
            page.fill("#chatInput", "这句还没发出去")
            # 侧栏开着时后台视图被盖住；真实用户也会先收起再写表单。
            if page.locator("#recentSidebar.open").count():
                page.click("#recentClose")
                page.wait_for_timeout(300)
            page.evaluate("() => showView('tarot')")
            page.fill("#tr_question", "这段感情怎么走")
            page.evaluate("() => showView('dream')")
            page.fill("#dm_text", "梦见回到考场")
            page.evaluate("() => showView('huangli')")
            page.wait_for_selector("#hlAskInput", timeout=15000)
            page.fill("#hlAskInput", "明天适合面试吗")
            before_reload = page.evaluate(
                """() => Object.keys(localStorage)
                  .filter(k => k.startsWith('draft:')).sort()""")
            print("草稿键：", ",".join(before_reload))
            for key in ("draft:chatInput", "draft:tr_question",
                        "draft:dm_text", "draft:hlAskInput"):
                if key not in before_reload:
                    failures.append(f"未发送输入未落草稿：{key}")

            page.reload(wait_until="load")
            page.wait_for_selector("#hlAskInput", timeout=15000)
            restored = page.evaluate(
                """() => ({
                  chat: document.querySelector('#chatInput').value,
                  tr: document.querySelector('#tr_question').value,
                  dm: document.querySelector('#dm_text').value,
                  hl: document.querySelector('#hlAskInput').value
                })""")
            print(f"草稿恢复：{restored}")
            if restored["chat"] != "这句还没发出去":
                failures.append("聊天草稿刷新后未恢复")
            if restored["tr"] != "这段感情怎么走":
                failures.append("塔罗提问草稿刷新后未恢复")
            if restored["dm"] != "梦见回到考场":
                failures.append("梦境草稿刷新后未恢复")
            if restored["hl"] != "明天适合面试吗":
                failures.append("黄历问一嘴草稿刷新后未恢复")

            # 未发送草稿只留本机：手动推一份云备份，回读 payload 不得含 draft:。
            page.evaluate(
                """async () => {
                  if (window.__acctPush) await window.__acctPush(false, false);
                }""")
            pulled = post_json(base, "/api/account/backup/pull",
                               {"nickname": nick, "passcode": "246810"})
            cloud_payload = pulled.get("payload") or ""
            print("草稿上云：", "draft:" in cloud_payload)
            if "draft:" in cloud_payload:
                failures.append("未发送草稿被写进云备份")

            # 发送后草稿清除：DISABLE 态也一样，因为输入框在发送瞬间就清空。
            if not page.locator("#recentSidebar.open").count():
                open_chat(page)
                page.wait_for_timeout(400)
            page.fill("#chatInput", "发出去的一句")
            page.click("#chatSendBtn")
            page.wait_for_timeout(400)
            sent = page.evaluate(
                """() => ({
                  input: document.querySelector('#chatInput').value,
                  draft: localStorage.getItem('draft:chatInput')
                })""")
            print(f"发送清稿：{sent}")
            if sent["input"] or sent["draft"] is not None:
                failures.append("聊天发送后草稿未清除")

            # 二访未拆礼物：只留紧凑摘要，功能宫格不再被压到数屏外；
            # 拆开后完整打卡/小工具恢复。
            page.evaluate(
                """() => {
                  showView('home');
                  localStorage.setItem('visits', '2026-12-25,2026-12-26');
                  // 紧凑封套是游客/未登录二访路径；已登录且档案齐时
                  // 产品会照主人身份自动拆礼物，不是本用例要测的态。
                  localStorage.removeItem('xmaccount');
                  localStorage.setItem('xmguest', '1');
                  const dk = 'dailyRevealed:' + new Date().toLocaleDateString('sv');
                  localStorage.removeItem(dk);
                }""")
            page.reload(wait_until="load")
            page.wait_for_timeout(1800)
            compact = page.evaluate(
                """() => ({
                  mini: document.querySelector('#dailyCard').classList.contains('mini-compact'),
                  cardH: document.querySelector('#dailyCard').getBoundingClientRect().height,
                  gridY: document.querySelector('#funcGrid').getBoundingClientRect().top + scrollY,
                  checkinVisible: document.querySelector('#dailyCheckin').offsetParent !== null
                })""")
            print(f"二访紧凑：{compact}")
            if not compact["mini"]:
                failures.append("二访封面未进入紧凑 mini 态")
            # 目标是首屏内看得到功能入口，不是压像素：844 高下
            # 640 以内仍露出前两行宫格；1px 级字体/平台差异不该让闸红。
            if compact["gridY"] > 640:
                failures.append(f"二访功能宫格仍过深：y={compact['gridY']:.0f}")
            if compact["checkinVisible"]:
                failures.append("二访未拆礼物时打卡工具墙仍全量展开")
            page.click("#dailyCover")
            page.wait_for_timeout(900)
            opened = page.evaluate(
                """() => ({
                  mini: document.querySelector('#dailyCard').classList.contains('mini-compact'),
                  checkinVisible: document.querySelector('#dailyCheckin').offsetParent !== null
                })""")
            print(f"拆开后恢复：{opened}")
            if opened["mini"] or not opened["checkinVisible"]:
                failures.append("拆开礼物后完整日签工具没有恢复")

            # 退出登录不砸回全屏登录墙：账号摘下后仍可按游客继续逛。
            page.evaluate(
                """([n]) => {
                  localStorage.setItem('xmaccount',
                    JSON.stringify({n, p: '246810'}));
                  if (window.__acctRender) window.__acctRender();
                }""", [nick])
            page.evaluate("() => showView('account')")
            page.wait_for_timeout(250)
            page.click("#acctLogout")
            page.wait_for_timeout(500)
            logout = page.evaluate(
                """() => ({
                  wallHidden: document.querySelector('#authWall').hidden,
                  inert: document.querySelector('.wrap').inert,
                  guest: localStorage.getItem('xmguest'),
                  creds: localStorage.getItem('xmaccount')
                })""")
            print(f"退出连续性：{logout}")
            if not logout["wallHidden"] or logout["inert"]:
                failures.append("退出登录后全屏登录墙重新锁住页面")
            if logout["guest"] != "1" or logout["creds"] is not None:
                failures.append("退出登录后的游客/凭据状态不正确")

            # 同步冲突必须有可达出口：制造云端新版 + 本机旧基线，
            # 选「保留本机」后一次点击应能合法覆盖云端。
            base_ts = pulled.get("updated_at") or ""
            seed2 = json.dumps({
                "app": "小满的解忧铺", "kind": "backup", "version": 1,
                "exported_at": datetime.now(timezone.utc).isoformat(),
                "browser": {"hlask": "cloud-conflict"},
                "records": [], "threads": [], "favorites": [],
            }, ensure_ascii=False)
            post_json(base, "/api/account/backup/push", {
                "nickname": nick, "passcode": "246810",
                "payload": seed2, "base_updated_at": base_ts})
            page.evaluate(
                """([n, ts]) => {
                  localStorage.setItem('xmaccount',
                    JSON.stringify({n, p: '246810'}));
                  localStorage.setItem('xmaccount:cloudts', ts);
                  localStorage.setItem('hlask', 'local-conflict');
                  if (window.__acctRender) window.__acctRender();
                }""", [nick, base_ts])
            page.evaluate("() => window.__acctPush(false, false)")
            page.wait_for_timeout(700)
            conflict_shown = page.evaluate(
                "() => document.querySelector('#acctConflict').hidden === false")
            print("冲突出口出现：", conflict_shown)
            if not conflict_shown:
                failures.append("同步冲突后没有出现可执行出口")
            else:
                page.evaluate(
                    "() => document.querySelector('#acctUseLocal').click()")
                page.wait_for_timeout(2500)
                resolved = page.evaluate(
                    "() => document.querySelector('#acctConflict').hidden")
                pulled2 = post_json(base, "/api/account/backup/pull",
                                    {"nickname": nick, "passcode": "246810"})
                local_in_cloud = "local-conflict" in (pulled2.get("payload") or "")
                print(f"冲突解决：hidden={resolved} local_in_cloud={local_in_cloud}")
                if not resolved or not local_in_cloud:
                    failures.append("冲突出口不能一次点击保留本机并完成同步")

            if errors:
                failures.append("浏览器未捕获异常：" + errors[0][:120])
            ctx.close()
            browser.close()
    finally:
        srv.terminate()
        try:
            srv.wait(timeout=10)
        except subprocess.TimeoutExpired:
            srv.kill()

    if failures:
        print(f"\nprobe_round4_continuity FAIL: {len(failures)} 项")
        for f in failures:
            print("  - " + f)
        return 1
    print("\nprobe_round4_continuity PASS: 云端同步、草稿、二访与账号状态连续")
    return 0


if __name__ == "__main__":
    sys.exit(main())
