"""probe_round211_toc_length_fit.py — 页内目录长度适配回归闸。

用户可见承诺：
1. oracle 在 R204 后已经是短页：页内目录退役，掷筊首卡上移，
   8题小测入口重新完整进移动首屏。
2. xingzuo 仍是长页：只保留本命盘/星座速配两个后方跳链，不再重复
   指向眼前的今日运势；跳链明说 ↓/跳到，展开 details、直达并移动焦点。
3. 320/390/深色/桌面无横向溢出，无 JS 错误。

退出码：0 全绿；1 有回归；2 环境不可用。
"""
from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
for _p in (str(ROOT), str(ROOT / "src")):
    if _p not in sys.path:
        sys.path.insert(0, _p)

from probes.probe_round126_progressive_account import start_server  # noqa: E402

try:
    sys.stdout.reconfigure(encoding="utf-8")
except Exception:
    pass


def seed(theme: str = "") -> str:
    js = ("localStorage.setItem('xmguest','1');"
          "localStorage.setItem('welcomed','1');"
          "localStorage.setItem('me',JSON.stringify({y:1995,m:5,d:20,h:9,g:'女',n:'阿雪'}));")
    if theme:
        js += "localStorage.setItem('uiTheme','%s');" % theme
    return js


def main() -> int:
    try:
        from playwright.sync_api import sync_playwright
    except ImportError:
        print("probe_round211_toc_length_fit SKIP-ENV: playwright 未安装")
        return 2
    srv, base = start_server()
    failures: list[str] = []
    try:
        with sync_playwright() as pw:
            browser = pw.chromium.launch()
            for label, vp, theme in [
                ("mobile390", {"width": 390, "height": 844}, ""),
                ("narrow320-dark", {"width": 320, "height": 700}, "dark"),
            ]:
                ctx = browser.new_context(viewport=vp, service_workers="block")
                ctx.add_init_script(seed(theme))
                page = ctx.new_page()
                errors: list[str] = []
                page.on("pageerror", lambda e: errors.append(str(e)))
                page.goto(base + "/?view=oracle", wait_until="domcontentloaded")
                page.wait_for_timeout(1000)
                d = page.evaluate(r"""() => {
                  const q=s=>document.querySelector(s),qa=s=>[...document.querySelectorAll(s)];
                  const nav=(q('.bottom-nav')||{getBoundingClientRect:()=>({top:innerHeight})}).getBoundingClientRect().top;
                  const R=s=>{const e=q(s);if(!e)return null;const r=e.getBoundingClientRect();return {y:r.y,b:r.bottom,h:r.height,vis:e.checkVisibility()}};
                  const controls=qa('#view-oracle button,#view-oracle summary,#view-oracle input,#view-oracle select,#view-oracle [role="button"]')
                    .filter(e=>{const r=e.getBoundingClientRect();return e.checkVisibility()&&r.bottom>0&&r.top<nav});
                  return {ox:document.documentElement.scrollWidth-innerWidth,navY:nav,
                    toc:qa('#view-oracle .page-toc').length,first:R('#view-oracle > .card'),
                    sq:R('#sqCard'),toggle:R('#sqToggle'),submit:R('#orSubmit'),
                    controls:controls.length,names:controls.map(e=>(e.innerText||e.getAttribute('aria-label')||'').replace(/\s+/g,' ').slice(0,22)),
                    chips:qa('.or-chip').map(e=>{const r=e.getBoundingClientRect();return {text:e.innerText,w:r.width,h:r.height,y:r.y}})};
                }""")
                print(label + "-oracle", d)
                if errors:
                    failures.append(f"{label} oracle JS错误：" + " | ".join(errors[:2]))
                if d["ox"] > 0:
                    failures.append(f"{label} oracle 横向溢出 {d['ox']}")
                if d["toc"] != 0:
                    failures.append(f"{label} oracle 短页目录未退役：{d}")
                if not d["first"] or d["first"]["y"] > 92:
                    failures.append(f"{label} oracle 首卡未上移：{d['first']}")
                if not d["toggle"] or not d["toggle"]["vis"] or d["toggle"]["b"] >= d["navY"]:
                    failures.append(f"{label} 小测入口未完整回到底栏前：{d}")
                if d["controls"] > 6:
                    failures.append(f"{label} oracle 控件未减少：{d['controls']} {d['names']}")
                if len(d["chips"]) != 4 or any(c["w"] < 44 or c["h"] < 44 for c in d["chips"]):
                    failures.append(f"{label} oracle 示例chip触控回归：{d['chips']}")
                ctx.close()

            for label, vp, theme in [
                ("mobile390", {"width": 390, "height": 844}, ""),
                ("narrow320-dark", {"width": 320, "height": 700}, "dark"),
                ("desktop1280", {"width": 1280, "height": 800}, ""),
            ]:
                ctx = browser.new_context(viewport=vp, service_workers="block")
                ctx.add_init_script(seed(theme))
                page = ctx.new_page()
                errors: list[str] = []
                page.on("pageerror", lambda e: errors.append(str(e)))
                page.goto(base + "/?view=xingzuo", wait_until="domcontentloaded")
                page.wait_for_selector(".xz-detail", timeout=10000)
                page.wait_for_timeout(500)
                d = page.evaluate(r"""() => {
                  const q=s=>document.querySelector(s),qa=s=>[...document.querySelectorAll(s)];
                  return {ox:document.documentElement.scrollWidth-innerWidth,
                    label:(q('#view-xingzuo .page-toc-label')||{}).textContent||'',
                    labelVis:!!(q('#view-xingzuo .page-toc-label')&&q('#view-xingzuo .page-toc-label').checkVisibility()),
                    chips:qa('#view-xingzuo .page-toc-chip').map(e=>{const r=e.getBoundingClientRect();return {target:e.dataset.tocTarget||'',text:e.innerText.replace(/\s+/g,''),aria:e.getAttribute('aria-label')||'',y:r.y,h:r.height,vis:e.checkVisibility(),arrow:!!e.querySelector('.toc-jump-arrow')}}),
                    xzResultLink:!!q('#view-xingzuo [data-toc-target="xzResult"]')};
                }""")
                print(label + "-xingzuo", d)
                if errors:
                    failures.append(f"{label} xingzuo JS错误：" + " | ".join(errors[:2]))
                if d["ox"] > 0:
                    failures.append(f"{label} xingzuo 横向溢出 {d['ox']}")
                if d["label"].strip() != "日运后面还有" or d["xzResultLink"]:
                    failures.append(f"{label} xingzuo 目录去重/说明回归：{d}")
                if len(d["chips"]) != 2 or [c["target"] for c in d["chips"]] != ["birthDrawer", "xzMatchDrawer"]:
                    failures.append(f"{label} xingzuo 跳链数量/目标回归：{d['chips']}")
                if any((not c["vis"]) or c["h"] < 39.5 or not c["arrow"] or not c["aria"].startswith("跳到") for c in d["chips"]):
                    failures.append(f"{label} xingzuo 跳链语义/触达回归：{d['chips']}")
                if len({round(c["y"]) for c in d["chips"]}) != 1:
                    failures.append(f"{label} xingzuo 跳链未同排：{d['chips']}")
                if label == "desktop1280" and not d["labelVis"]:
                    failures.append(f"{label} 桌面长页目录说明不可见：{d}")

                if label == "mobile390":
                    page.click('#view-xingzuo [data-toc-target="birthDrawer"]')
                    page.wait_for_timeout(650)
                    jump = page.evaluate(r"""() => ({
                      open:document.getElementById('birthDrawer').open,
                      active:document.activeElement.tagName,
                      vis:document.getElementById('birthDrawer').checkVisibility(),
                      cue:document.getElementById('birthDrawer').className,
                      y:document.getElementById('birthDrawer').getBoundingClientRect().y
                    })""")
                    print(label + "-jump", jump)
                    if not jump["open"] or not jump["vis"] or jump["active"] != "SUMMARY" or "scroll-target" not in jump["cue"]:
                        failures.append(f"{label} 本命盘跳链展开/落点/焦点回归：{jump}")
                ctx.close()
            browser.close()
    finally:
        srv.terminate()
        try:
            srv.wait(timeout=5)
        except Exception:
            srv.kill()

    if failures:
        print("probe_round211_toc_length_fit FAIL")
        for failure in failures:
            print(" -", failure)
        return 1
    print("probe_round211_toc_length_fit PASS oracle/xingzuo mobile/dark/desktop")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
