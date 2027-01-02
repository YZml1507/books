"""probe_round29_daily_card.py — 第二十九轮首页日卡移动构图闸。

用户可见口径：
  1. 窄屏展开日卡不再让小熊插图独占一行，今日能量与插图并排。
  2. 感情/做事/钱袋、能量与咒语图标走本地 SVG，不依赖系统 emoji。
  3. 三维读数不再排成 2+1 孤儿行；星级降级为能量数字的辅证。
  4. 桌面构图与 mini-compact 未拆礼摘要不回归。

退出码：0 全绿；1 有回归；2 环境不可用。
"""
from __future__ import annotations

import datetime as dt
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


def expanded_seed() -> str:
    today = dt.date.today().isoformat()
    return rich_seed(with_event=False) + "\n" + (
        "localStorage.setItem('dailyRevealed:" + today + "','1');"
    )


def main() -> int:
    try:
        from playwright.sync_api import sync_playwright
    except ImportError:
        print("probe_round29_daily_card SKIP-ENV: playwright 未安装")
        return 2
    app_port = next((p for p in range(8785, 8815) if free_port(p)), None)
    if app_port is None:
        print("probe_round29_daily_card SKIP-ENV: 无空闲端口")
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
            print("probe_round29_daily_card SKIP-ENV: 服务未就绪")
            return 2
        base = f"http://127.0.0.1:{app_port}"
        with sync_playwright() as pw:
            browser = pw.chromium.launch()
            for label, vp in (("desktop", {"width": 1280, "height": 800}),
                              ("mobile844", {"width": 390, "height": 844}),
                              ("mobile667", {"width": 390, "height": 667}),
                              ("narrow568", {"width": 320, "height": 568})):
                ctx = browser.new_context(viewport=vp)
                ctx.add_init_script(expanded_seed())
                page = ctx.new_page()
                errors: list[str] = []
                page.on("pageerror", lambda e: errors.append(str(e)))
                page.goto(base, wait_until="domcontentloaded")
                page.wait_for_timeout(1400)
                # R209：咒语/今日牌/星运默认收纳；本探针测的是展开后的视觉几何。
                page.evaluate("() => { const d=document.getElementById('dailyExtras'); if (d) d.open=true; }")
                page.wait_for_timeout(120)
                visual = page.evaluate("""() => {
                  const q=s=>document.querySelector(s);
                  const qa=s=>Array.from(document.querySelectorAll(s));
                  const R=n=>{if(!n)return null;const r=n.getBoundingClientRect();
                    return {x:r.x,y:r.y,w:r.width,h:r.height,t:r.top,b:r.bottom,r:r.right};};
                  const main=q('.daily-main'),lv=q('.daily-level'),copy=q('.daily-copy');
                  const hero=q('.daily-hero-lines'),flow=q('.daily-flow-lines');
                  const score=q('#dailyScore'),dims=q('#dailyDims'),stars=q('#dailyStars');
                  const checkin=q('#dailyCheckin');
                  const bars=qa('.dim-bar').map(n=>R(n));
                  const use=(sel)=>{const n=document.querySelector(sel);
                    return n?n.getAttribute('href'):'';};
                  return {
                    iw:innerWidth,
                    mainDisplay:getComputedStyle(main).display,
                    copyDisplay:getComputedStyle(copy).display,
                    main:R(main),lv:R(lv),hero:R(hero),flow:R(flow),score:R(score),dims:R(dims),stars:R(stars),checkin:R(checkin),
                    bars,
                    dimGrid:getComputedStyle(dims).display,
                    dimUses:qa('.dim-ic use').map(n=>n.getAttribute('href')),
                    dimIconText:qa('.dim-ic').map(n=>n.textContent),
                    energyUse:use('.energy-icon use'),mantraUse:use('.mantra-icon use'),
                    starFont:getComputedStyle(stars).fontSize,
                    starLine:getComputedStyle(stars).lineHeight,
                    overflowX:document.documentElement.scrollWidth>document.documentElement.clientWidth,
                    levelImg:!!lv.querySelector('img')
                  };
                }""")
                print(label, visual)
                if errors:
                    failures.append(f"{label} 页面 JS 错误：{errors}")
                if visual["overflowX"]:
                    failures.append(f"{label} 日卡横向溢出")
                if not visual["levelImg"]:
                    failures.append(f"{label} 小熊场景图缺失：{visual}")
                if label == "desktop":
                    if visual["mainDisplay"] != "flex":
                        failures.append(f"{label} 桌面 daily-main 不应改 grid：{visual['mainDisplay']}")
                    if not (visual["score"]["x"] > visual["lv"]["r"] and
                            visual["lv"]["t"] >= visual["main"]["t"] and
                            visual["lv"]["b"] <= visual["main"]["b"]):
                        failures.append(f"{label} 桌面插图/文本分栏关系回归：{visual}")
                    if visual["starFont"] != "28px":
                        failures.append(f"{label} 桌面星级被误缩小：{visual['starFont']}")
                else:
                    if visual["mainDisplay"] != "grid" or visual["copyDisplay"] != "contents":
                        failures.append(f"{label} 移动日卡 grid/display:contents 未生效：{visual}")
                    if not (visual["score"]["x"] >= visual["lv"]["r"] + 8 and
                            visual["score"]["t"] < visual["lv"]["b"] and
                            visual["score"]["b"] > visual["lv"]["t"]):
                        failures.append(f"{label} 能量未填入插图右侧：{visual}")
                    if not (102 <= visual["lv"]["w"] <= 134 and
                            1.35 <= visual["lv"]["w"] / max(visual["lv"]["h"], 1) <= 1.65):
                        failures.append(f"{label} 移动插图尺寸/比例异常：{visual['lv']}")
                    if abs(visual["flow"]["x"] - visual["main"]["x"]) > 2 or \
                            abs(visual["flow"]["w"] - visual["main"]["w"]) > 2:
                        failures.append(f"{label} 次级内容未回到整行：{visual}")
                    if visual["dimGrid"] != "grid" or len(visual["bars"]) < 3:
                        failures.append(f"{label} 三维读数未成网格：{visual}")
                    else:
                        third = visual["bars"][2]
                        if third["w"] < visual["dims"]["w"] - 3:
                            failures.append(f"{label} 第三维未跨整行：{visual}")
                    if visual["starFont"] != "22px" or visual["starLine"] != "36px":
                        failures.append(f"{label} 星级未降级：{visual}")
                    # R176：daily-main 现在故意拥有「主答案→抽签→次要读数」
                    # 完整流，旧 560px 容器天花板已失去意义。真正要守的是
                    # quick win 在次要读数前，且不牺牲 R29 的 hero 并排。
                    if not (visual["checkin"] and visual["checkin"]["t"] < visual["flow"]["t"]):
                        failures.append(f"{label} 抽签 quick win 未排在次要读数前：{visual}")
                if visual["dimUses"] != ["#i-heart", "#i-briefcase", "#i-money"] or \
                        any(t.strip() for t in visual["dimIconText"]):
                    failures.append(f"{label} 三维图标未走本地 SVG：{visual}")
                if visual["energyUse"] != "#i-bolt" or visual["mantraUse"] != "#i-sparkle":
                    failures.append(f"{label} 能量/咒语 SVG 图标缺失：{visual}")
                ctx.close()

            ctx = browser.new_context(viewport={"width": 390, "height": 844})
            ctx.add_init_script(rich_seed(with_event=False))
            page = ctx.new_page()
            page.goto(base, wait_until="domcontentloaded")
            page.wait_for_timeout(1200)
            mini = page.evaluate("""() => {
              const q=s=>document.querySelector(s),R=n=>{const r=n.getBoundingClientRect();
                return {x:r.x,y:r.y,w:r.width,h:r.height,t:r.top,b:r.bottom};};
              return {cls:q('.daily-card').className,
                display:getComputedStyle(q('.daily-main')).display,
                lv:R(q('.daily-level')),copy:R(q('.daily-copy')),xm:R(q('.xm-say'))};
            }""")
            print("mini-compact", mini)
            if "mini-compact" not in mini["cls"] or mini["display"] != "flex":
                failures.append(f"mini-compact 未拆礼摘要布局异常：{mini}")
            if not (mini["lv"]["w"] <= 80 and mini["copy"]["t"] >= mini["lv"]["b"]):
                failures.append(f"mini-compact 摘要紧凑结构回归：{mini}")
            ctx.close()
            browser.close()
    finally:
        srv.terminate()
        try:
            srv.wait(timeout=5)
        except subprocess.TimeoutExpired:
            srv.kill()
    if failures:
        print("probe_round29_daily_card FAIL")
        for f in failures:
            print(" -", f)
        return 1
    print("probe_round29_daily_card PASS")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
