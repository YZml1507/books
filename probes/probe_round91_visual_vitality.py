#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""R91 视觉活力/低干扰动效回归。

判据：
1. 环境光只做两团 transform/opacity 慢呼吸；reduced-motion 下完全静止。
2. ≤560px 首层宫格有模块色浅洗层，次级玩法展开后仍是不染色的全宽文本行。
3. 移动端按压是用户触发的图标微反馈；桌面大卡不被移动洗层污染。
4. Round90 宫格几何、深色、零横向溢出和无 JS 错误保持。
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
    ("mobile390", {"width": 390, "height": 844}, "", "no-preference"),
    ("narrow320", {"width": 320, "height": 568}, "", "no-preference"),
    ("narrow280", {"width": 280, "height": 568}, "", "no-preference"),
    ("boundary561", {"width": 561, "height": 700}, "", "no-preference"),
    ("desktop1280", {"width": 1280, "height": 800}, "", "no-preference"),
    ("mobile390-dark", {"width": 390, "height": 844}, "dark", "no-preference"),
    ("mobile390-reduced", {"width": 390, "height": 844}, "", "reduce"),
)
PRIMARY = ["renge", "tarot", "bazi", "huangli", "chat"]


def seed(theme=""):
    js = rich_seed(False)
    if theme:
        js += "\nlocalStorage.setItem('uiTheme','%s');" % theme
    return js


