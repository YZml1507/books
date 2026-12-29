#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""R90 移动端首页服务宫格回归。

判据：
1. ≤560px 收合态首层是 3×2 服务宫格：五个主入口+更多玩法，不再是五行全宽紧行。
2. 320×568/280×568 六格都完整落在底部导航前；触控目标 ≥44px，短注不横向裁切。
3. 展开的 14 个次级玩法仍是全宽文本行并跟在更多按钮后；桌面大卡网格不受污染。
4. 键盘展开、点击直达、深色、无横向溢出和无页面 JS 错误保持。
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
    ("boundary561", {"width": 561, "height": 700}, ""),
    ("mobile560", {"width": 560, "height": 700}, ""),
    ("mobile390", {"width": 390, "height": 844}, ""),
    ("narrow320", {"width": 320, "height": 568}, ""),
    ("narrow280", {"width": 280, "height": 568}, ""),
    ("mobile390-dark", {"width": 390, "height": 844}, "dark"),
)
PRIMARY = ["renge", "tarot", "bazi", "huangli", "chat"]
SHORT = {
    "renge": "看你是哪型",
    "tarot": "抽一张看看",
    "bazi": "大白话解读",
    "huangli": "宜忌速查",
    "chat": "有心事来说",
}


def seed(theme=""):
    js = rich_seed(False)
    if theme:
        js += "\nlocalStorage.setItem('uiTheme','%s');" % theme
    return js


