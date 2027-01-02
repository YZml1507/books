"""probe_round30_tarot_checkin_grid.py — 第三十轮今日牌与四签网格闸。

用户可见口径：
  1. 今日牌的牌面、题名与「牌意/抽三张」是一组邻近信息，不再被大空白拆开。
  2. 窄屏今日牌是媒体+文本+动作两行网格，缩略牌 40×64，可点展开牌意。
  3. 四张扣牌签不吃全局按钮 margin，2×2 行距恢复 8px，牌背等高。
  4. 桌面四签不再拉成超长扁条；抽签/锁定交互不回归，mini-compact 仍紧凑。

退出码：0 全绿；1 有回归；2 环境不可用。
"""
from __future__ import annotations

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
from probes.probe_round29_daily_card import expanded_seed  # noqa: E402


def rect_script() -> str:
    return """() => {
      const q=s=>document.querySelector(s);
      const qa=s=>Array.from(document.querySelectorAll(s));
      const R=n=>{if(!n)return null;const r=n.getBoundingClientRect();
        return {x:r.x,y:r.y,w:r.width,h:r.height,t:r.top,b:r.bottom,r:r.right,cx:r.x+r.width/2};};
      const tarot=q('#dailyTarot'),text=q('.dc-text'),acts=q('.dc-acts'),thumb=q('.dc-thumb');
      const checkin=q('#dailyCheckin'),optsWrap=q('.daily-checkin .checkin-opts');
      const opts=qa('.checkin-opt').map(n=>({...R(n),mt:parseFloat(getComputedStyle(n).marginTop),cls:n.className}));
      return {
        tarotDisplay:getComputedStyle(tarot).display,
        tarot:R(tarot),text:R(text),acts:R(acts),thumb:R(thumb),
        checkin:R(checkin),optsWrap:R(optsWrap),opts,
        overflowX:document.documentElement.scrollWidth>document.documentElement.clientWidth
      };
    }"""


