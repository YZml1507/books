#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""R92 聊天侧栏宽度/破字符回归。

判据：
1. 侧栏宽度为 min(400px, 100vw-24px)，不再把 320px 手机压成 262px。
2. 输入行随之增宽且仍在视口内；无横向溢出、无 JS 错误。
3. 桌面 FAB 开栏后贴到 400px 侧栏右侧陪伴位；≤839px 仍由底部导航承担入口。
4. ×/遮罩/Esc 关闭路径不回退；reduced-motion 下侧栏无过渡。
5. 空态问候不再依赖系统 emoji，尾部图标必须是本地 SVG。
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

from probes.probe_round27_chat_hierarchy import free_port, rich_seed  # noqa: E402

VPS = (
    ("narrow280", {"width": 280, "height": 568}, "", "no-preference"),
    ("mobile320", {"width": 320, "height": 568}, "", "no-preference"),
    ("mobile390", {"width": 390, "height": 844}, "", "no-preference"),
    ("compact560", {"width": 560, "height": 700}, "", "no-preference"),
    ("boundary601", {"width": 601, "height": 700}, "", "no-preference"),
    ("desktop1280", {"width": 1280, "height": 800}, "", "no-preference"),
    ("mobile390-dark", {"width": 390, "height": 844}, "dark", "no-preference"),
    ("mobile390-reduced", {"width": 390, "height": 844}, "", "reduce"),
)


def seed(theme=""):
    js = rich_seed(False)
    if theme:
        js += "\nlocalStorage.setItem('uiTheme','%s');" % theme
    return js