def main() -> int:
    try:
        from playwright.sync_api import sync_playwright
    except ImportError:
        print("probe_round90_mobile_home_service_grid SKIP-ENV: playwright 未安装")
        return 2
    app_port = next((p for p in range(9436, 9475) if free_port(p)), None)
    if app_port is None:
        print("probe_round90_mobile_home_service_grid SKIP-ENV: 无空闲端口")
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
            print("probe_round90_mobile_home_service_grid SKIP-ENV: 服务未就绪")
            return 2
        base = f"http://127.0.0.1:{app_port}"

        audit = r"""() => {
          const q=s=>document.querySelector(s);
          const R=e=>{if(!e)return null;const r=e.getBoundingClientRect();return{x:r.x,y:r.y,b:r.bottom,r:r.right,w:r.width,h:r.height,vis:e.checkVisibility()}};
          const item=e=>{
            const r=R(e), d=e.querySelector('.func-desc'), full=e.querySelector('.fd-full'), short=e.querySelector('.fd-short');
            return {...r,view:e.dataset.view||'more',text:e.innerText.replace(/\n/g,'/'),
              display:getComputedStyle(e).display,before:getComputedStyle(e,'::before').display,
              desc:d?{text:d.innerText,clip:d.scrollWidth-d.clientWidth,client:d.clientWidth,scroll:d.scrollWidth}:null,
              fullDisplay:full?getComputedStyle(full).display:'',shortDisplay:short?getComputedStyle(short).display:''};
          };
          const grid=q('#funcGrid'), gs=getComputedStyle(grid);
          return {
            ox:document.documentElement.scrollWidth-document.documentElement.clientWidth,
            vw:innerWidth,gridDisplay:gs.display,gridCols:gs.gridTemplateColumns,gap:gs.gap,
            items:[...document.querySelectorAll('#funcGrid>.func-card:not(.func-more),#funcMoreBtn')].map(item),
            visible:[...document.querySelectorAll('#funcGrid>.func-card')].filter(e=>e.checkVisibility()).map(e=>e.dataset.view),
            nav:R(q('#bottomNav')),
            first:R(q('.func-card[data-view="renge"]')),
            gridRect:R(grid)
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
                page.wait_for_timeout(1400)
                d = page.evaluate(audit)
                mobile = vp["width"] <= 560
                if d["ox"] > 0:
                    failures.append(f"{label} 横向溢出 {d['ox']}")
                if d["visible"] != PRIMARY:
                    failures.append(f"{label} 收合主入口顺序/数量回归：{d['visible']}")
                if len(d["items"]) != 6:
                    failures.append(f"{label} 首层不是五主入口+更多玩法：{d['items']}")
                    continue
                if mobile:
                    if d["gridDisplay"] != "grid" or len([x for x in d["gridCols"].split() if x.endswith('px')]) != 3:
                        failures.append(f"{label} 移动首层不是三列宫格：{d['gridDisplay']} {d['gridCols']}")
                    row1, row2 = d["items"][:3], d["items"][3:]
                    if len({round(i["y"], 1) for i in row1}) != 1 or len({round(i["y"], 1) for i in row2}) != 1:
                        failures.append(f"{label} 3×2 宫格行对齐失败：{d['items']}")
                    if not (row1[0]["x"] < row1[1]["x"] < row1[2]["x"] and row2[0]["x"] < row2[1]["x"] < row2[2]["x"]):
                        failures.append(f"{label} 宫格列顺序失败：{d['items']}")
                    if row2[0]["y"] <= row1[0]["y"] + 40:
                        failures.append(f"{label} 宫格没有形成两行：{d['items']}")
                    for it in d["items"]:
                        if it["w"] < 44 or it["h"] < 44:
                            failures.append(f"{label} 宫格触控目标不足：{it}")
                        if it["display"] != "flex":
                            failures.append(f"{label} 首层格不是居中服务块：{it}")
                        if it["desc"] and it["desc"]["clip"] > 1:
                            failures.append(f"{label} 短注横向裁切：{it}")
                        if it["view"] in SHORT:
                            if SHORT[it["view"]] not in it["text"] or it["fullDisplay"] != "none" or it["shortDisplay"] == "none":
                                failures.append(f"{label} 移动短注/完整说明切换失败：{it}")
                            if it["before"] != "none":
                                failures.append(f"{label} 宫格仍带行式右 chevron：{it}")
                    nav_y = d["nav"]["y"]
                    for it in d["items"]:
                        if it["b"] >= nav_y - 1:
                            failures.append(f"{label} 首层宫格未完整落在底部导航前：{it} nav={d['nav']}")
                else:
                    if d["first"]["h"] < 100:
                        failures.append(f"{label} 桌面大卡被移动宫格污染：{d['first']}")
                    first_text = page.inner_text('.func-card[data-view="renge"] .func-desc')
                    if "填个生日" not in first_text:
                        failures.append(f"{label} 桌面完整说明被短注污染：{first_text}")

                # 键盘展开后，次级玩法仍是全宽文本行并跟在更多按钮后。
                page.focus("#funcMoreBtn")
                page.keyboard.press("Enter")
                page.wait_for_timeout(250)
                opened = page.evaluate(r"""() => {
                  const R=e=>{const r=e.getBoundingClientRect();return{x:r.x,y:r.y,b:r.bottom,w:r.width,h:r.height,vis:e.checkVisibility(),display:getComputedStyle(e).display}};
                  const btn=R(document.getElementById('funcMoreBtn'));
                  const rows=[...document.querySelectorAll('#funcGrid>.func-card.func-more')].map(e=>({v:e.dataset.view,...R(e)}));
                  return {open:document.getElementById('funcGrid').classList.contains('more-open'),
                    aria:document.getElementById('funcMoreBtn').getAttribute('aria-expanded'),
                    text:document.getElementById('funcMoreBtn').innerText,btn,rows,
                    visible:[...document.querySelectorAll('#funcGrid>.func-card')].filter(e=>e.checkVisibility()).map(e=>e.dataset.view),
                    active:document.activeElement&&document.activeElement.id,
                    ox:document.documentElement.scrollWidth-document.documentElement.clientWidth,
                    gridW:document.getElementById('funcGrid').getBoundingClientRect().width};
                }""")
                if not opened["open"] or opened["aria"] != "true" or opened["active"] != "funcMoreBtn":
                    failures.append(f"{label} 键盘展开更多玩法失败：{opened}")
                if len(opened["visible"]) != 19 or len(opened["rows"]) != 14:
                    failures.append(f"{label} 展开后 19 入口完整性回归：visible={len(opened['visible'])} rows={len(opened['rows'])}")
                first_row = opened["rows"][0] if opened["rows"] else None
                if first_row and mobile:
                    if first_row["y"] < opened["btn"]["b"] - 1:
                        failures.append(f"{label} 次级行没有跟在更多按钮后：btn={opened['btn']} first={first_row}")
                    if abs(first_row["w"] - opened["gridW"]) > 2 or not (49 <= first_row["h"] <= 56):
                        failures.append(f"{label} 次级入口不是全宽文本行：first={first_row} gridW={opened['gridW']}")
                if opened["ox"] > 0:
                    failures.append(f"{label} 展开态横向溢出 {opened['ox']}")

                # 首个宫格仍是真入口，不是装饰。
                page.keyboard.press("Enter")
                page.wait_for_timeout(180)
                page.click('.func-card[data-view="tarot"]')
                page.wait_for_timeout(260)
                dest = page.evaluate(r"""() => ({hidden:document.getElementById('view-tarot').hidden,vis:document.getElementById('view-tarot').checkVisibility()})""")
                if dest["hidden"] or not dest["vis"]:
                    failures.append(f"{label} 点击塔罗宫格未直达：{dest}")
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
        print("probe_round90_mobile_home_service_grid FAIL")
        for f in failures:
            print(" -", f)
        return 1
    print("probe_round90_mobile_home_service_grid PASS desktop/boundary/mobile/narrow/extra-narrow/dark")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
