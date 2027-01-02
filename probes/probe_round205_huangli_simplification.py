#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""probe_round205_huangli_simplification.py — 第205轮黄历化繁为简闸。

判据：
1. 「我打算」场景与问一嘴排在完整宜忌解释前，移动首屏能碰到第一枚场景。
2. 完整白话宜忌默认折叠；首层仍用紧凑索引露出全部宜/忌事项词。
3. 展开后白话项完整，翻日/点场景后展开状态和问一嘴输入不丢。
4. 场景判定、目录跳转、7天速览与老黄历细节不回退，四端无横向溢出。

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

from probes.probe_round27_chat_hierarchy import free_port  # noqa: E402
from probes.probe_round29_daily_card import expanded_seed  # noqa: E402


def main() -> int:
    try:
        from playwright.sync_api import sync_playwright
    except ImportError:
        print("probe_round205_huangli_simplification SKIP-ENV: playwright 未安装")
        return 2
    app_port = next((p for p in range(9185, 9215) if free_port(p)), None)
    if app_port is None:
        print("probe_round205_huangli_simplification SKIP-ENV: 无空闲端口")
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
            print("probe_round205_huangli_simplification SKIP-ENV: 服务未就绪")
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
                  const firstScene=q('.hl-scene');
                  const nav=q('.bottom-nav')?.getBoundingClientRect();
                  const txt=q('#view-huangli')?.innerText||'';
                  return {
                    ox:document.documentElement.scrollWidth-document.documentElement.clientWidth,
                    resultH:q('#hlResult')?.getBoundingClientRect().height||0,
                    head:R(q('.hl-head')),inter:R(q('.hl-interactive')),scenes:R(q('#hlScenes')),
                    ask:R(q('.hl-ask')),idx:R(q('.hl-yiji-index')),det:R(q('.hl-yiji-detail')),
                    yj:R(q('.hl-yiji')),more:R(q('.hl-more')),week:R(q('#hlWeek')),
                    firstScene:R(firstScene),navY:nav?nav.top:0,
                    detailOpen:q('.hl-yiji-detail')?.open,oldOpen:q('.hl-more')?.open,
                    totalPills:qa('.hl-pill').length,
                    visiblePills:qa('.hl-pill').filter(e=>e.checkVisibility()).length,
                    summary:q('.hl-yiji-detail summary')?.innerText||'',
                    idxTxt:q('.hl-yiji-index')?.innerText||'',
                    lines:txt.split('\n').filter(x=>x.trim()).length,chars:txt.length,
                    order:Array.from(q('#hlResult')?.children||[]).map(e=>e.className||e.tagName).slice(0,6)
                  };
                }""")
                print(label, data)
                if errors:
                    failures.append(f"{label} 页面 JS 错误：{errors[:2]}")
                if data["ox"] > 0:
                    failures.append(f"{label} 黄历横向溢出：{data}")
                order = data["order"]
                try:
                    if order.index("hl-interactive") > order.index("hl-yiji-detail"):
                        failures.append(f"{label} 任务入口未前移到白话宜忌前：{order}")
                except ValueError:
                    failures.append(f"{label} 任务入口/白话折叠缺失：{order}")
                if not data["idx"]["vis"] or "宜" not in data["idxTxt"] or "忌" not in data["idxTxt"]:
                    failures.append(f"{label} 首层宜忌索引缺失：{data}")
                if data["detailOpen"] or data["visiblePills"] != 0 or data["yj"]["vis"]:
                    failures.append(f"{label} 白话宜忌未默认折叠：{data}")
                if data["totalPills"] < 8 or "白话宜忌" not in data["summary"]:
                    failures.append(f"{label} 白话宜忌入口/内容数量异常：{data}")
                if label == "mobile390" and data["resultH"] >= 900:
                    failures.append(f"390 黄历结果高度未显著下降：{data['resultH']}")
                if label == "narrow320" and data["resultH"] >= 1000:
                    failures.append(f"320 黄历结果高度未显著下降：{data['resultH']}")
                if data["lines"] >= 78 or data["chars"] >= 560:
                    failures.append(f"{label} 首层文本密度未下降：lines={data['lines']} chars={data['chars']}")
                fs = data["firstScene"] or {}
                if label in ("mobile390", "narrow320") and (not fs.get("vis") or fs.get("b", 9999) > data["navY"] + 2):
                    failures.append(f"{label} 第一枚场景未进入底部导航前：{data}")
                if label in ("mobile390", "narrow320") and data["scenes"]["h"] >= 110:
                    failures.append(f"{label} 场景未保持紧凑 3×2：{data}")
                if label == "mobile390" and data["ask"]["b"] > data["navY"]:
                    failures.append(f"390 问一嘴仍未进入首屏：{data}")
                if not data["more"]["vis"] or data["oldOpen"] or not data["week"]["vis"]:
                    failures.append(f"{label} 老黄历细节/7天速览异常：{data}")
                ctx.close()

            # 展开/翻日/点场景的状态保持与真实链路。
            ctx = browser.new_context(viewport={"width": 390, "height": 844})
            ctx.add_init_script(expanded_seed())
            page = ctx.new_page()
            errors = []
            page.on("pageerror", lambda e: errors.append(str(e)))
            page.goto(base + "/?view=huangli", wait_until="domcontentloaded")
            page.wait_for_selector("#hlScenes", timeout=12000)
            page.evaluate("() => { document.querySelector('.hl-yiji-detail').open = true; }")
            page.fill("#hlAskInput", "搬家")
            before = page.evaluate("() => document.getElementById('hlResult').dataset.shownDate || ''")
            page.evaluate("() => document.querySelector('.hl-chip[data-hloffset=\"1\"]').click()")
            page.wait_for_timeout(1500)
            after = page.evaluate(r"""() => ({
              date:document.getElementById('hlResult').dataset.shownDate || '',
              open:document.querySelector('.hl-yiji-detail')?.open,
              oldOpen:document.querySelector('.hl-more')?.open,
              visiblePills:Array.from(document.querySelectorAll('.hl-pill')).filter(e=>e.checkVisibility()).length,
              input:document.getElementById('hlAskInput')?.value || '',
              idx:document.querySelector('.hl-yiji-index')?.innerText || ''
            })""")
            print("state", before, after)
            if not before or after["date"] == before or not after["open"] or after["visiblePills"] < 8 or after["input"] != "搬家":
                failures.append(f"翻日后白话展开/输入保活回归：{after}")
            if after["oldOpen"]:
                failures.append(f"白话展开误开老黄历细节：{after}")
            page.evaluate("() => document.querySelector('.hl-scene[data-scene=\"搬家\"]').click()")
            page.wait_for_selector("#hlVerdict", timeout=12000)
            page.wait_for_timeout(300)
            verdict = page.evaluate(r"""() => ({
              txt:document.querySelector('#hlVerdict')?.innerText||'',
              vis:document.querySelector('#hlVerdict')?.checkVisibility(),
              open:document.querySelector('.hl-yiji-detail')?.open,
              order:Array.from(document.getElementById('hlResult').children).map(e=>e.className||e.tagName).slice(0,5)
            })""")
            if not verdict["vis"] or "搬家" not in verdict["txt"] or not verdict["open"]:
                failures.append(f"点场景判定/白话展开保持回归：{verdict}")
            if verdict["order"].index("hl-interactive") > verdict["order"].index("hl-yiji-detail"):
                failures.append(f"场景刷新后任务入口顺序回退：{verdict}")

            page.evaluate("document.querySelector('[data-toc-target=\"hlScenes\"]').click()")
            page.wait_for_timeout(600)
            jump = page.evaluate(r"""() => ({
              active:document.activeElement===document.querySelector('#hlScenes'),
              vis:document.querySelector('#hlScenes')?.checkVisibility(),
              cue:document.querySelector('#hlScenes')?.classList.contains('scroll-target-hit') ||
                  document.querySelector('#hlScenes')?.classList.contains('scroll-target-cue-in') ||
                  document.querySelector('#hlScenes')?.hasAttribute('data-scroll-cue')
            })""")
            if not jump["active"] or not jump["vis"] or not jump["cue"]:
                failures.append(f"查事吉凶目录直达/落点提示回归：{jump}")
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
        print("probe_round205_huangli_simplification FAIL")
        for f in failures:
            print(" -", f)
        return 1
    print("probe_round205_huangli_simplification PASS desktop/mobile/narrow/dark")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
