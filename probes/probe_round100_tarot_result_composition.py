#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""probe_round100_tarot_result_composition.py — 第一百轮塔罗桌面结果层级回归。

判据：
1. 桌面≥900px 三张结果牌升为 180×270，牌阵网格本身不被收成文字栏。
2. 叙事/解读/行动/依据阅读层统一 ≤640px 且居中；牌义展开面板同栏。
3. 899px/移动/深色窄屏保持原响应式布局，无横向溢出。
4. 单牌与凯尔特十字不被三牌放大规则误伤。
"""
from __future__ import annotations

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

from probes.probe_round27_chat_hierarchy import free_port  # noqa: E402
from probes.probe_round29_daily_card import expanded_seed  # noqa: E402
from probes.probe_round99_muyu_write_gate import start_server, stop_server, wait_ready  # noqa: E402

MEASURE = r"""() => {
  const R=(n)=>{if(!n)return null;const r=n.getBoundingClientRect();return {
    x:r.x,w:r.width,h:r.height,r:r.right,vis:n.checkVisibility()}};
  const s=(q)=>R(document.querySelector(q));
  const card=s('#trResult .tarot-result-card');
  const reading={};
  ['.hit-cite','.tarot-question-hook','.tr-flow','.tarot-synthesis',
   '.tarot-deep','.tr-warm-r44','.tr-cross-ref','.tail-hook',
   '.tr-guide-list','.tr-result-actions'].forEach((q)=>{reading[q]=s(q)});
  return {vw:innerWidth,ox:document.documentElement.scrollWidth-document.documentElement.clientWidth,
    card,grid:s('.tarot-result-card .tarot-grid'),
    wraps:[...document.querySelectorAll('.tarot-result-card .tarot-card-wrap')].map(R),
    reading,
    panel:s('.tarot-result-card .tarot-meaning-panel')};
}"""


def fail_if(cond: bool, msg: str, failures: list[str]) -> None:
    if cond:
        failures.append(msg)


def check_reading(label: str, st: dict, failures: list[str], desktop: bool) -> None:
    if not st.get("card") or not st["card"]["vis"]:
        failures.append(f"{label} 结果卡不可见：{st}")
        return
    fail_if(st["ox"] > 0, f"{label} 横向溢出：{st}", failures)
    center = st["card"]["x"] + st["card"]["w"] / 2
    for key, r in st["reading"].items():
        if not r or not r["vis"]:
            continue
        if desktop:
            if r["w"] > 641.5:
                failures.append(f"{label} {key} 桌面阅读层超过640：{r}")
            if abs((r["x"] + r["w"] / 2) - center) > 2.5:
                failures.append(f"{label} {key} 桌面阅读层未居中：{r}")
    panel = st.get("panel")
    if panel and panel["vis"] and desktop:
        if panel["w"] > 641.5 or abs((panel["x"] + panel["w"] / 2) - center) > 2.5:
            failures.append(f"{label} 牌义面板未收进阅读栏：{panel}")


def draw_quick(page, button: str) -> None:
    page.evaluate("(id)=>document.getElementById(id)?.click()", button)
    page.wait_for_selector("#trResult .tarot-result-card", timeout=10000)
    page.wait_for_timeout(650)


def main() -> int:
    try:
        from playwright.sync_api import sync_playwright
    except ImportError:
        print("probe_round100_tarot_result_composition SKIP-ENV: playwright 未安装")
        return 2
    port = next((p for p in range(9370, 9405) if free_port(p)), None)
    if port is None:
        print("probe_round100_tarot_result_composition SKIP-ENV: 无空闲端口")
        return 2
    srv = start_server(port, False)
    failures: list[str] = []
    try:
        if not wait_ready(port):
            print("probe_round100_tarot_result_composition SKIP-ENV: 服务未就绪")
            return 2
        base = f"http://127.0.0.1:{port}"
        with sync_playwright() as pw:
            browser = pw.chromium.launch()
            for label, vp, dark in (
                ("desktop1280", {"width": 1280, "height": 900}, False),
                ("boundary899", {"width": 899, "height": 900}, False),
                ("mobile390", {"width": 390, "height": 844}, False),
                ("narrow320-dark", {"width": 320, "height": 568}, True),
            ):
                ctx = browser.new_context(
                    viewport=vp, service_workers="block", timezone_id="Asia/Shanghai")
                seed = expanded_seed()
                if dark:
                    seed += "\nlocalStorage.setItem('uiTheme','dark');"
                ctx.add_init_script(seed)
                page = ctx.new_page()
                errors: list[str] = []
                page.on("pageerror", lambda e: errors.append(str(e)))
                page.goto(base + "/?view=tarot", wait_until="domcontentloaded")
                page.wait_for_timeout(500)
                page.fill("#tr_question", "我接下来三个月的工作方向该怎么选")
                draw_quick(page, "trQ3")
                # 展开一张牌义：三张牌的正文面板也必须进入同一阅读栏。
                page.evaluate("document.querySelector('.tarot-grid-three .tarot-meaning summary')?.click()")
                page.wait_for_timeout(180)
                st = page.evaluate(MEASURE)
                desktop = vp["width"] >= 900
                check_reading(label, st, failures, desktop)
                wraps = [w for w in st["wraps"] if w and w["vis"]]
                if len(wraps) != 3:
                    failures.append(f"{label} 三牌数量不对：{st['wraps']}")
                elif desktop:
                    for w in wraps:
                        if abs(w["w"] - 180) > 1.5 or abs(w["h"] - 270) > 1.5:
                            failures.append(f"{label} 桌面三牌未放大到180×270：{w}")
                else:
                    for w in wraps:
                        if abs(w["w"] - 180) < 1.5 and abs(w["h"] - 270) < 1.5:
                            failures.append(f"{label} 非桌面误用180×270：{w}")
                    if vp["width"] <= 520 and not (190 <= wraps[0]["h"] <= 225):
                        failures.append(f"{label} 移动三牌高度脱离原规则：{wraps}")
                if desktop and st["grid"] and st["grid"]["w"] < 700:
                    failures.append(f"{label} 牌阵网格被误收成文字栏：{st['grid']}")
                if errors:
                    failures.append(label + " 页面 JS 错误：" + " | ".join(errors[:3]))
                ctx.close()

            # 单牌：阅读层收栏保留，但单牌尺寸不被三牌规则放大。
            ctx = browser.new_context(
                viewport={"width": 1280, "height": 900}, service_workers="block",
                timezone_id="Asia/Shanghai")
            ctx.add_init_script(expanded_seed())
            page = ctx.new_page()
            errors = []
            page.on("pageerror", lambda e: errors.append(str(e)))
            page.goto(base + "/?view=tarot", wait_until="domcontentloaded")
            page.wait_for_timeout(500)
            draw_quick(page, "trQ1")
            st = page.evaluate(MEASURE)
            check_reading("desktop-single", st, failures, True)
            wraps = [w for w in st["wraps"] if w and w["vis"]]
            if len(wraps) != 1 or abs(wraps[0]["w"] - 140) > 1.5:
                failures.append(f"单牌被三牌尺寸误伤：{wraps}")
            if errors:
                failures.append("单牌 JS 错误：" + " | ".join(errors[:3]))
            ctx.close()

            # 凯尔特十字：空间型多牌阵不吃三牌放大，也不能横向溢出。
            ctx = browser.new_context(
                viewport={"width": 1280, "height": 1000}, service_workers="block",
                timezone_id="Asia/Shanghai")
            ctx.add_init_script(expanded_seed())
            page = ctx.new_page()
            errors = []
            page.on("pageerror", lambda e: errors.append(str(e)))
            page.goto(base + "/?view=tarot", wait_until="domcontentloaded")
            page.wait_for_timeout(500)
            page.evaluate("document.getElementById('tarotMoreBtn')?.click()")
            page.evaluate("document.querySelector('.pro-drawer.tarot-disclosure summary')?.click()")
            page.select_option("#tr_spread", "celtic")
            page.evaluate("document.getElementById('trSubmit')?.click()")
            page.wait_for_selector("#trResult .tarot-result-card", timeout=10000)
            page.wait_for_timeout(700)
            st = page.evaluate(MEASURE)
            check_reading("desktop-celtic", st, failures, True)
            wraps = [w for w in st["wraps"] if w and w["vis"]]
            if len(wraps) != 10:
                failures.append(f"凯尔特牌数不对：{len(wraps)}")
            if any(abs(w["w"] - 140) > 1.5 for w in wraps):
                failures.append(f"凯尔特被三牌尺寸误伤：{wraps[:3]}")
            if errors:
                failures.append("凯尔特 JS 错误：" + " | ".join(errors[:3]))
            ctx.close()
            browser.close()
    finally:
        stop_server(srv)
    if failures:
        print("probe_round100_tarot_result_composition FAIL")
        for f in failures:
            print(" -", f)
        return 1
    print("probe_round100_tarot_result_composition PASS desktop/boundary/mobile/dark/single/celtic")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
