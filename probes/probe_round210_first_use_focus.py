"""probe_round210_first_use_focus.py — 首访 quick win 聚焦回归闸。

用户可见承诺：
1. 手机首访未拆礼物时，礼物双路径和 5 个心事直达保留；完整功能宫格、
   留铺子入口不再同时平铺，首屏交互显著减少。
2. 「先看看铺子里的玩法」是明确的按需入口；点开后原宫格、分组、更多玩法、
   留铺子入口和功能卡事件都回来。
3. 拆通用小签后宫格自动恢复；回访/已建档/桌面不做这套隐藏。
4. 320/390/深色无横向溢出，无 JS 错误。

退出码：0 全绿；1 有回归；2 环境不可用。
"""
from __future__ import annotations

import datetime as dt
import sys

from probes.probe_round27_chat_hierarchy import rich_seed  # noqa: E402
from probes.probe_round126_progressive_account import start_server  # noqa: E402

try:
    sys.stdout.reconfigure(encoding="utf-8")
except Exception:
    pass

AUDIT = r"""() => {
  const q=s=>document.querySelector(s), qa=s=>[...document.querySelectorAll(s)];
  const vis=e=>!!e&&e.checkVisibility();
  const nav=(q('.bottom-nav')||{getBoundingClientRect:()=>({top:innerHeight})}).getBoundingClientRect().top;
  const controls=qa('#homeMain button,#homeMain summary,#homeMain input,#homeMain select,#homeMain [role="button"]')
    .filter(e=>{const r=e.getBoundingClientRect();return e.checkVisibility()&&r.bottom>0&&r.top<nav});
  return {
    ox:document.documentElement.scrollWidth-document.documentElement.clientWidth,
    cls:document.body.className,theme:document.documentElement.dataset.theme||'',
    cover:vis(q('#dailyCover')),generic:vis(q('#dailyGenericReveal')),birth:vis(q('#dailyBirthOpen')),
    quick:vis(q('#homeQuick')),chips:qa('.scene-chip').filter(vis).length,
    firstMore:vis(q('#funcFirstMore')),firstMoreHidden:(q('#funcFirstMore')||{}).hidden,
    firstMoreText:(q('#funcFirstMore')||{}).innerText||'',
    grid:vis(q('#funcGrid')),retention:vis(q('#retentionDrawer')),
    skip:getComputedStyle(q('.skip-link')).display,
    controls:controls.length,
    names:controls.map(e=>(e.innerText||e.getAttribute('aria-label')||'').replace(/\s+/g,' ').slice(0,28))
  };
}"""


def returning_guest_seed() -> str:
    old = (dt.date.today() - dt.timedelta(days=2)).isoformat()
    return "\n".join([
        "localStorage.setItem('xmguest','1');",
        # 第二天回访在 _visitCount 补今天前只有昨天 1 条；首轮聚焦
        # 不能只按 visits.length<=1 判断，否则老客会被误当首访。
        "localStorage.setItem('visits'," + repr(old) + ");",
    ])


