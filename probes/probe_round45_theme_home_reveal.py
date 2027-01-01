"""probe_round45_theme_home_reveal.py — 第四十五轮首页主题切换空白行闸。

用户直报：切换日/夜间模式后，「更多玩法」展开区有一整行功能卡只剩空白。
根因口径：功能卡不再逐格 opacity/transform 入场；隐藏卡展开第一帧就必须
稳定可见。探针不只看 computed style，还解码截图像素确认第一行真的被绘制。
"""
from __future__ import annotations

import http.client
import json
import os
import struct
import subprocess
import sys
import time
import zlib

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
for _p in (ROOT, os.path.join(ROOT, "src")):
    if _p not in sys.path:
        sys.path.insert(0, _p)
try:
    sys.stdout.reconfigure(encoding="utf-8")
except Exception:
    pass

from probes.probe_round27_chat_hierarchy import free_port  # noqa: E402
from probes.probe_round29_daily_card import expanded_seed  # noqa: E402

VPS = (("desktop", {"width": 1280, "height": 800}),
       ("mobile", {"width": 390, "height": 844}))


def _png_rows(data: bytes):
    """解码 Playwright 非交错 8-bit PNG，返回 (w,h,channels,rows)。"""
    if data[:8] != b"\x89PNG\r\n\x1a\n":
        raise ValueError("not png")
    pos = 8
    idat = []
    width = height = color_type = None
    while pos < len(data):
        ln = struct.unpack(">I", data[pos:pos + 4])[0]
        typ = data[pos + 4:pos + 8]
        chunk = data[pos + 8:pos + 8 + ln]
        pos += 12 + ln
        if typ == b"IHDR":
            width, height, bit_depth, color_type, comp, filt, interlace = \
                struct.unpack(">IIBBBBB", chunk)
            if bit_depth != 8 or comp or filt or interlace:
                raise ValueError("unsupported png")
        elif typ == b"IDAT":
            idat.append(chunk)
        elif typ == b"IEND":
            break
    channels = {0: 1, 2: 3, 3: 1, 4: 2, 6: 4}[color_type]
    stride = width * channels
    raw = zlib.decompress(b"".join(idat))
    rows = []
    prev = bytearray(stride)
    off = 0
    bpp = channels
    for _y in range(height):
        ft = raw[off]
        off += 1
        cur = bytearray(raw[off:off + stride])
        off += stride
        for i in range(stride):
            a = cur[i - bpp] if i >= bpp else 0
            b = prev[i]
            c = prev[i - bpp] if i >= bpp else 0
            if ft == 1:
                cur[i] = (cur[i] + a) & 255
            elif ft == 2:
                cur[i] = (cur[i] + b) & 255
            elif ft == 3:
                cur[i] = (cur[i] + ((a + b) // 2)) & 255
            elif ft == 4:
                p = a + b - c
                pa, pb, pc = abs(p - a), abs(p - b), abs(p - c)
                pr = a if pa <= pb and pa <= pc else (b if pb <= pc else c)
                cur[i] = (cur[i] + pr) & 255
        rows.append(cur)
        prev = cur
    return width, height, channels, rows


def _crop_std(rows, channels, width, height, rect):
    x0 = max(0, int(rect["x"] + 7))
    y0 = max(0, int(rect["y"] + 7))
    x1 = min(width, int(rect["x"] + rect["width"] - 7))
    y1 = min(height, int(rect["y"] + rect["height"] - 7))
    if x1 <= x0 or y1 <= y0:
        return 0.0
    vals = []
    # 隔像素采样足够识别“整卡空白”与“有文字/图片/边框”的差异。
    for y in range(y0, y1, 2):
        row = rows[y]
        for x in range(x0, x1, 2):
            base = x * channels
            if channels >= 3:
                vals.append((row[base] + row[base + 1] + row[base + 2]) / 3)
            else:
                vals.append(row[base])
    if not vals:
        return 0.0
    mean = sum(vals) / len(vals)
    return (sum((v - mean) ** 2 for v in vals) / len(vals)) ** 0.5


def main() -> int:
    try:
        from playwright.sync_api import sync_playwright
    except ImportError:
        print("probe_round45_theme_home_reveal SKIP-ENV: playwright 未安装")
        return 2
    app_port = next((p for p in range(8845, 8875) if free_port(p)), None)
    if app_port is None:
        print("probe_round45_theme_home_reveal SKIP-ENV: 无空闲端口")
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
            print("probe_round45_theme_home_reveal SKIP-ENV: 服务未就绪")
            return 2
        base = f"http://127.0.0.1:{app_port}"
        with sync_playwright() as pw:
            browser = pw.chromium.launch()
            for label, vp in VPS:
                ctx = browser.new_context(viewport=vp, service_workers="block")
                ctx.add_init_script(expanded_seed())
                page = ctx.new_page()
                errors: list[str] = []
                page.on("pageerror", lambda e: errors.append(str(e)))
                page.goto(base, wait_until="domcontentloaded")
                page.wait_for_timeout(1000)

                initial = page.evaluate(r"""() => ({
                  visible:[...document.querySelectorAll('#funcGrid .func-card')]
                    .filter(c=>getComputedStyle(c).display!=='none').map(c=>c.dataset.view),
                  hidden:[...document.querySelectorAll('#funcGrid .func-card.func-more')]
                    .filter(c=>getComputedStyle(c).display==='none').length,
                  ox:document.documentElement.scrollWidth-document.documentElement.clientWidth
                })""")
                print(label, "home initial", json.dumps(initial, ensure_ascii=False))
                if initial["visible"] != ["renge", "tarot", "bazi", "huangli", "chat"] or \
                        initial["hidden"] != 13 or initial["ox"] > 0:
                    failures.append(f"{label} 默认五卡/次级隐藏/横溢回归：{initial}")

                # DOM click 避免 Playwright 自动滚动污染像素坐标；仍是真实 click 事件。
                page.evaluate("document.querySelector('#funcMoreBtn').click()")
                immediate = page.evaluate(r"""() => [...document.querySelectorAll('#funcGrid .func-card')]
                  .filter(c=>getComputedStyle(c).display!=='none').map(c=>{
                    const cs=getComputedStyle(c),r=c.getBoundingClientRect();
                    return {view:c.dataset.view,op:cs.opacity,transform:cs.transform,
                            animation:cs.animationName,x:r.x,y:r.y,w:r.width,h:r.height};
                  })""")
                print(label, "expanded immediate", json.dumps(immediate[:10], ensure_ascii=False))
                if len(immediate) != 18:
                    failures.append(f"{label} 展开卡数回归：{len(immediate)}")
                bad = [c for c in immediate if c["op"] != "1" or c["transform"] != "none" or
                       c["animation"] != "none"]
                if bad:
                    failures.append(f"{label} 展开第一帧仍有透明/位移动画：{bad[:6]}")

                page.evaluate("""
                  const g=document.querySelector('#funcGrid'),y=g.getBoundingClientRect().top+scrollY-70;
                  scrollTo(0,Math.max(0,y));
                """)
                page.wait_for_timeout(80)

                # 初始 aa 后连续切 dark/system/aa；每个状态都在 80ms 近即时点截图，
                # 防止“展开/切主题第一帧整行透明”只靠稳定后 computed style 漏掉。
                for step in range(4):
                    if step:
                        page.evaluate("document.querySelector('#themeToggle').click()")
                        page.wait_for_timeout(80)
                    state = page.evaluate(r"""() => {
                      const cards=[...document.querySelectorAll('#funcGrid .func-card')]
                        .filter(c=>getComputedStyle(c).display!=='none');
                      const firstY=cards[0].getBoundingClientRect().y;
                      const row=cards.filter(c=>Math.abs(c.getBoundingClientRect().y-firstY)<2)
                        .map(c=>{const r=c.getBoundingClientRect();return {
                          view:c.dataset.view,x:r.x,y:r.y,width:r.width,height:r.height,
                          op:getComputedStyle(c).opacity,transform:getComputedStyle(c).transform,
                          animation:getComputedStyle(c).animationName}});
                      return {theme:localStorage.getItem('uiTheme')||'aa',
                              effective:document.documentElement.getAttribute('data-theme')||'aa',
                              row,ox:document.documentElement.scrollWidth-document.documentElement.clientWidth};
                    }""")
                    shot = page.screenshot(type="png")
                    width, height, channels, rows = _png_rows(shot)
                    stats = [_crop_std(rows, channels, width, height, r) for r in state["row"]]
                    print(label, "theme step", step, state["theme"], state["effective"],
                          json.dumps({"views": [r["view"] for r in state["row"]],
                                      "std": [round(s, 1) for s in stats]}, ensure_ascii=False))
                    if state["ox"] > 0:
                        failures.append(f"{label} 主题步{step} 横向溢出：{state['ox']}")
                    if not state["row"]:
                        failures.append(f"{label} 主题步{step} 第一行缺失")
                    for r, std in zip(state["row"], stats):
                        if r["op"] != "1" or r["transform"] != "none" or r["animation"] != "none":
                            failures.append(f"{label} 主题步{step} {r['view']} 动画状态回归：{r}")
                        if std < 4.0:
                            failures.append(f"{label} 主题步{step} {r['view']} 截图像素近似空白：std={std:.2f}")

                # 卡片不仅要被绘制，键盘入口也必须仍可用。
                page.evaluate("document.querySelector('#funcGrid .func-card[data-view=\"renge\"]').focus()")
                page.keyboard.press("Enter")
                page.wait_for_timeout(300)
                active = page.evaluate("document.querySelector('#view-renge')?.classList.contains('active')")
                if not active:
                    failures.append(f"{label} 第一行功能卡键盘打开回归")
                if errors:
                    failures.append(f"{label} JS 错误：{errors}")
                ctx.close()
            browser.close()
    finally:
        srv.terminate()
        try:
            srv.wait(timeout=8)
        except Exception:
            srv.kill()
    if failures:
        print("probe_round45_theme_home_reveal FAIL")
        for f in failures:
            print(" -", f)
        return 1
    print("probe_round45_theme_home_reveal PASS")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
