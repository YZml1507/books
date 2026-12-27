"""probe_round3_mobile.py — 第三轮移动端闭环回归闸。

测的不是内部类名，而是用户可见结果：
  1. 从首页进自动出结果的叶页，视图仍落在页首；回首页恢复原滚动位。
  2. 塔罗结果后开聊天，输入行在 390×844 与 390×667 都完整可见；
     上下文行明示「小满正在看：刚才的塔罗」。
  3. 起名/桃花/合婚的分享动作不再视觉飞回结果卡顶部，必须排在
     第一段人话结果之后（移动端 static 流）。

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

PORT_CANDIDATES = list(range(8360, 8380))


def free_port(p: int) -> bool:
    with socket.socket() as s:
        return s.connect_ex(("127.0.0.1", p)) != 0


def wait_text(page, selector: str, minimum: int = 80, rounds: int = 45) -> None:
    for _ in range(rounds):
        page.wait_for_timeout(350)
        try:
            if len((page.inner_text(selector) or "").strip()) >= minimum:
                return
        except Exception:
            pass


def main() -> int:
    try:
        from playwright.sync_api import sync_playwright
    except ImportError:
        print("probe_round3_mobile SKIP-ENV: playwright 未安装")
        return 2
    port = next((p for p in PORT_CANDIDATES if free_port(p)), None)
    if port is None:
        print("probe_round3_mobile SKIP-ENV: 无空闲端口")
        return 2

    env = dict(os.environ)
    env["PYTHONPATH"] = os.pathsep.join([ROOT, os.path.join(ROOT, "src")])
    env["PYTHONIOENCODING"] = "utf-8"
    target = ("web.app:app"
              if os.path.exists(os.path.join(ROOT, "web", "__init__.py"))
              else "app:app")
    cwd = ROOT if target.startswith("web.") else os.path.join(ROOT, "web")
    srv = subprocess.Popen(
        [sys.executable, "-m", "uvicorn", target, "--host", "127.0.0.1",
         "--port", str(port), "--log-level", "warning"],
        cwd=cwd, env=env, stdout=subprocess.DEVNULL,
        stderr=subprocess.STDOUT)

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
            print("probe_round3_mobile SKIP-ENV: 服务未就绪")
            return 2

        with sync_playwright() as pw:
            browser = pw.chromium.launch()
            ctx = browser.new_context(viewport={"width": 390, "height": 844})
            page = ctx.new_page()
            errors: list[str] = []
            page.on("pageerror", lambda e: errors.append(str(e)))
            page.goto(f"http://127.0.0.1:{port}/", wait_until="load")
            # 用游客态而不是固定 probe 账号：本地库若残留该账号云端备份，
            # 自动拉回会在 3.5s 后 reload，把导航/聊天断言打成偶发失败。
            page.evaluate(
                "() => localStorage.setItem('xmguest', '1')")
            page.reload(wait_until="load")
            page.wait_for_timeout(1000)

            # 1) 自动结果页导航落点 + 首页滚动恢复。
            page.evaluate("() => window.scrollTo(0, 700)")
            before_y = page.evaluate("() => scrollY")
            page.evaluate("() => showView('xingzuo')")
            page.wait_for_timeout(2200)
            nav = page.evaluate(
                """() => ({
                    y: scrollY,
                    top: Math.round(document.querySelector('#view-xingzuo')
                      .getBoundingClientRect().top)
                })""")
            print(f"导航落点：xingzuo y={nav['y']} viewTop={nav['top']}")
            if nav["y"] > 8 or nav["top"] < 0 or nav["top"] > 140:
                failures.append(
                    f"进星座叶页落点异常：scrollY={nav['y']} viewTop={nav['top']}")
            page.click("#viewBack")
            page.wait_for_timeout(700)
            home_y = page.evaluate("() => scrollY")
            print(f"首页恢复：{before_y} -> {home_y}")
            if abs(home_y - before_y) > 120:
                failures.append(f"回首页未恢复原滚动位：{before_y} -> {home_y}")

            # 2) 结果动作层级：分享动作必须在第一段主结果之后且为流内布局。
            cases = [
                ("qiming", "#qmSubmit", "#qmResult", "#shareQiming",
                 "h3", "古籍典故取名"),
                ("taohua", "#thSubmit", "#thResult", "#shareTaohua",
                 ".warm-wrap", ""),
                ("hehun", "#hhSubmit", "#hhResult", "#shareHehun",
                 ".warm-wrap", ""),
            ]
            for view, btn, result, share, marker_sel, marker_text in cases:
                page.evaluate("(v) => showView(v)", view)
                # R11：性别显式必选，无默认项；探针按真实用户先选再提交。
                if view == "qiming":
                    page.select_option("#qm_gender", "女")
                elif view == "taohua":
                    page.select_option("#th_gender", "女")
                elif view == "hehun":
                    page.select_option("#hh_a_gender", "女")
                    page.select_option("#hh_b_gender", "男")
                page.click(btn)
                wait_text(page, result, 100)
                page.wait_for_timeout(500)
                m = page.evaluate(
                    """([result, share, markerSel, markerText]) => {
                      const r = document.querySelector(result);
                      const s = document.querySelector(share);
                      if (!r || !s) return { missing: true };
                      let marker = markerSel ? r.querySelector(markerSel) : null;
                      if (markerText) {
                        marker = [...r.querySelectorAll(markerSel)].find(
                          e => (e.textContent || '').includes(markerText)) || marker;
                      }
                      const sy = scrollY;
                      const sb = s.getBoundingClientRect();
                      const mb = marker ? marker.getBoundingClientRect() : sb;
                      return {
                        missing: false,
                        pos: getComputedStyle(s).position,
                        shareY: Math.round(sb.top + sy),
                        markerY: Math.round(mb.top + sy),
                        hasMarker: !!marker
                      };
                    }""", [result, share, marker_sel, marker_text])
                print(f"结果层级：{view} markerY={m.get('markerY')} "
                      f"shareY={m.get('shareY')} pos={m.get('pos')}")
                if m.get("missing") or not m.get("hasMarker"):
                    failures.append(f"{view} 结果/分享/人话锚点缺失")
                elif m["shareY"] <= m["markerY"] + 20 or m["pos"] != "static":
                    failures.append(
                        f"{view} 分享动作仍压在人话结果前或飞出文档流："
                        f"markerY={m['markerY']} shareY={m['shareY']} pos={m['pos']}")

            # 3) 聊天上下文与输入行可见性。先出一张塔罗，再开侧栏。
            page.evaluate("() => showView('tarot')")
            page.click("#trQ1")
            wait_text(page, "#trResult", 100)
            page.wait_for_timeout(500)
            for height in (844, 667):
                page.set_viewport_size({"width": 390, "height": height})
                if not page.locator("#recentSidebar.open").count():
                    # R21：移动聊天入口由底部导航承担，FAB 已退役。
                    page.click('[data-bnav="chat"]')
                    page.wait_for_timeout(450)
                if height == 844:
                    # 异步补读 toast 最常见的遮挡路径：侧栏开着时新提示
                    # 也应被吞掉；只量首开时已有 toast 会漏掉这条回归。
                    page.evaluate(
                        "() => showToast('小满又补了一句 ✦', 'info')")
                chat = page.evaluate(
                    """() => {
                      const input = document.querySelector('#chatInput');
                      const line = document.querySelector('#chatContextLine');
                      const ib = input.getBoundingClientRect();
                      return {
                        inputTop: Math.round(ib.top),
                        inputBottom: Math.round(ib.bottom),
                        lineHidden: line.hidden,
                        lineText: line.textContent || '',
                        toastCount: document.querySelectorAll(
                          '.toast-item:not(.toast-error)').length
                      };
                    }""")
                print(f"聊天闭环：{height}px input={chat['inputTop']}–"
                      f"{chat['inputBottom']} line={chat['lineText']!r} "
                      f"toast={chat['toastCount']}")
                if chat["inputTop"] < 0 or chat["inputBottom"] > height:
                    failures.append(
                        f"{height}px 下聊天输入行不完整："
                        f"{chat['inputTop']}–{chat['inputBottom']}")
                if height == 844:
                    if chat["lineHidden"] or "刚才的塔罗" not in chat["lineText"]:
                        failures.append(
                            f"聊天上下文行未明示塔罗：{chat['lineText']!r}")
                    if chat["toastCount"]:
                        failures.append("开聊后非错误 toast 仍遮挡侧栏")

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
        print(f"\nprobe_round3_mobile FAIL: {len(failures)} 项")
        for f in failures:
            print("  - " + f)
        return 1
    print("\nprobe_round3_mobile PASS: 导航落点、结果层级、聊天上下文闭环达标")
    return 0


if __name__ == "__main__":
    sys.exit(main())