def main() -> int:
    try:
        from playwright.sync_api import sync_playwright
    except ImportError:
        print("probe_round30_tarot_checkin_grid SKIP-ENV: playwright 未安装")
        return 2
    app_port = next((p for p in range(8785, 8815) if free_port(p)), None)
    if app_port is None:
        print("probe_round30_tarot_checkin_grid SKIP-ENV: 无空闲端口")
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
            print("probe_round30_tarot_checkin_grid SKIP-ENV: 服务未就绪")
            return 2
        base = f"http://127.0.0.1:{app_port}"
        with sync_playwright() as pw:
            browser = pw.chromium.launch()
            for label, vp in (("desktop", {"width": 1280, "height": 800}),
                              ("mobile844", {"width": 390, "height": 844}),
                              ("narrow568", {"width": 320, "height": 568})):
                ctx = browser.new_context(viewport=vp)
                ctx.add_init_script(expanded_seed())
                page = ctx.new_page()
                errors: list[str] = []
                page.on("pageerror", lambda e: errors.append(str(e)))
                page.goto(base, wait_until="domcontentloaded")
                page.wait_for_timeout(1400)
                # R209：今日牌默认在次级收纳里；本探针测的是用户展开后的牌行几何。
                page.evaluate("() => { const d=document.getElementById('dailyExtras'); if (d) d.open=true; }")
                page.wait_for_timeout(120)
                v = page.evaluate(rect_script())
                print(label, v)
                if errors:
                    failures.append(f"{label} 页面 JS 错误：{errors}")
                if v["overflowX"]:
                    failures.append(f"{label} 横向溢出")
                if label == "desktop":
                    if v["tarotDisplay"] != "flex":
                        failures.append(f"{label} 桌面今日牌应保留 flex：{v['tarotDisplay']}")
                    if v["thumb"]["w"] != 32 or v["thumb"]["h"] != 52:
                        failures.append(f"{label} 桌面缩略牌尺寸被误改：{v['thumb']}")
                    if v["text"]["w"] > 330:
                        failures.append(f"{label} 桌面文本仍吃掉整行：{v['text']}")
                    gap = v["acts"]["x"] - v["text"]["r"]
                    if not (0 <= gap <= 16):
                        failures.append(f"{label} 桌面动作未贴近文本，gap={gap}: {v}")
                    if not (500 <= v["optsWrap"]["w"] <= 530):
                        failures.append(f"{label} 桌面四签未限宽：{v['optsWrap']}")
                    if abs(v["optsWrap"]["cx"] - v["checkin"]["cx"]) > 3:
                        failures.append(f"{label} 桌面四签未居中：{v}")
                else:
                    if v["tarotDisplay"] != "grid":
                        failures.append(f"{label} 移动今日牌未成网格：{v['tarotDisplay']}")
                    if v["thumb"]["w"] != 40 or v["thumb"]["h"] != 64:
                        failures.append(f"{label} 移动缩略牌尺寸异常：{v['thumb']}")
                    if abs(v["acts"]["x"] - v["text"]["x"]) > 1 or v["acts"]["t"] < v["text"]["b"] - 1:
                        failures.append(f"{label} 移动动作未与文本同列相邻：{v}")
                    # 320px 窄机题名会按字体自然折成两行；不为了压高度
                    # 隐藏关键词。390px 常见机应仍保持单行紧凑。
                    limit = 76 if v["tarot"]["w"] > 300 else 96
                    if v["tarot"]["h"] > limit:
                        failures.append(f"{label} 今日牌行过高：{v['tarot']['h']}")
                heights = [o["h"] for o in v["opts"]]
                if len(v["opts"]) != 4 or any(o["mt"] != 0 for o in v["opts"]):
                    failures.append(f"{label} 四签继承 margin 未清：{v['opts']}")
                # R176：窄屏首签要完整露出，320px 牌背收紧为 62px；
                # 其他视口仍保持 66px。关键不变量是四张同档等高。
                expected_h = 62 if label == "narrow568" else 66
                if any(abs(h - expected_h) > 0.6 for h in heights):
                    failures.append(f"{label} 扣牌高度未统一：{heights}")
                if len(v["opts"]) == 4:
                    row_gap = v["opts"][2]["y"] - v["opts"][0]["b"]
                    if abs(row_gap - 8) > 0.6:
                        failures.append(f"{label} 四签行距未恢复 8px：{row_gap}")
                    if abs(v["opts"][0]["y"] - v["opts"][1]["y"]) > 1 or \
                            abs(v["opts"][2]["y"] - v["opts"][3]["y"]) > 1:
                        failures.append(f"{label} 四签同一行未对齐：{v['opts']}")

                if label == "mobile844":
                    page.evaluate("() => document.getElementById('tarotPeekBtn').click()")
                    page.wait_for_timeout(160)
                    expanded = page.evaluate("""() => {
                      const card=document.getElementById('tarotCard');
                      return {hidden:card.hidden,prev:card.previousElementSibling&&card.previousElementSibling.id,
                        text:card.textContent.length};
                    }""")
                    if expanded["hidden"] or expanded["prev"] != "dailyTarot" or expanded["text"] < 12:
                        failures.append(f"牌意展开/邻接关系回归：{expanded}")
                    page.evaluate("() => document.querySelector('.checkin-opt').click()")
                    page.wait_for_timeout(260)
                    state = page.evaluate("""() => ({
                      picked:document.querySelectorAll('.checkin-opt.picked').length,
                      locked:document.querySelectorAll('.checkin-opt.ck-lock').length,
                      backs:document.querySelectorAll('.checkin-opt.ck-back').length
                    })""")
                    if state != {"picked": 1, "locked": 3, "backs": 0}:
                        failures.append(f"抽签/锁定交互回归：{state}")
                ctx.close()

            ctx = browser.new_context(viewport={"width": 390, "height": 844})
            ctx.add_init_script(rich_seed(with_event=False))
            page = ctx.new_page()
            page.goto(base, wait_until="domcontentloaded")
            page.wait_for_timeout(1100)
            mini = page.evaluate("""() => ({
              cls:document.querySelector('.daily-card').className,
              tarotDisplay:getComputedStyle(document.getElementById('dailyTarot')).display,
              margins:Array.from(document.querySelectorAll('.checkin-opt')).map(n=>getComputedStyle(n).marginTop)
            })""")
            print("mini-compact", mini)
            if "mini-compact" not in mini["cls"] or mini["tarotDisplay"] != "none":
                failures.append(f"mini-compact 紧凑摘要回归：{mini}")
            if any(m != "0px" for m in mini["margins"]):
                failures.append(f"mini-compact 四签 margin 异常：{mini}")
            ctx.close()
            browser.close()
    finally:
        srv.terminate()
        try:
            srv.wait(timeout=5)
        except subprocess.TimeoutExpired:
            srv.kill()
    if failures:
        print("probe_round30_tarot_checkin_grid FAIL")
        for f in failures:
            print(" -", f)
        return 1
    print("probe_round30_tarot_checkin_grid PASS")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
