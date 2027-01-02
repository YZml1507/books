"""probe_round113_mascot.py — 第一百十三轮桌面小满 mascot 入口回归闸。

用户可见口径：
  1. 桌面左下角不再是圆形按钮，而是已加载的透明全身小满 + 「聊聊」标识。
  2. hover/键盘聚焦时小满短招手；默认只保留长周期轻微点头。
  3. 打开聊天后小满移到侧栏边缘陪伴位，右上角仍有明确 ✕ 关闭徽标。
  4. prefers-reduced-motion 下完全静止；移动端继续隐藏 FAB，由底部导航承担聊天入口。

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

PORT_CANDIDATES = list(range(9460, 9476))


def free_port(p: int) -> bool:
    with socket.socket() as s:
        return s.connect_ex(("127.0.0.1", p)) != 0


def main() -> int:
    try:
        from playwright.sync_api import sync_playwright
    except ImportError:
        print("probe_round113_mascot SKIP-ENV: playwright 未安装")
        return 2
    port = next((p for p in PORT_CANDIDATES if free_port(p)), None)
    if port is None:
        print("probe_round113_mascot SKIP-ENV: 无空闲端口")
        return 2

    env = dict(os.environ)
    env["PYTHONPATH"] = os.pathsep.join([ROOT, os.path.join(ROOT, "src")])
    env["PYTHONIOENCODING"] = "utf-8"
    env["BOOKS_LLM_DISABLE"] = "1"
    env["BOOKS_PAIPAN_HISTORY_DISABLE"] = "1"
    srv = subprocess.Popen(
        [sys.executable, "-m", "uvicorn", "web.app:app",
         "--host", "127.0.0.1", "--port", str(port), "--log-level", "warning"],
        cwd=ROOT, env=env, stdout=subprocess.DEVNULL, stderr=subprocess.STDOUT)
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
            print("probe_round113_mascot SKIP-ENV: 服务未就绪")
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
            page.wait_for_selector("#recentToggle .recent-toggle-bear", timeout=10000)

            base = page.evaluate(
                """() => {
                  const b = document.getElementById('recentToggle');
                  const img = b.querySelector('.recent-toggle-bear');
                  const label = b.querySelector('.recent-toggle-label');
                  const rb = b.getBoundingClientRect();
                  const ri = img.getBoundingClientRect();
                  const cs = getComputedStyle(img);
                  return {
                    visible: b.checkVisibility(), w: rb.width, h: rb.height, x: rb.x,
                    iw: ri.width, ih: ri.height,
                    complete: !!(img.complete && img.naturalWidth > 0),
                    src: img.getAttribute('src'), naturalW: img.naturalWidth,
                    animation: cs.animationName, duration: cs.animationDuration,
                    label: label ? label.textContent.trim() : '',
                    labelVisible: !!(label && label.checkVisibility()),
                    aria: b.getAttribute('aria-label'), expanded: b.getAttribute('aria-expanded'),
                    radius: getComputedStyle(b).borderRadius,
                    background: getComputedStyle(b).backgroundColor
                  };
                }""")
            base["mime"] = page.evaluate(
                "() => fetch('/static/cream/xiaoman-mascot-wave.webp').then(r => r.headers.get('content-type'))")
            print(f"mascot 默认态：{base}")
            if not base["visible"] or base["w"] < 75 or base["h"] < 85:
                failures.append(f"mascot 命中域/可见性异常：{base}")
            if base["src"] != "/static/cream/xiaoman-mascot-wave.webp" or not base["complete"]:
                failures.append(f"mascot 全身图未加载：{base}")
            if base["iw"] < 59 or base["ih"] < 79:
                failures.append(f"mascot 图像显示尺寸异常：{base}")
            if base["label"] != "聊聊" or not base["labelVisible"]:
                failures.append(f"mascot 缺少可见聊聊标识：{base}")
            if base["aria"] != "打开小满聊天" or base["expanded"] != "false":
                failures.append(f"mascot aria 初始语义异常：{base}")
            if base["animation"] != "xmMascotIdle" or base["duration"] != "14s":
                failures.append(f"mascot 默认微动效异常：{base}")
            if base["background"] not in ("rgba(0, 0, 0, 0)", "transparent"):
                failures.append(f"mascot 仍是圆形/实底按钮：{base}")
            if base["mime"] != "image/webp":
                failures.append(f"mascot WebP Content-Type 异常：{base['mime']}")

            page.hover("#recentToggle")
            page.wait_for_timeout(120)
            hover = page.evaluate(
                "() => getComputedStyle(document.querySelector('.recent-toggle-bear')).animationName")
            print(f"hover 动效：{hover}")
            if hover != "xmMascotWave":
                failures.append(f"hover 未进入招手态：{hover}")
            tip = page.evaluate(
                "() => document.querySelector('.recent-toggle-tip').checkVisibility()")
            if not tip:
                failures.append("hover 未露出「和小满聊聊」提示")

            page.evaluate("() => document.getElementById('recentToggle').click()")
            page.wait_for_timeout(520)
            opened = page.evaluate(
                """() => {
                  const b = document.getElementById('recentToggle');
                  const img = b.querySelector('.recent-toggle-bear');
                  const r = b.getBoundingClientRect();
                  return {
                    open: document.getElementById('recentSidebar').classList.contains('open'),
                    expanded: b.getAttribute('aria-expanded'),
                    x: r.x, cls: b.className,
                    close: getComputedStyle(b, '::after').content,
                    labelVisible: b.querySelector('.recent-toggle-label').checkVisibility(),
                    animation: getComputedStyle(img).animationName,
                    transform: getComputedStyle(img).transform
                  };
                }""")
            print(f"mascot 开栏态：{opened}")
            if not opened["open"] or opened["expanded"] != "true":
                failures.append(f"mascot 开栏语义异常：{opened}")
            if not (386 <= opened["x"] <= 398):
                failures.append(f"mascot 未移到侧栏边缘陪伴位：{opened}")
            if "✕" not in opened["close"]:
                failures.append(f"开栏后缺明确关闭徽标：{opened}")
            if opened["labelVisible"]:
                failures.append("开栏后「聊聊」标识仍残留")
            if opened["animation"] != "none" or opened["transform"] == "none":
                failures.append(f"开栏陪伴姿态异常：{opened}")

            page.evaluate("() => document.getElementById('recentToggle').click()")
            page.wait_for_timeout(320)
            closed = page.evaluate(
                """() => ({
                  open: document.getElementById('recentSidebar').classList.contains('open'),
                  expanded: document.getElementById('recentToggle').getAttribute('aria-expanded')
                })""")
            print(f"mascot 关栏态：{closed}")
            if closed["open"] or closed["expanded"] != "false":
                failures.append(f"mascot 关栏语义异常：{closed}")
            ctx.close()

            rctx = browser.new_context(
                viewport={"width": 1280, "height": 800}, service_workers="block",
                reduced_motion="reduce", timezone_id="Asia/Shanghai")
            rctx.add_init_script(seed)
            rp = rctx.new_page()
            rp.goto(f"http://127.0.0.1:{port}/", wait_until="load")
            rp.wait_for_selector("#recentToggle .recent-toggle-bear", timeout=10000)
            rp.hover("#recentToggle")
            reduced = rp.evaluate(
                "() => getComputedStyle(document.querySelector('.recent-toggle-bear')).animationName")
            print(f"reduced-motion hover：{reduced}")
            if reduced != "none":
                failures.append(f"reduced-motion 下仍动画：{reduced}")
            rp.evaluate("() => document.getElementById('recentToggle').click()")
            rp.wait_for_timeout(350)
            ropen = rp.evaluate(
                """() => ({
                  open: document.getElementById('recentSidebar').classList.contains('open'),
                  transform: getComputedStyle(document.querySelector('.recent-toggle-bear')).transform,
                  x: document.getElementById('recentToggle').getBoundingClientRect().x,
                  animation: getComputedStyle(document.querySelector('.recent-toggle-bear')).animationName
                })""")
            print(f"reduced-motion 开栏：{ropen}")
            if not ropen["open"] or ropen["transform"] != "none" or ropen["animation"] != "none":
                failures.append(f"reduced-motion 开栏仍有姿态/动画：{ropen}")
            if not (386 <= ropen["x"] <= 398):
                failures.append(f"reduced-motion 开栏未移到侧栏边缘：{ropen}")
            rctx.close()

            mctx = browser.new_context(
                viewport={"width": 390, "height": 700}, service_workers="block",
                timezone_id="Asia/Shanghai")
            mctx.add_init_script(seed)
            mp = mctx.new_page()
            mp.goto(f"http://127.0.0.1:{port}/", wait_until="load")
            mp.wait_for_timeout(500)
            mobile_hidden = mp.evaluate(
                "() => !document.getElementById('recentToggle').checkVisibility()")
            print(f"移动端 FAB 隐藏：{mobile_hidden}")
            if not mobile_hidden:
                failures.append("移动端仍显示桌面 mascot FAB")
            mctx.close()

            if errors:
                failures.append("浏览器未捕获异常：" + errors[0][:180])
            browser.close()
    finally:
        srv.terminate()
        try:
            srv.wait(timeout=10)
        except subprocess.TimeoutExpired:
            srv.kill()

    if failures:
        print("probe_round113_mascot FAIL:")
        for f in failures:
            print(" -", f)
        return 1
    print("probe_round113_mascot PASS: mascot 默认/招手/开栏/reduced-motion/移动隐藏达标")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