def main() -> int:
    try:
        from playwright.sync_api import sync_playwright
    except ImportError:
        print("probe_round210_first_use_focus SKIP-ENV: playwright 未安装")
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
                if theme:
                    ctx.add_init_script("localStorage.setItem('uiTheme','dark');")
                page = ctx.new_page()
                errors: list[str] = []
                page.on("pageerror", lambda e: errors.append(str(e)))
                page.goto(base + "/", wait_until="domcontentloaded")
                page.wait_for_timeout(1500)
                d = page.evaluate(AUDIT)
                print(label, d)
                if errors:
                    failures.append(f"{label} 页面 JS 错误：" + " | ".join(errors[:3]))
                if d["ox"] > 0:
                    failures.append(f"{label} 横向溢出 {d['ox']}")
                if not d["cover"] or not d["generic"] or not d["birth"]:
                    failures.append(f"{label} 礼物双路径缺失：{d}")
                if not d["quick"] or d["chips"] != 5:
                    failures.append(f"{label} 五个心事直达未保留：{d}")
                if "home-first-focus" not in d["cls"] or not d["firstMore"] or d["grid"] or d["retention"]:
                    failures.append(f"{label} 首访聚焦态错误：{d}")
                if "先看看铺子里的玩法" not in d["firstMoreText"]:
                    failures.append(f"{label} 宫格入口信息 scent 缺失：{d['firstMoreText']}")
                if d["skip"] != "none":
                    failures.append(f"{label} 隐藏宫格时 skip-link 仍指空目标：{d['skip']}")
                if d["controls"] > 9:
                    failures.append(f"{label} 首屏交互未显著减少：{d['controls']} {d['names']}")
                if bool(theme) != (d["theme"] == "dark"):
                    failures.append(f"{label} 深浅主题种子未生效：{d['theme']}")

                if label == "mobile390":
                    page.click("#funcFirstMore")
                    page.wait_for_timeout(160)
                    opened = page.evaluate(r"""() => ({
                      cls:document.body.className,
                      btn:document.querySelector('#funcFirstMore').checkVisibility(),
                      grid:document.querySelector('#funcGrid').checkVisibility(),
                      retention:document.querySelector('#retentionDrawer').checkVisibility(),
                      primary:[...document.querySelectorAll('#funcGrid > .func-card:not(.func-more)')].filter(e=>e.checkVisibility()).length,
                      more:document.querySelector('#funcMoreBtn').checkVisibility(),
                      focus:(document.activeElement||{}).id
                    })""")
                    print(label + "-open", opened)
                    if opened["cls"] or opened["btn"] or not opened["grid"] or not opened["retention"] or opened["primary"] != 5 or not opened["more"] or opened["focus"] != "funcGrid":
                        failures.append(f"{label} 宫格按需展开不完整：{opened}")
                    page.click('.func-card[data-view="tarot"]')
                    page.wait_for_timeout(220)
                    tarot = page.evaluate("() => !!document.querySelector('#view-tarot.active')")
                    if not tarot:
                        failures.append(f"{label} 展开后的塔罗功能卡不可达")
                ctx.close()

            # quick win：拆开通用小签后，宫格和留铺子入口自动回来。
            ctx = browser.new_context(viewport={"width": 390, "height": 844}, service_workers="block")
            page = ctx.new_page()
            page.goto(base + "/", wait_until="domcontentloaded")
            page.wait_for_timeout(1300)
            page.click("#dailyGenericReveal")
            page.wait_for_timeout(1200)
            revealed = page.evaluate(r"""() => ({
              cls:document.body.className,cover:!!document.querySelector('#dailyCover'),
              grid:document.querySelector('#funcGrid').checkVisibility(),
              retention:document.querySelector('#retentionDrawer').checkVisibility(),
              first:!!document.querySelector('.checkin-opt')
            })""")
            print("reveal390", revealed)
            if revealed["cls"] or revealed["cover"] or not revealed["grid"] or not revealed["retention"] or not revealed["first"]:
                failures.append(f"拆通用小签后宫格未自动恢复：{revealed}")
            ctx.close()

            # 未建档但已是回访：不再按首访隐藏完整目录。
            ctx = browser.new_context(viewport={"width": 390, "height": 844}, service_workers="block")
            ctx.add_init_script(returning_guest_seed())
            page = ctx.new_page()
            page.goto(base + "/", wait_until="domcontentloaded")
            page.wait_for_timeout(1300)
            returning = page.evaluate(AUDIT)
            print("returning-guest390", returning)
            if "home-first-focus" in returning["cls"] or returning["firstMore"] or not returning["grid"] or not returning["retention"]:
                failures.append(f"未建档回访被误收成首访聚焦：{returning}")
            ctx.close()

            # 已建档移动回访和桌面首访完全不做这套首访隐藏。
            for label, vp, seed in [
                ("profiled390", {"width": 390, "height": 844}, rich_seed(with_event=False)),
                ("desktop1280", {"width": 1280, "height": 800}, None),
            ]:
                ctx = browser.new_context(viewport=vp, service_workers="block")
                if seed:
                    ctx.add_init_script(seed)
                page = ctx.new_page()
                page.goto(base + "/", wait_until="domcontentloaded")
                page.wait_for_timeout(1300)
                d = page.evaluate(AUDIT)
                print(label, d)
                if "home-first-focus" in d["cls"] or d["firstMore"] or not d["grid"] or not d["retention"]:
                    failures.append(f"{label} 非首访手机态被误收：{d}")
                ctx.close()
            browser.close()
    finally:
        srv.terminate()
        try:
            srv.wait(timeout=5)
        except Exception:
            srv.kill()

    if failures:
        print("probe_round210_first_use_focus FAIL")
        for failure in failures:
            print(" -", failure)
        return 1
    print("probe_round210_first_use_focus PASS fresh390/320dark/reveal/returning/profiled/desktop")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
