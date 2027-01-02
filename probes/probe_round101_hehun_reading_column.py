#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""probe_round101_hehun_reading_column.py — 第一百零一轮合婚桌面阅读栏回归。

判据：
1. ≥900px 合婚 quick-read/warm 正文/行动/提示/交叉引用/尾钩/聊天入口/品牌尾 ≤640px 且居中。
2. hero 保持中央视觉焦点；calc-grid、pill-row、干支/技术/大运折叠保留宽数据区。
3. 899px 以下、移动和深色窄屏不套桌面 cap，真实合婚无横向溢出/JS 错误。
4. 分享/存这对/邀请/聊聊行动仍可见可达，技术折叠展开不溢出。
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
 const R=n=>{if(!n)return null;const r=n.getBoundingClientRect();return {
  x:r.x,w:r.width,h:r.height,r:r.right,vis:n.checkVisibility(),
  sw:n.scrollWidth,cw:n.clientWidth}};
 const s=q=>R(document.querySelector(q));
 const read={};
 ['.hh-quick','.warm-wrap','.result-actions','.hh-notes','.cross-ref',
  '.tail-hook','.card-brand'].forEach(q=>read[q]=s('#hhResult '+q));
 const tech={};
 ['.calc-grid','.pill-row','.hh-coord','.paipan-fold','.hh-dayun-fold'].forEach(q=>tech[q]=s('#hhResult '+q));
 return {vw:innerWidth,ox:document.documentElement.scrollWidth-document.documentElement.clientWidth,
  card:s('#hhResult > .card'),hero:s('#hhResult .hh-hero'),read,tech,
  actions:[...document.querySelectorAll('#hhResult .result-actions button')].map(R),
  chatInActions:!!document.querySelector('#hhResult .hh-result-actions [data-chat-entry]'),
  chatCount:document.querySelectorAll('#hhResult [data-chat-entry]').length};
}"""


def submit_hehun(page, base: str) -> None:
    page.goto(base + "/?view=hehun", wait_until="domcontentloaded")
    page.wait_for_timeout(650)
    # R212：已建档首层把我侧收进摘要；本探针测结果阅读栏，
    # 按真实“点改”路径先展开再填完整用例。
    page.evaluate("() => { const d = document.getElementById('hhSelfCompact'); if (d) d.open = true; }")
    for key, value in {
        "hh_a_year": "1995", "hh_a_month": "5", "hh_a_day": "20",
        "hh_b_year": "1992", "hh_b_month": "8", "hh_b_day": "15",
    }.items():
        page.fill("#" + key, value)
    page.select_option("#hh_a_gender", "女")
    page.select_option("#hh_b_gender", "男")
    page.evaluate("document.getElementById('hhSubmit')?.click()")
    page.wait_for_selector("#hhResult .hh-hero", timeout=10000)
    page.wait_for_timeout(800)


def main() -> int:
    try:
        from playwright.sync_api import sync_playwright
    except ImportError:
        print("probe_round101_hehun_reading_column SKIP-ENV: playwright 未安装")
        return 2
    port = next((p for p in range(9405, 9440) if free_port(p)), None)
    if port is None:
        print("probe_round101_hehun_reading_column SKIP-ENV: 无空闲端口")
        return 2
    srv = start_server(port, False)
    failures: list[str] = []
    try:
        if not wait_ready(port):
            print("probe_round101_hehun_reading_column SKIP-ENV: 服务未就绪")
            return 2
        base = f"http://127.0.0.1:{port}"
        with sync_playwright() as pw:
            browser = pw.chromium.launch()
            for label, vp, dark in (
                ("desktop1280", {"width": 1280, "height": 1000}, False),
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
                submit_hehun(page, base)
                st = page.evaluate(MEASURE)
                if not st["card"] or not st["card"]["vis"]:
                    failures.append(f"{label} 合婚结果卡不可见：{st}")
                    ctx.close()
                    continue
                if st["ox"] > 0:
                    failures.append(f"{label} 横向溢出：{st}")
                center = st["card"]["x"] + st["card"]["w"] / 2
                desktop = vp["width"] >= 900
                for key, r in st["read"].items():
                    if not r or not r["vis"]:
                        failures.append(f"{label} 阅读层缺失 {key}：{st['read']}")
                        continue
                    if desktop:
                        if r["w"] > 641.5:
                            failures.append(f"{label} {key} 超过640：{r}")
                        if abs((r["x"] + r["w"] / 2) - center) > 2.5:
                            failures.append(f"{label} {key} 未居中：{r}")
                    elif vp["width"] >= 681 and key in (".warm-wrap", ".result-actions") and r["w"] <= 641.5:
                        failures.append(f"{label} 899px边界误套桌面cap：{key} {r}")
                if desktop:
                    for key in (".calc-grid", ".pill-row", ".hh-coord", ".paipan-fold", ".hh-dayun-fold"):
                        r = st["tech"].get(key)
                        if not r or not r["vis"]:
                            failures.append(f"{label} 技术区缺失 {key}：{st['tech']}")
                        elif r["w"] < 700:
                            failures.append(f"{label} 技术区被误收窄 {key}：{r}")
                acts = [a for a in st["actions"] if a and a["vis"]]
                if len(acts) < 4:
                    failures.append(f"{label} 行动按钮缺失：{st['actions']}")
                if not st.get("chatInActions") or st.get("chatCount") != 1:
                    failures.append(f"{label} 聊天主钮未进行动排或不唯一：{st}")
                for a in acts:
                    if a["h"] < 40:
                        failures.append(f"{label} 行动目标过矮：{a}")
                # 技术折叠展开后也不许把内容挤出卡片或页面。
                for sel in (".hh-coord > summary", ".paipan-fold > summary", ".hh-dayun-fold > summary"):
                    page.evaluate("(q)=>document.querySelector(q)?.click()", sel)
                    page.wait_for_timeout(120)
                opened = page.evaluate(MEASURE)
                if opened["ox"] > 0:
                    failures.append(f"{label} 技术折叠展开后横向溢出：{opened}")
                for key, r in opened["tech"].items():
                    if r and r["vis"] and r["sw"] > r["cw"] + 2 and key != ".pill-row":
                        failures.append(f"{label} 技术区内向溢出 {key}：{r}")
                if errors:
                    failures.append(label + " 页面 JS 错误：" + " | ".join(errors[:3]))
                ctx.close()
            browser.close()
    finally:
        stop_server(srv)
    if failures:
        print("probe_round101_hehun_reading_column FAIL")
        for f in failures:
            print(" -", f)
        return 1
    print("probe_round101_hehun_reading_column PASS desktop/boundary/mobile/dark/tech-folds")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
