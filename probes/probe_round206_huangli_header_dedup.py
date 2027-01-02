#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""probe_round206_huangli_header_dedup.py — 第206轮黄历页头去重闸。

判据：
1. 独立「快速直达」条与低频「昨天」chip退役；7天入口并入日期行且44px。
2. 320/390 场景整体上移，移动端六个场景完整落在底部导航前。
3. 7天入口不是翻日chip：点击不污染日期状态，异步目标出现后直达/聚焦/提示。
4. 昨天仍能通过「选日期」查到；场景判定、问一嘴和白话折叠不回退。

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

from probes.probe_round27_chat_hierarchy import free_port  # noqa: E402
from probes.probe_round29_daily_card import expanded_seed  # noqa: E402


def main() -> int:
    try:
        from playwright.sync_api import sync_playwright
    except ImportError:
        print("probe_round206_huangli_header_dedup SKIP-ENV: playwright 未安装")
        return 2
    app_port = next((p for p in range(9220, 9250) if free_port(p)), None)
    if app_port is None:
        print("probe_round206_huangli_header_dedup SKIP-ENV: 无空闲端口")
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
            print("probe_round206_huangli_header_dedup SKIP-ENV: 服务未就绪")
            return 2
        base = f"http://127.0.0.1:{app_port}"

        with sync_playwright() as pw:
            browser = pw.chromium.launch()
            for label, vp, dark in (
                ("desktop1280", {"width": 1280, "height": 800}, False),
                ("mobile390", {"width": 390, "height": 844}, False),
                ("narrow320", {"width": 320, "height": 700}, False),
                ("mobile390-dark", {"width": 390, "height": 844}, True),
            ):
                ctx = browser.new_context(viewport=vp)
                seed = expanded_seed()
                if dark:
                    seed += "\nlocalStorage.setItem('uiTheme','dark');"
                ctx.add_init_script(seed)
                page = ctx.new_page()
                errors: list[str] = []
                page.on("pageerror", lambda e: errors.append(str(e)))
                page.goto(base + "/?view=huangli", wait_until="domcontentloaded")
                page.wait_for_selector("#hlScenes", timeout=12000)
                page.wait_for_timeout(650)
                data = page.evaluate(r"""() => {
                  const q=s=>document.querySelector(s), qa=s=>Array.from(document.querySelectorAll(s));
                  const R=e=>{if(!e)return null;const r=e.getBoundingClientRect();
                    return {y:r.y,b:r.bottom,h:r.height,vis:e.checkVisibility()}};
                  const nav=q('.bottom-nav')?.getBoundingClientRect();
                  const txt=q('#view-huangli')?.innerText||'';
                  return {
                    ox:document.documentElement.scrollWidth-document.documentElement.clientWidth,
                    chips:R(q('#hlChips')),result:R(q('#hlResult')),scenes:R(q('#hlScenes')),
                    ask:R(q('.hl-ask')),idx:R(q('.hl-yiji-index')),det:R(q('.hl-yiji-detail')),
                    weekBtn:R(q('.hl-chip-week')),navY:nav?nav.top:0,
                    toc:!!q('.hl-toc'),tocChips:qa('.hl-toc .page-toc-chip').length,
                    chipTexts:qa('#hlChips button').map(e=>e.innerText.trim()),
                    chipCount:qa('#hlChips button').length,
                    weekPressed:q('.hl-chip-week')?.getAttribute('aria-pressed'),
                    lines:txt.split('\n').filter(x=>x.trim()).length,chars:txt.length,
                    scenesH:q('#hlScenes')?.getBoundingClientRect().height||0
                  };
                }""")
                print(label, data)
                if errors:
                    failures.append(f"{label} 页面 JS 错误：{errors[:2]}")
                if data["ox"] > 0:
                    failures.append(f"{label} 黄历横向溢出：{data}")
                if data["toc"] or data["tocChips"]:
                    failures.append(f"{label} 独立快速直达条未退役：{data}")
                if data["chipTexts"] != ["今天", "明天", "后天", "选日期", "7天速览"]:
                    failures.append(f"{label} 日期行chip构成回归：{data['chipTexts']}")
                if data["weekPressed"] is not None:
                    failures.append(f"{label} 7天直达被误标成日期开关：{data}")
                if not data["weekBtn"]["vis"] or data["weekBtn"]["h"] < 43.5:
                    failures.append(f"{label} 7天入口可见性/触控回归：{data}")
                if label in ("mobile390", "narrow320"):
                    if data["scenes"]["b"] > data["navY"] or data["scenesH"] >= 110:
                        failures.append(f"{label} 六个场景未完整进入底栏前：{data}")
                if label == "mobile390" and data["ask"]["b"] > data["navY"]:
                    failures.append(f"390 问一嘴未进入首屏：{data}")
                if data["lines"] >= 66 or data["chars"] >= 480:
                    failures.append(f"{label} 页头去重后文本密度未下降：{data}")
                ctx.close()

            # 7天入口：点击不翻日，目标出现后直达/聚焦/落点提示。
            ctx = browser.new_context(viewport={"width": 390, "height": 844})
            ctx.add_init_script(expanded_seed())
            page = ctx.new_page()
            errors = []
            page.on("pageerror", lambda e: errors.append(str(e)))
            # 深链显式查询也覆盖：拖慢首个结果请求，让 7 天并行数据先到。
            # 直达必须等上方 busy/loading 结果落定，不能停在旧坐标。
            hl_reqs = {"n": 0}

            def delay_first_huangli(route):
                if "/api/huangli?" in route.request.url:
                    hl_reqs["n"] += 1
                    if hl_reqs["n"] == 1:
                        time.sleep(1.2)
                route.continue_()

            page.route("**/api/huangli?*", delay_first_huangli)
            deep_date = (dt.date.today() + dt.timedelta(days=1)).isoformat()
            page.goto(base + "/?view=huangli&date=" + deep_date, wait_until="domcontentloaded")
            page.evaluate("document.querySelector('.hl-chip-week').click()")
            page.wait_for_selector("#hlWeek .hl-week-cell", timeout=12000)
            page.wait_for_timeout(850)
            cue_seen = page.evaluate("() => document.getElementById('hlWeek')?.classList.contains('scroll-target-hit') || document.getElementById('hlWeek')?.classList.contains('scroll-target-cue-in') || document.getElementById('hlWeek')?.hasAttribute('data-scroll-cue')")
            page.wait_for_timeout(1050)
            jump = page.evaluate(r"""() => {
              const w=document.getElementById('hlWeek');
              const r=w?.getBoundingClientRect();
              return {scroll:scrollY,top:r?.top,bottom:r?.bottom,
                active:document.activeElement===w,cells:document.querySelectorAll('.hl-week-cell').length,
                chipActive:document.querySelector('.hl-chip-week')?.classList.contains('active'),
                date:document.getElementById('hlResult')?.dataset.shownDate||''};
            }""")
            page.unroute("**/api/huangli?*", delay_first_huangli)
            print("week-jump", jump)
            if hl_reqs["n"] < 8:
                failures.append(f"7天竞态覆盖未形成结果+周历并行请求：{hl_reqs['n']}")
            if not jump["active"] or jump["cells"] != 7 or not cue_seen or jump["scroll"] < 100:
                failures.append(f"7天入口直达/聚焦/提示回归：{jump}")
            if jump["chipActive"]:
                failures.append(f"7天入口被误当翻日chip：{jump}")
            # 点格仍翻日。
            old_date = jump["date"]
            page.evaluate("document.querySelectorAll('.hl-week-cell')[2].click()")
            page.wait_for_timeout(1300)
            week_click = page.evaluate("() => document.getElementById('hlResult').dataset.shownDate || ''")
            if old_date and week_click == old_date:
                failures.append(f"7天格子翻日回归：{old_date}->{week_click}")

            # 昨天能力仍在：从自选日期进入昨天。
            page.evaluate("document.getElementById('hlPickBtn').click()")
            y = dt.date.today() - dt.timedelta(days=1)
            page.fill("#hl_year", str(y.year))
            page.fill("#hl_month", str(y.month))
            page.fill("#hl_day", str(y.day))
            page.evaluate("document.getElementById('hlSubmit').click()")
            page.wait_for_timeout(1400)
            manual = page.evaluate("() => document.getElementById('hlResult').dataset.shownDate || ''")
            if manual != y.isoformat():
                failures.append(f"自选昨天能力回归：want={y.isoformat()} got={manual}")

            # 场景/问一嘴/白话折叠主链路。
            page.evaluate("document.querySelector('.hl-chip[data-hloffset=\"0\"]').click()")
            page.wait_for_timeout(1400)
            page.evaluate("document.querySelector('.hl-scene[data-scene=\"搬家\"]').click()")
            page.wait_for_selector("#hlVerdict", timeout=12000)
            mainflow = page.evaluate(r"""() => ({
              verdict:document.querySelector('#hlVerdict')?.innerText||'',
              detailOpen:document.querySelector('.hl-yiji-detail')?.open,
              pills:Array.from(document.querySelectorAll('.hl-pill')).filter(e=>e.checkVisibility()).length,
              idx:document.querySelector('.hl-yiji-index')?.innerText||''
            })""")
            if "搬家" not in mainflow["verdict"] or mainflow["detailOpen"] or mainflow["pills"] != 0 or "宜" not in mainflow["idx"]:
                failures.append(f"场景/白话折叠链路回归：{mainflow}")
            page.fill("#hlAskInput", "今天适不适合面试")
            page.evaluate("document.querySelector('#hlAskBtn').click()")
            page.wait_for_timeout(800)
            ask_txt = page.evaluate("() => document.querySelector('#hlVerdict')?.innerText||''")
            if "面试" not in ask_txt:
                failures.append(f"问一嘴链路回归：{ask_txt[:120]}")
            if errors:
                failures.append("交互链路 JS 错误：" + " | ".join(errors[:3]))
            ctx.close()
            browser.close()
    finally:
        try:
            srv.terminate()
            srv.wait(timeout=5)
        except Exception:
            try:
                srv.kill()
            except Exception:
                pass
    if failures:
        print("probe_round206_huangli_header_dedup FAIL")
        for f in failures:
            print(" -", f)
        return 1
    print("probe_round206_huangli_header_dedup PASS desktop/mobile/narrow/dark")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
