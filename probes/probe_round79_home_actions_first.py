#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""R79 回访首页行动优先回归。

判据：
1. 已建档 360–560px 移动回访用户的轻量「今天想看点什么」快捷层物理移到礼物卡前；完整功能宫格留在礼物后。桌面、未建档首访和 ≤359px 小屏不重排。
2. mini-compact 回访态五个 scene-chip 不再隐藏；次级玩法仍由「更多玩法」渐进披露。
3. ≤560px 功能首层在 R90 后是 3×2 服务宫格；R208 起它不再因“完整进首屏”而把第一签压出去，几何改进由 R208 探针钉住。
4. 键盘展开更多玩法后次级入口出现；无横向溢出、无页面 JS 错误，深色不回退。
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
    ("desktop1280", {"width": 1280, "height": 800}, ""),
    ("mobile390", {"width": 390, "height": 844}, ""),
    ("narrow320", {"width": 320, "height": 568}, ""),
    ("mobile390-dark", {"width": 390, "height": 844}, "dark"),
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
        print("probe_round79_home_actions_first SKIP-ENV: playwright 未安装")
        return 2
    app_port = next((p for p in range(9360, 9395) if free_port(p)), None)
    if app_port is None:
        print("probe_round79_home_actions_first SKIP-ENV: 无空闲端口")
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
            print("probe_round79_home_actions_first SKIP-ENV: 服务未就绪")
            return 2
        base = f"http://127.0.0.1:{app_port}"

        audit = r"""() => {
          const q=s=>document.querySelector(s);
          const R=s=>{const e=q(s);if(!e)return null;const r=e.getBoundingClientRect();return {y:r.y,b:r.bottom,h:r.height,w:r.width,display:getComputedStyle(e).display,vis:e.checkVisibility()};};
          const main=q('#homeMain'), gift=q('#homeMain > .home-gift'), acts=q('#homeMain > .ia-group[data-group="ask"]'), quick=q('#homeQuick');
          const cards={};['renge','tarot','bazi','huangli','chat','taohua'].forEach(v=>cards[v]=R(`.func-card[data-view="${v}"]`));
          const kids=main?[...main.children]:[];
          return {
            ox:document.documentElement.scrollWidth-document.documentElement.clientWidth,
            theme:document.documentElement.dataset.theme||'',vw:innerWidth,
            actionsFirst:main?.classList.contains('home-actions-first')||false,
            kids:kids.map(e=>e.className||e.id).slice(0,7),
            quickBeforeGift:!!(quick&&gift&&kids.indexOf(quick)>=0&&kids.indexOf(quick)<kids.indexOf(gift)),
            actsAfterGift:!!(acts&&gift&&kids.indexOf(acts)>kids.indexOf(gift)),
            quickInsideActs:!!(acts&&quick&&quick.parentElement===acts),
            domActsBeforeGift:!!(gift&&acts&&(gift.compareDocumentPosition(acts)&2)),
            scene:R('.scene-bar'),
            chips:[...document.querySelectorAll('.scene-chip')].map(e=>({vis:e.checkVisibility(),text:e.innerText})),
            cards, more:R('#funcMoreBtn'), nav:R('#bottomNav'), daily:R('.daily-card'),
            visible:[...document.querySelectorAll('#funcGrid > .func-card')].filter(e=>e.checkVisibility()).map(e=>e.dataset.view),
            gridDisplay:getComputedStyle(q('#funcGrid')).display,
            firstIcon:q('.func-card[data-view="renge"] .func-icon-badge use')?.getAttribute('href')||''
          };
        }"""

        with sync_playwright() as pw:
            browser = pw.chromium.launch()
            for label, vp, theme in VPS:
                ctx = browser.new_context(viewport=vp, service_workers="block")
                ctx.add_init_script(seed(theme))
                page = ctx.new_page()
                errors: list[str] = []
                page.on("pageerror", lambda e: errors.append(str(e)))
                page.goto(base + "/", wait_until="domcontentloaded")
                page.wait_for_timeout(1500)
                d = page.evaluate(audit)
                mobile = vp["width"] <= 560
                quick_first = 360 <= vp["width"] <= 560
                if d["ox"] > 0:
                    failures.append(f"{label} 横向溢出 {d['ox']}")
                if d["actionsFirst"] != quick_first:
                    failures.append(f"{label} 快捷层前移触发口径不对：{d['actionsFirst']} kids={d['kids']}")
                if d["quickBeforeGift"] != quick_first:
                    failures.append(f"{label} homeQuick/礼物顺序不对：{d['kids']}")
                if quick_first:
                    if not d["actsAfterGift"] or d["domActsBeforeGift"] or d["quickInsideActs"]:
                        failures.append(f"{label} 功能宫格未留在礼物后：{d['kids']}")
                else:
                    if not d["quickInsideActs"] or d["domActsBeforeGift"]:
                        failures.append(f"{label} 非前移态结构回退：{d['kids']}")
                if not d["scene"]["vis"] or len(d["chips"]) != 5 or any(not c["vis"] for c in d["chips"]):
                    failures.append(f"{label} scene-bar 未恢复直出：{d['scene']} {d['chips']}")
                if d["visible"] != PRIMARY:
                    failures.append(f"{label} 收合态主入口变化：{d['visible']}")
                if d["cards"]["taohua"]["vis"]:
                    failures.append(f"{label} 次级玩法未收合：{d['cards']['taohua']}")
                if d["firstIcon"] != "#i-feat-elements":
                    failures.append(f"{label} 本地 SVG 徽章丢失：{d['firstIcon']}")
                if mobile:
                    for name in PRIMARY[:-1]:
                        c = d["cards"][name]
                        if not c or c["w"] < 44 or not (44 <= c["h"] <= 96):
                            failures.append(f"{label} {name} 移动宫格触控尺寸回归：{c}")
                else:
                    if d["gridDisplay"] != "grid" or d["cards"]["renge"]["h"] < 100:
                        failures.append(f"{label} 桌面卡片网格被移动列表污染：{d['gridDisplay']} {d['cards']['renge']}")
                # 键盘展开：次级入口仍由更多玩法控制，且按钮保留在次级卡前。
                page.focus("#funcMoreBtn")
                page.keyboard.press("Enter")
                page.wait_for_timeout(220)
                opened = page.evaluate(r"""() => ({
                  open:document.getElementById('funcGrid').classList.contains('more-open'),
                  aria:document.getElementById('funcMoreBtn').getAttribute('aria-expanded'),
                  visible:[...document.querySelectorAll('#funcGrid > .func-card')].filter(e=>e.checkVisibility()).map(e=>e.dataset.view),
                  kids:[...document.querySelector('#funcGrid').children].map(e=>e.id==='funcMoreBtn'?'BUTTON':e.dataset.view),
                  tao:document.querySelector('.func-card[data-view="taohua"]').getBoundingClientRect().y,
                  btn:document.getElementById('funcMoreBtn').getBoundingClientRect().bottom,
                  ox:document.documentElement.scrollWidth-document.documentElement.clientWidth
                })""")
                if not opened["open"] or opened["aria"] != "true" or "taohua" not in opened["visible"]:
                    failures.append(f"{label} 键盘展开更多玩法失败：{opened}")
                if opened["kids"].index("BUTTON") > opened["kids"].index("taohua"):
                    failures.append(f"{label} 更多玩法按钮 DOM 顺序回归：{opened['kids']}")
                if mobile and opened["tao"] < opened["btn"] - 1:
                    failures.append(f"{label} 展开后次级入口视觉顺序回归：{opened}")
                if opened["ox"] > 0:
                    failures.append(f"{label} 展开后横向溢出 {opened['ox']}")
                if errors:
                    failures.append(f"{label} 页面 JS 错误：" + " | ".join(errors[:3]))
                ctx.close()

            # 未建档首访：仍保留礼物/生日引导优先，不触发行动优先重排。
            ctx = browser.new_context(viewport={"width": 390, "height": 844}, service_workers="block")
            ctx.add_init_script("localStorage.setItem('xmguest','1');")
            page = ctx.new_page()
            errors = []
            page.on("pageerror", lambda e: errors.append(str(e)))
            page.goto(base + "/", wait_until="domcontentloaded")
            page.wait_for_timeout(1200)
            first = page.evaluate(r"""() => {
              const main=document.querySelector('#homeMain'),gift=document.querySelector('#homeMain > .home-gift'),acts=document.querySelector('#homeMain > .ia-group[data-group="ask"]');
              return {actionsFirst:main.classList.contains('home-actions-first'),kids:[...main.children].map(e=>e.className||e.id).slice(0,6),
                domActsBeforeGift:!!(gift&&acts&&(gift.compareDocumentPosition(acts)&2))};
            }""")
            if first["actionsFirst"] or first["domActsBeforeGift"]:
                failures.append(f"未建档首访被误重排：{first}")
            if errors:
                failures.append("first-run 页面 JS 错误：" + " | ".join(errors[:3]))
            ctx.close()
            browser.close()
    finally:
        srv.terminate()
        try:
            srv.wait(timeout=5)
        except subprocess.TimeoutExpired:
            srv.kill()

    if failures:
        print("probe_round79_home_actions_first FAIL")
        for f in failures:
            print(" -", f)
        return 1
    print("probe_round79_home_actions_first PASS desktop/mobile/narrow/dark/first-run")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
