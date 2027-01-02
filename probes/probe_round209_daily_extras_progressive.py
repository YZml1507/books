#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""R209 首页日卡次级读数渐进披露回归。

判据：
1. 三维小分仍直出，因为签力 buff 要靠它旁证；咒语/今日牌/星运默认收进
   「今日咒语与今日牌」原生 details，初始不占首屏交互预算。
2. 展开后原 id/事件/邻接关系不变：咒语收藏、牌意卡、星运图例仍可用。
3. 390/320 首签位置不回退，日卡 flow 区显著变薄，深色和 mini-compact 不破坏。
"""
import os
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
for _p in (ROOT, os.path.join(ROOT, "src")):
    if _p not in sys.path:
        sys.path.insert(0, _p)
try:
    sys.stdout.reconfigure(encoding="utf-8")
except Exception:
    pass

from probes.probe_round126_progressive_account import start_server  # noqa: E402
from probes.probe_round27_chat_hierarchy import rich_seed  # noqa: E402
from probes.probe_round29_daily_card import expanded_seed  # noqa: E402


def seed(theme=""):
    js = expanded_seed()
    if theme:
        js += "\nlocalStorage.setItem('uiTheme','%s');" % theme
    return js


AUDIT = r"""() => {
  const q=s=>document.querySelector(s);
  const R=e=>{if(!e)return null;const r=e.getBoundingClientRect();return {y:r.y,b:r.bottom,h:r.height,w:r.width,vis:e.checkVisibility()};};
  return {
    ox:document.documentElement.scrollWidth-document.documentElement.clientWidth,
    navY:q('#bottomNav').getBoundingClientRect().top,
    daily:R(q('.daily-card')),flow:R(q('.daily-flow-lines')),dims:R(q('#dailyDims')),
    extras:R(q('#dailyExtras')),firstOpt:R(q('.checkin-opt')),grid:R(q('#funcGrid')),
    open:q('#dailyExtras').open,
    title:(q('#dailyExtras > summary')||{}).innerText||'',
    mantra:q('#dailyMantra').checkVisibility(),fav:q('#mantraFav').checkVisibility(),
    tarot:q('#dailyTarot').checkVisibility(),stars:q('#dailyStars').checkVisibility(),
    legend:!!(q('#dailyStarsLegend')&&q('#dailyStarsLegend').checkVisibility()),
    legendIn:!!(q('#dailyStarsLegend')&&q('#dailyStarsLegend').parentElement===q('#dailyExtrasBody')),
    dimsText:q('#dailyDims').innerText,
    controls:[...document.querySelectorAll('.daily-card button,.daily-card summary,.daily-card [role="button"]')].filter(e=>e.checkVisibility()).length
  };
}"""


def main() -> int:
    try:
        from playwright.sync_api import sync_playwright
    except ImportError:
        print("probe_round209_daily_extras_progressive SKIP-ENV: playwright 未安装")
        return 2
    srv, base = start_server()
    failures: list[str] = []
    try:
        with sync_playwright() as pw:
            browser = pw.chromium.launch()
            for label, vp, theme in [
                ("mobile390", {"width": 390, "height": 844}, ""),
                ("narrow320", {"width": 320, "height": 700}, ""),
                ("mobile390-dark", {"width": 390, "height": 844}, "dark"),
            ]:
                ctx = browser.new_context(viewport=vp, service_workers="block")
                ctx.add_init_script(seed(theme))
                page = ctx.new_page()
                errors: list[str] = []
                page.on("pageerror", lambda e: errors.append(str(e)))
                page.goto(base + "/", wait_until="domcontentloaded")
                page.wait_for_timeout(1600)
                d = page.evaluate(AUDIT)
                print(label, d)
                if d["ox"] > 0:
                    failures.append(f"{label} 横向溢出 {d['ox']}")
                if d["open"] or d["mantra"] or d["fav"] or d["tarot"] or d["stars"] or d["legend"]:
                    failures.append(f"{label} 次级读数默认未收起：{d}")
                if "今日咒语与今日牌" not in d["title"]:
                    failures.append(f"{label} 折叠入口信息 scent 缺失：{d['title']}")
                if not d["dims"] or not d["dims"]["vis"] or not all(x in d["dimsText"] for x in ("感情", "做事", "钱袋")):
                    failures.append(f"{label} 三维小分未继续直出：{d['dimsText']}")
                if d["flow"]["h"] > 150:
                    failures.append(f"{label} flow 区未显著变薄：{d['flow']}")
                if d["controls"] > 9:
                    failures.append(f"{label} 日卡首层交互控件未减少：{d['controls']}")
                if not d["firstOpt"] or not d["firstOpt"]["vis"] or d["firstOpt"]["b"] >= d["navY"] + 1:
                    failures.append(f"{label} 第一签首屏位置回退：first={d['firstOpt']} nav={d['navY']}")

                # 展开是用户显式请求；原功能仍在原位、同 id、同邻接结构。
                page.click('#dailyExtras > summary')
                page.wait_for_timeout(180)
                opened = page.evaluate(AUDIT)
                print(label + "-open", opened)
                if not opened["open"] or not all(opened[k] for k in ("mantra", "fav", "tarot", "stars", "legend", "legendIn")):
                    failures.append(f"{label} 展开后次级读数不可达：{opened}")
                page.click('#tarotPeekBtn')
                page.wait_for_timeout(180)
                card = page.evaluate(r"""() => {
                  const c=document.getElementById('tarotCard');
                  return {hidden:c.hidden,vis:c.checkVisibility(),prev:c.previousElementSibling&&c.previousElementSibling.id,
                    img:!!c.querySelector('img'),text:c.innerText.length};
                }""")
                if card["hidden"] or not card["vis"] or card["prev"] != "dailyTarot" or not card["img"] or card["text"] < 12:
                    failures.append(f"{label} 今日牌牌意卡链路回退：{card}")
                page.click('#mantraFav')
                page.wait_for_timeout(180)
                fav = page.evaluate(r"""() => ({
                  got:document.getElementById('mantraFav').classList.contains('got'),
                  n:JSON.parse(localStorage.getItem('mantraFav')||'[]').length
                })""")
                if not fav["got"] or fav["n"] < 1:
                    failures.append(f"{label} 咒语收藏链路回退：{fav}")
                page.click('#dailyCardDraw')
                page.wait_for_timeout(160)
                draw = page.evaluate(r"""() => ({
                  active:!!document.querySelector('#view-tarot.active'),
                  spread:(document.getElementById('tr_spread')||{}).value,
                  n:(document.getElementById('tr_n')||{}).value
                })""")
                if not draw["active"] or draw["spread"] != "time" or str(draw["n"]) != "3":
                    failures.append(f"{label} 今日牌抽三张链路回退：{draw}")
                if errors:
                    failures.append(f"{label} 页面 JS 错误：" + " | ".join(errors[:3]))
                ctx.close()

            # mini-compact 仍是最轻回访摘要：次级读数整层不露入口。
            ctx = browser.new_context(viewport={"width": 390, "height": 844}, service_workers="block")
            ctx.add_init_script(rich_seed(with_event=False))
            page = ctx.new_page()
            page.goto(base + "/", wait_until="domcontentloaded")
            page.wait_for_timeout(1300)
            mini = page.evaluate(r"""() => ({
              cls:document.querySelector('.daily-card').className,
              extras:getComputedStyle(document.getElementById('dailyExtras')).display,
              ox:document.documentElement.scrollWidth-document.documentElement.clientWidth
            })""")
            print("mini", mini)
            if "mini-compact" not in mini["cls"] or mini["extras"] != "none" or mini["ox"] > 0:
                failures.append(f"mini-compact 次级读数未隐藏：{mini}")
            ctx.close()
            browser.close()
    finally:
        srv.terminate()
        try:
            srv.wait(timeout=5)
        except Exception:
            srv.kill()

    if failures:
        print("probe_round209_daily_extras_progressive FAIL")
        for failure in failures:
            print(" -", failure)
        return 1
    print("probe_round209_daily_extras_progressive PASS mobile390/narrow320/dark/mini")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