def main() -> int:
    try:
        from playwright.sync_api import sync_playwright
    except ImportError:
        print("probe_round92_chat_sidebar_width SKIP-ENV: playwright 未安装")
        return 2
    app_port = next((p for p in range(9516, 9555) if free_port(p)), None)
    if app_port is None:
        print("probe_round92_chat_sidebar_width SKIP-ENV: 无空闲端口")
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
            print("probe_round92_chat_sidebar_width SKIP-ENV: 服务未就绪")
            return 2
        base = f"http://127.0.0.1:{app_port}"

        audit = r"""() => {
          const q=s=>document.querySelector(s);
          const R=e=>{if(!e)return null;const r=e.getBoundingClientRect();return{x:r.x,y:r.y,b:r.bottom,r:r.right,w:r.width,h:r.height}};
          const sb=q('.recent-sidebar'), inp=q('#chatInput'), send=q('#chatSendBtn'), hi=q('.chat-empty-hi'), sp=q('.chat-empty-sparkle'), sub=q('.chat-empty-sub');
          return {
            ox:document.documentElement.scrollWidth-document.documentElement.clientWidth,
            vw:innerWidth, open:sb.classList.contains('open'), side:R(sb), input:R(inp), send:R(send), sub:R(sub),
            fab:R(q('#recentToggle')), fabDisplay:getComputedStyle(q('#recentToggle')).display,
            transition:getComputedStyle(sb).transitionDuration,
            hiText:hi?hi.textContent:'', hiHtml:hi?hi.innerHTML:'',
            sparkle:sp?{...R(sp),href:(sp.querySelector('use')||{}).getAttribute?sp.querySelector('use').getAttribute('href'):''}:null,
            chips:[...document.querySelectorAll('.chat-empty-chips .chat-chip')].map(e=>R(e))
          };
        }"""

        with sync_playwright() as pw:
            browser = pw.chromium.launch()
            for label, vp, theme, motion in VPS:
                ctx = browser.new_context(viewport=vp, service_workers="block", reduced_motion=motion)
                ctx.add_init_script(seed(theme))
                page = ctx.new_page()
                errors: list[str] = []
                page.on("pageerror", lambda e: errors.append(str(e)))
                page.goto(base + "/", wait_until="domcontentloaded")
                page.evaluate("chatOpen()")
                page.wait_for_timeout(360)
                d = page.evaluate(audit)
                w = vp["width"]
                expected = min(400.0, w - 24.0)
                if not d["open"]:
                    failures.append(f"{label} 侧栏未打开")
                    continue
                if d["ox"] > 0:
                    failures.append(f"{label} 横向溢出 {d['ox']}")
                if abs(d["side"]["w"] - expected) > 1.5:
                    failures.append(f"{label} 侧栏宽度漂移：got={d['side']['w']} expected={expected}")
                strip = w - d["side"]["w"]
                if w <= 424 and abs(strip - 24) > 1.5:
                    failures.append(f"{label} 手机背景缝漂移：{strip}")
                if w >= 560 and abs(d["side"]["w"] - 400) > 1.5:
                    failures.append(f"{label} 宽屏未用足 400px 上限：{d['side']['w']}")
                min_input = {280: 150, 320: 190, 390: 260}.get(w, 294)
                if d["input"]["w"] < min_input:
                    failures.append(f"{label} 输入框未同步增宽：{d['input']}")
                if d["send"]["b"] > vp["height"] - 1 or d["input"]["b"] > vp["height"] - 1:
                    failures.append(f"{label} 输入行掉出视口：input={d['input']} send={d['send']}")
                if w >= 320 and d["sub"] and d["sub"]["h"] > 25:
                    failures.append(f"{label} 空态导语被挤出多行/孤字：{d['sub']}")
                if not d["chips"] or any(c["w"] < 90 for c in d["chips"]):
                    failures.append(f"{label} 空态话题 chip 宽度回归：{d['chips']}")
                bad_emoji = [x for x in ("✨", "🌙", "☀️", "🎂") if x in d["hiText"] or x in d["hiHtml"]]
                if bad_emoji:
                    failures.append(f"{label} 空态仍依赖系统 emoji：{bad_emoji} html={d['hiHtml']}")
                if not d["sparkle"] or d["sparkle"]["w"] < 10 or d["sparkle"]["h"] < 10:
                    failures.append(f"{label} 本地问候图标缺失/不可见：{d['sparkle']} html={d['hiHtml']}")
                if motion == "reduce" and d["transition"] not in ("0s", "0.0s"):
                    failures.append(f"{label} reduced-motion 侧栏过渡未停用：{d['transition']}")
                if w >= 840:
                    if d["fabDisplay"] == "none":
                        failures.append(f"{label} 桌面 FAB 丢失：{d['fabDisplay']}")
                    elif abs(d["fab"]["x"] - 392) > 3:
                        failures.append(f"{label} 桌面 FAB 未贴到 400px 侧栏右侧陪伴位：{d['fab']}")
                else:
                    if d["fabDisplay"] != "none":
                        failures.append(f"{label} 底部导航视口 FAB 未隐藏：{d['fabDisplay']}")

                # × 关闭。
                page.click("#recentClose")
                page.wait_for_timeout(120)
                if page.evaluate("document.querySelector('.recent-sidebar').classList.contains('open')"):
                    failures.append(f"{label} × 不能关闭侧栏")

                # Esc 关闭。
                page.evaluate("chatOpen()")
                page.wait_for_timeout(100)
                page.keyboard.press("Escape")
                page.wait_for_timeout(100)
                if page.evaluate("document.querySelector('.recent-sidebar').classList.contains('open')"):
                    failures.append(f"{label} Esc 不能关闭侧栏")

                # 遮罩右侧背景缝关闭。
                page.evaluate("chatOpen()")
                page.wait_for_timeout(100)
                page.mouse.click(w - 6, 80)
                page.wait_for_timeout(100)
                if page.evaluate("document.querySelector('.recent-sidebar').classList.contains('open')"):
                    failures.append(f"{label} 遮罩背景缝不能关闭侧栏")

                if errors:
                    failures.append(f"{label} 页面 JS 错误：" + " | ".join(errors[:3]))
                ctx.close()
            browser.close()
    finally:
        srv.terminate()
        try:
            srv.wait(timeout=5)
        except subprocess.TimeoutExpired:
            srv.kill()

    if failures:
        print("probe_round92_chat_sidebar_width FAIL")
        for f in failures:
            print(" -", f)
        return 1
    print("probe_round92_chat_sidebar_width PASS mobile/narrow/compact/boundary/desktop/dark/reduced-motion")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