def main() -> int:
    try:
        from playwright.sync_api import sync_playwright
    except ImportError:
        print("probe_round91_visual_vitality SKIP-ENV: playwright 未安装")
        return 2
    app_port = next((p for p in range(9476, 9515) if free_port(p)), None)
    if app_port is None:
        print("probe_round91_visual_vitality SKIP-ENV: 无空闲端口")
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
            print("probe_round91_visual_vitality SKIP-ENV: 服务未就绪")
            return 2
        base = f"http://127.0.0.1:{app_port}"

        audit = r"""() => {
          const q=s=>document.querySelector(s);
          const R=e=>{if(!e)return null;const r=e.getBoundingClientRect();return{x:r.x,y:r.y,b:r.bottom,w:r.width,h:r.height}};
          const item=e=>{
            const cs=getComputedStyle(e), badge=e.querySelector('.func-icon-badge,.fmb-icon');
            const r=R(e);
            return {...r,view:e.dataset.view||'more',bg:cs.backgroundImage,border:cs.borderTopColor,
              shadow:cs.boxShadow,badgeTransition:badge?getComputedStyle(badge).transitionProperty:''};
          };
          const glow=q('.page-glow');
          return {
            ox:document.documentElement.scrollWidth-document.documentElement.clientWidth,
            a:getComputedStyle(glow,'::before').animationName,
            ad:getComputedStyle(glow,'::before').animationDuration,
            b:getComputedStyle(glow,'::after').animationName,
            bd:getComputedStyle(glow,'::after').animationDuration,
            glowDisplay:getComputedStyle(glow).display,
            items:[...document.querySelectorAll('#funcGrid>.func-card:not(.func-more),#funcMoreBtn')].map(item),
            first:R(q('.func-card[data-view="renge"]')),
            nav:R(q('#bottomNav')),
            theme:document.documentElement.dataset.theme||'light'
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
                page.wait_for_timeout(1200)
                d = page.evaluate(audit)
                mobile = vp["width"] <= 560
                if d["ox"] > 0:
                    failures.append(f"{label} 横向溢出 {d['ox']}")
                if motion == "reduce":
                    if d["a"] != "none" or d["b"] != "none":
                        failures.append(f"{label} reduced-motion 环境光未静止：{d['a']}/{d['b']}")
                else:
                    if d["a"] != "pageGlowDriftA" or d["b"] != "pageGlowDriftB":
                        failures.append(f"{label} 环境光动画未接线：{d['a']}/{d['b']}")
                    if d["ad"] not in ("38s", "38.0s") or d["bd"] not in ("48s", "48.0s"):
                        failures.append(f"{label} 环境光时长漂移：{d['ad']}/{d['bd']}")
                if len(d["items"]) != 6:
                    failures.append(f"{label} 首层入口数量回归：{len(d['items'])}")
                    continue
                if mobile:
                    for it in d["items"]:
                        if "linear-gradient" not in it["bg"]:
                            failures.append(f"{label} 首层宫格缺少模块色浅洗层：{it}")
                        if it["badgeTransition"] == "":
                            failures.append(f"{label} 图标微反馈 transition 缺失：{it}")
                        if it["b"] >= d["nav"]["y"] - 1:
                            failures.append(f"{label} 宫格压到底部导航：{it} nav={d['nav']}")
                else:
                    if "linear-gradient" in d["items"][0]["bg"]:
                        failures.append(f"{label} 桌面大卡被移动洗层污染：{d['items'][0]}")

                # 展开的次级玩法仍是高检索效率白底文本行，不随首层染色。
                page.focus("#funcMoreBtn")
                page.keyboard.press("Enter")
                page.wait_for_timeout(220)
                opened = page.evaluate(r"""() => {
                  const row=document.querySelector('#funcGrid>.func-card.func-more[data-view="taohua"]');
                  const cs=getComputedStyle(row), r=row.getBoundingClientRect();
                  return {count:[...document.querySelectorAll('#funcGrid>.func-card')].filter(e=>e.checkVisibility()).length,
                    bg:cs.backgroundImage,w:r.width,h:r.height,gridW:document.getElementById('funcGrid').getBoundingClientRect().width,
                    ox:document.documentElement.scrollWidth-document.documentElement.clientWidth};
                }""")
                if opened["count"] != 18:
                    failures.append(f"{label} 展开 18 入口完整性回归：{opened}")
                if mobile and ("linear-gradient" in opened["bg"] or abs(opened["w"] - opened["gridW"]) > 2):
                    failures.append(f"{label} 次级文本行被首层洗层/宫格污染：{opened}")
                if opened["ox"] > 0:
                    failures.append(f"{label} 展开态横向溢出 {opened['ox']}")

                # 按压反馈是真用户触发：桌面 mouse down 也能测，窄屏用 touchscreen 语义等价。
                if mobile and motion != "reduce":
                    page.keyboard.press("Enter")
                    page.wait_for_timeout(120)
                    box = page.locator('.func-card[data-view="renge"]').bounding_box()
                    page.mouse.move(box["x"] + box["width"] / 2, box["y"] + box["height"] / 2)
                    page.mouse.down()
                    pressed = page.evaluate(r"""() => getComputedStyle(document.querySelector('.func-card[data-view="renge"] .func-icon-badge')).transform""")
                    page.mouse.up()
                    if pressed == "none":
                        failures.append(f"{label} 按压图标微反馈未触发：{pressed}")
                if motion == "reduce":
                    pressed = page.evaluate(r"""() => getComputedStyle(document.querySelector('.func-card[data-view="renge"] .func-icon-badge')).transitionDuration""")
                    if pressed not in ("0s", "0.0s"):
                        failures.append(f"{label} reduced-motion 图标 transition 未停用：{pressed}")

                # legacy 回滚下装饰层整体消失，避免新灯光漏进旧视觉。
                legacy = page.evaluate(r"""() => {
                  document.documentElement.dataset.theme='legacy';
                  return {glow:getComputedStyle(document.querySelector('.page-glow')).display,
                    tileBg:getComputedStyle(document.querySelector('.func-card[data-view="renge"]')).backgroundImage};
                }""")
                if legacy["glow"] != "none":
                    failures.append(f"{label} legacy 下 page-glow 未隐藏：{legacy}")
                if mobile and legacy["tileBg"] != "none":
                    failures.append(f"{label} legacy 下宫格洗层未回滚：{legacy}")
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
        print("probe_round91_visual_vitality FAIL")
        for f in failures:
            print(" -", f)
        return 1
    print("probe_round91_visual_vitality PASS mobile/narrow/boundary/desktop/dark/reduced-motion")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
