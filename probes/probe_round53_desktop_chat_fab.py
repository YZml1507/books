"""probe_round53_desktop_chat_fab.py — 第五十三轮桌面首页聊天 FAB 回归闸。

用户可见口径：
  1. 桌面首页保留左下 76×86 小满 mascot 入口（R113 后继任 R53 圆形 FAB）。
  2. 点击可开左侧聊天栏；开栏后 mascot 移到抽屉外侧并带 ✕ 徽标，再点可关。
  3. 首页内「和小满聊聊」功能卡仍保留，FAB 只是常驻补充入口。
  4. ≤839px 移动端继续隐藏 FAB，底部导航「小满」承担入口。
  5. 桌面叶页原有 FAB 能力不回归，页面无横向溢出。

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


def free_port(p: int) -> bool:
    with socket.socket() as s:
        return s.connect_ex(("127.0.0.1", p)) != 0


def main() -> int:
    try:
        from playwright.sync_api import sync_playwright
    except ImportError:
        print("probe_round53_desktop_chat_fab SKIP-ENV: playwright 未安装")
        return 2
    app_port = next((p for p in range(8790, 8815) if free_port(p)), None)
    if app_port is None:
        print("probe_round53_desktop_chat_fab SKIP-ENV: 无空闲端口")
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
            print("probe_round53_desktop_chat_fab SKIP-ENV: 服务未就绪")
            return 2
        base = f"http://127.0.0.1:{app_port}"
        with sync_playwright() as pw:
            browser = pw.chromium.launch()
            # 桌面首页：可见、可点、可关、键盘可达；页内入口保留。
            for label, vp in (
                ("desktop1280", {"width": 1280, "height": 800}),
                ("desktop900", {"width": 900, "height": 700}),
            ):
                ctx = browser.new_context(viewport=vp)
                ctx.add_init_script(
                    "localStorage.setItem('xmguest','1');"
                    "localStorage.setItem('welcomed','1');")
                page = ctx.new_page()
                errors: list[str] = []
                page.on("pageerror", lambda e: errors.append(str(e)))
                page.goto(base + "/", wait_until="domcontentloaded")
                page.wait_for_timeout(1600)
                first = page.evaluate("""() => {
                  const f = document.getElementById('recentToggle');
                  const r = f.getBoundingClientRect();
                  return {
                    display: getComputedStyle(f).display,
                    vis: f.checkVisibility(), x: r.x, y: r.y,
                    w: r.width, h: r.height, bottom: r.bottom,
                    aria: f.getAttribute('aria-expanded'), label: f.getAttribute('aria-label'),
                    txt: f.innerText, view: document.body.dataset.view,
                    funcChat: !!document.querySelector('.func-chat[data-chat-entry]'),
                    overflowX: document.documentElement.scrollWidth - document.documentElement.clientWidth
                  };
                }""")
                if first["view"] != "home" or not first["vis"] or first["display"] == "none":
                    failures.append(f"{label} 桌面首页聊天 FAB 仍不可见：{first}")
                if abs(first["w"] - 76) > 1 or abs(first["h"] - 86) > 1 or first["x"] > 20:
                    failures.append(f"{label} 桌面首页 FAB 尺寸/位置异常：{first}")
                if first["aria"] != "false" or "聊天" not in first["label"]:
                    failures.append(f"{label} 桌面首页 FAB 可访问性初态异常：{first}")
                if not first["funcChat"]:
                    failures.append(f"{label} 首页内聊天功能卡缺失")
                if first["overflowX"] > 0:
                    failures.append(f"{label} 首页横向溢出 {first['overflowX']}")

                # 鼠标路径：开栏后 FAB 移到抽屉外侧并仍可点关。
                page.evaluate("document.getElementById('recentToggle').click()")
                page.wait_for_timeout(420)
                opened = page.evaluate("""() => {
                  const f = document.getElementById('recentToggle');
                  const sb = document.getElementById('recentSidebar');
                  const r = f.getBoundingClientRect();
                  return {open: sb.classList.contains('open'),
                    aria: f.getAttribute('aria-expanded'), cls: f.className,
                    x: r.x, y: r.y, w: r.width, h: r.height,
                    sideW: sb.getBoundingClientRect().width,
                    input: !!document.getElementById('chatInput')};
                }""")
                if not opened["open"] or opened["aria"] != "true" or "is-open" not in opened["cls"]:
                    failures.append(f"{label} 点击 FAB 未打开聊天栏：{opened}")
                if opened["x"] < opened["sideW"] - 12 or not opened["input"]:
                    failures.append(f"{label} 开栏后 FAB 未让位/输入框缺失：{opened}")
                page.evaluate("document.getElementById('recentToggle').click()")
                page.wait_for_timeout(420)
                closed = page.evaluate("""() => {
                  const f = document.getElementById('recentToggle');
                  return {open: document.getElementById('recentSidebar').classList.contains('open'),
                    aria: f.getAttribute('aria-expanded'), x: f.getBoundingClientRect().x,
                    cls: f.className};
                }""")
                if closed["open"] or closed["aria"] != "false" or closed["x"] > 20:
                    failures.append(f"{label} 开栏态 FAB 未能关闭并回位：{closed}")

                # 键盘路径：焦点落在 FAB，Enter 打开；Esc 关闭。
                page.evaluate("document.getElementById('recentToggle').focus()")
                focused = page.evaluate(
                    "document.activeElement && document.activeElement.id === 'recentToggle'")
                page.keyboard.press("Enter")
                page.wait_for_timeout(350)
                key_open = page.evaluate(
                    "document.getElementById('recentSidebar').classList.contains('open')")
                if not focused or not key_open:
                    failures.append(f"{label} FAB 键盘焦点/Enter 开栏失败 focus={focused} open={key_open}")
                page.keyboard.press("Escape")
                page.wait_for_timeout(250)
                if page.evaluate("document.getElementById('recentSidebar').classList.contains('open')"):
                    failures.append(f"{label} Esc 未能关闭聊天栏")
                if errors:
                    failures.append(label + " 页面 JS 错误：" + " | ".join(errors[:3]))
                ctx.close()

            # 桌面叶页：原能力不回归。
            ctx = browser.new_context(viewport={"width": 1280, "height": 800})
            ctx.add_init_script(
                "localStorage.setItem('xmguest','1');localStorage.setItem('welcomed','1');")
            page = ctx.new_page()
            page.goto(base + "/?view=huangli", wait_until="domcontentloaded")
            page.wait_for_timeout(1600)
            leaf = page.evaluate("""() => {
              const f = document.getElementById('recentToggle');
              const r = f.getBoundingClientRect();
              return {view: document.body.dataset.view, vis: f.checkVisibility(),
                x: r.x, w: r.width, h: r.height};
            }""")
            if leaf["view"] != "huangli" or not leaf["vis"] or abs(leaf["w"] - 76) > 1:
                failures.append(f"桌面叶页 FAB 回归：{leaf}")
            ctx.close()

            # 移动端：FAB 继续退役，底部导航是真入口。
            for label, vp in (
                ("mobile390", {"width": 390, "height": 844}),
                ("narrow320", {"width": 320, "height": 568}),
            ):
                ctx = browser.new_context(viewport=vp)
                ctx.add_init_script(
                    "localStorage.setItem('xmguest','1');"
                    "localStorage.setItem('welcomed','1');")
                page = ctx.new_page()
                errors: list[str] = []
                page.on("pageerror", lambda e: errors.append(str(e)))
                page.goto(base + "/", wait_until="domcontentloaded")
                page.wait_for_timeout(1600)
                mob = page.evaluate("""() => {
                  const f = document.getElementById('recentToggle');
                  const nav = document.getElementById('bottomNav');
                  const chat = document.querySelector('[data-bnav="chat"]');
                  return {fabDisplay: getComputedStyle(f).display,
                    fabVis: f.checkVisibility(), navDisplay: nav ? getComputedStyle(nav).display : 'missing',
                    chatVis: !!(chat && chat.checkVisibility()),
                    overflowX: document.documentElement.scrollWidth - document.documentElement.clientWidth};
                }""")
                if mob["fabDisplay"] != "none" or mob["fabVis"]:
                    failures.append(f"{label} 移动首页误恢复 FAB：{mob}")
                if mob["navDisplay"] != "flex" or not mob["chatVis"]:
                    failures.append(f"{label} 移动底部小满入口缺失：{mob}")
                else:
                    page.evaluate("document.querySelector('[data-bnav=\"chat\"]').click()")
                    page.wait_for_timeout(350)
                    if not page.evaluate("document.getElementById('recentSidebar').classList.contains('open')"):
                        failures.append(f"{label} 移动底部小满点击未开栏")
                if mob["overflowX"] > 0:
                    failures.append(f"{label} 移动首页横向溢出 {mob['overflowX']}")
                if errors:
                    failures.append(label + " 页面 JS 错误：" + " | ".join(errors[:3]))
                ctx.close()
            browser.close()
    finally:
        srv.terminate()
        try:
            srv.wait(timeout=5)
        except subprocess.TimeoutExpired:
            srv.kill()
    if failures:
        print("probe_round53_desktop_chat_fab FAIL")
        for f in failures:
            print(" -", f)
        return 1
    print("probe_round53_desktop_chat_fab PASS")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
