#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""R93 聊天浮层浏览器/系统返回语义回归。

判据：
1. 打开聊天会推一颗同 URL 的 {modal:'chat'} 历史项，重复 chatOpen 不叠层。
2. 浏览器 Back 先只关闭聊天，底层视图/URL 不被翻走；再 Back 才回到上一视图。
3. Forward 可恢复聊天，历史项始终对应可见变化。
4. ×/Esc/遮罩/右滑关闭后同步消化 modal 历史项，快速连点重开不被误关。
5. 聊天内主动跳页先 replace modal 项，Back 不 resurrect 陈旧聊天层。
"""
import http.client
import os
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

from probes.probe_round27_chat_hierarchy import free_port  # noqa: E402

VPS = (
    ("mobile390", {"width": 390, "height": 844}, "", "no-preference"),
    ("narrow320", {"width": 320, "height": 568}, "", "no-preference"),
    ("desktop1280", {"width": 1280, "height": 800}, "", "no-preference"),
    ("mobile390-dark", {"width": 390, "height": 844}, "dark", "no-preference"),
    ("mobile390-reduced", {"width": 390, "height": 844}, "", "reduce"),
)


def seed(theme=""):
    js = "localStorage.setItem('xmguest','1');localStorage.setItem('welcomed','1');"
    if theme:
        js += "localStorage.setItem('uiTheme','%s');" % theme
    return js


def main() -> int:
    try:
        from playwright.sync_api import sync_playwright
    except ImportError:
        print("probe_round93_chat_back_history SKIP-ENV: playwright 未安装")
        return 2
    app_port = next((p for p in range(9560, 9595) if free_port(p)), None)
    if app_port is None:
        print("probe_round93_chat_back_history SKIP-ENV: 无空闲端口")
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
            print("probe_round93_chat_back_history SKIP-ENV: 服务未就绪")
            return 2
        base = f"http://127.0.0.1:{app_port}"

        state_js = """() => ({
          view: document.body.dataset.view,
          chat: !!document.querySelector('#recentSidebar.open'),
          state: history.state,
          url: location.pathname + location.search + location.hash,
          ox: document.documentElement.scrollWidth - document.documentElement.clientWidth
        })"""

        def expect(label, cond, msg):
            if not cond:
                failures.append(f"{label} {msg}")

        with sync_playwright() as pw:
            browser = pw.chromium.launch()
            for label, vp, theme, motion in VPS:
                ctx = browser.new_context(
                    viewport=vp, service_workers="block", has_touch=vp["width"] < 840,
                    reduced_motion=motion)
                ctx.add_init_script(seed(theme))
                page = ctx.new_page()
                errors: list[str] = []
                page.on("pageerror", lambda e: errors.append(str(e)))
                page.goto(base + "/", wait_until="domcontentloaded")
                page.wait_for_timeout(700)

                # 首页打开：推 modal state；重复 chatOpen 不叠层。
                page.evaluate("chatOpen()")
                page.wait_for_timeout(160)
                d = page.evaluate(state_js)
                expect(label, d["chat"] and d["state"] and d["state"].get("modal") == "chat",
                       f"首页打开未形成 chat modal 历史项：{d}")
                page.evaluate("chatOpen(); chatOpen()")
                page.wait_for_timeout(120)
                page.go_back()
                page.wait_for_timeout(260)
                d = page.evaluate(state_js)
                expect(label, not d["chat"] and d["view"] == "home" and d["url"] == "/" and
                       (not d["state"] or d["state"].get("modal") != "chat"),
                       f"重复打开后一次 Back 未干净关闭并留在首页：{d}")

                # Forward 恢复同一颗有意义的聊天历史项。
                page.go_forward()
                page.wait_for_timeout(320)
                d = page.evaluate(state_js)
                expect(label, d["chat"] and d["state"] and d["state"].get("modal") == "chat" and
                       d["view"] == "home", f"Forward 未恢复聊天：{d}")

                # × 关闭：history.back 真正消化 modal 栈项；这颗已遍历过的
                # 历史项仍可由 Forward 恢复，符合浏览器历史语义。
                page.click("#recentClose")
                page.wait_for_timeout(320)
                d = page.evaluate(state_js)
                expect(label, not d["chat"] and (not d["state"] or d["state"].get("modal") != "chat"),
                       f"× 关闭后仍残留 modal state：{d}")
                page.go_forward()
                page.wait_for_timeout(280)
                d = page.evaluate(state_js)
                expect(label, d["chat"] and d["state"] and d["state"].get("modal") == "chat",
                       f"× 后 Forward 未恢复聊天：{d}")
                page.go_back()
                page.wait_for_timeout(240)

                # 快速关闭+重开是真实连点竞态：代数取消不得把刚重开的
                # 聊天又关掉；随后一次 Back 仍能正确关闭它。
                page.evaluate("chatOpen()")
                page.wait_for_timeout(160)
                page.evaluate("chatClose(); chatOpen();")
                page.wait_for_timeout(260)
                d = page.evaluate(state_js)
                expect(label, d["chat"] and d["state"] and d["state"].get("modal") == "chat",
                       f"快速关闭重开竞态把聊天误关：{d}")
                page.go_back()
                page.wait_for_timeout(240)
                d = page.evaluate(state_js)
                expect(label, not d["chat"] and d["view"] == "home",
                       f"竞态重开后 Back 未正确关闭：{d}")

                # Esc 关闭同样是 UI 主动关闭路径。
                page.evaluate("chatOpen()")
                page.wait_for_timeout(160)
                page.keyboard.press("Escape")
                page.wait_for_timeout(240)
                d = page.evaluate(state_js)
                expect(label, not d["chat"] and (not d["state"] or d["state"].get("modal") != "chat"),
                       f"Esc 未按主动关闭消化历史项：{d}")

                # 八字页链路：第一次 Back 只关聊天，第二次才回首页。
                page.evaluate("showView('bazi')")
                page.wait_for_timeout(160)
                page.evaluate("chatOpen()")
                page.wait_for_timeout(160)
                page.go_back()
                page.wait_for_timeout(280)
                d = page.evaluate(state_js)
                expect(label, not d["chat"] and d["view"] == "bazi" and d["url"] == "/?view=bazi",
                       f"八字页 Back 翻走底层视图或聊天未关：{d}")
                page.go_back()
                page.wait_for_timeout(280)
                d = page.evaluate(state_js)
                expect(label, not d["chat"] and d["view"] == "home" and d["url"] == "/",
                       f"第二次 Back 未回首页：{d}")

                # 回八字后测遮罩关闭。
                page.go_forward()
                page.wait_for_timeout(240)
                page.evaluate("chatOpen()")
                page.wait_for_timeout(160)
                page.mouse.click(vp["width"] - 6, 80)
                page.wait_for_timeout(320)
                d = page.evaluate(state_js)
                expect(label, not d["chat"] and d["view"] == "bazi" and
                       (not d["state"] or d["state"].get("modal") != "chat"),
                       f"遮罩关闭未消化历史项：{d}")

                # 触屏视口测右滑关闭；桌面没有 touch 会话也没关系，仅移动执行。
                if vp["width"] < 840:
                    page.evaluate("chatOpen()")
                    page.wait_for_timeout(160)
                    cdp = ctx.new_cdp_session(page)
                    y = min(300, vp["height"] - 120)
                    cdp.send("Input.dispatchTouchEvent", {
                        "type": "touchStart", "touchPoints": [{"x": 60, "y": y}]})
                    cdp.send("Input.dispatchTouchEvent", {
                        "type": "touchMove", "touchPoints": [{"x": 180, "y": y + 4}]})
                    cdp.send("Input.dispatchTouchEvent", {
                        "type": "touchEnd", "touchPoints": []})
                    page.wait_for_timeout(320)
                    d = page.evaluate(state_js)
                    expect(label, not d["chat"] and
                           (not d["state"] or d["state"].get("modal") != "chat"),
                           f"右滑关闭未消化历史项：{d}")

                # 主动跳页：chat modal 被 replace，Back 回到底层页但不复活聊天。
                page.evaluate("chatOpen()")
                page.wait_for_timeout(160)
                page.evaluate("document.querySelector('[data-bnav=\"account\"]').click()")
                page.wait_for_timeout(240)
                d = page.evaluate(state_js)
                expect(label, not d["chat"] and d["view"] == "account",
                       f"底部导航主动跳页失败：{d}")
                page.go_back()
                page.wait_for_timeout(280)
                d = page.evaluate(state_js)
                expect(label, not d["chat"] and d["view"] == "bazi",
                       f"主动跳页后 Back 复活/丢失了错误状态：{d}")

                if errors:
                    failures.append(f"{label} 页面 JS 错误：" + " | ".join(errors[:3]))
                if d["ox"] > 0:
                    failures.append(f"{label} 横向溢出 {d['ox']}")
                ctx.close()
            browser.close()
    finally:
        srv.terminate()
        try:
            srv.wait(timeout=5)
        except subprocess.TimeoutExpired:
            srv.kill()

    if failures:
        print("probe_round93_chat_back_history FAIL")
        for f in failures:
            print(" -", f)
        return 1
    print("probe_round93_chat_back_history PASS back/forward/close-paths/navigation/mobile/desktop/dark/reduced")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
