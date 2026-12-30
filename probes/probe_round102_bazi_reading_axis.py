#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""probe_round102_bazi_reading_axis.py — 第一百零二轮八字桌面阅读轴回归。

判据：
1. ≥900px 排盘连续阅读/行动层 ≤640px 且沿结果卡中心轴居中。
2. saZone/动态小卡槽/result-detail-zone 技术数据区不被正文栏误压。
3. 899px 以下、移动和深色窄屏保持原流体布局，真实排盘无横向溢出/JS 错误。
4. 聊聊/分享/小惊喜/年度/K线行动仍可见可达，技术折叠展开不溢出。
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
  x:r.x,y:r.y,w:r.width,h:r.height,r:r.right,vis:n.checkVisibility(),
  sw:n.scrollWidth,cw:n.clientWidth,id:n.id||'',cls:String(n.className)}};
 const s=q=>R(document.querySelector(q));
 const read={};
 ['.warm-empathy','.warm-l0','.bazi-birthday','.hit-cite','.bazi-persona',
  '.bazi-pillar-strip','.warm-wrap','.cross-ref','.bz-action-panel',
  '.tail-hook','.card-brand'].forEach(q=>read[q]=s('.bazi-result-card > '+q));
 const tech={};
 ['.result-detail-zone','#fdCard','#gdCard','#crCard','#saCard','#icCard','#emCard','#ncCard'].forEach(q=>tech[q]=s('.bazi-result-card > '+q));
 return {vw:innerWidth,ox:document.documentElement.scrollWidth-document.documentElement.clientWidth,
  card:s('.bazi-result-card'),read,tech,
  actions:[...document.querySelectorAll('.bz-action-panel button, .bz-action-panel .chat-entry')].map(R),
  plateGrid:s('.bp-grid'),plateCells:[...document.querySelectorAll('.bp-cell')].map(R)};
}"""


def submit_bazi(page, base: str) -> None:
    page.goto(base + "/?view=bazi", wait_until="domcontentloaded")
    page.wait_for_timeout(650)
    for key, value in {"year": "1995", "month": "5", "day": "20"}.items():
        page.fill("#" + key, value)
    page.select_option("#gender", "女")
    page.evaluate("document.getElementById('submit')?.click()")
    page.wait_for_selector(".bazi-result-card .warm-wrap", timeout=12000)
    page.wait_for_timeout(900)


def main() -> int:
    try:
        from playwright.sync_api import sync_playwright
    except ImportError:
        print("probe_round102_bazi_reading_axis SKIP-ENV: playwright 未安装")
        return 2
    port = next((p for p in range(9445, 9480) if free_port(p)), None)
    if port is None:
        print("probe_round102_bazi_reading_axis SKIP-ENV: 无空闲端口")
        return 2
    srv = start_server(port, False)
    failures: list[str] = []
    try:
        if not wait_ready(port):
            print("probe_round102_bazi_reading_axis SKIP-ENV: 服务未就绪")
            return 2
        base = f"http://127.0.0.1:{port}"
        with sync_playwright() as pw:
            browser = pw.chromium.launch()
            for label, vp, dark in (
                ("desktop1280", {"width": 1280, "height": 1100}, False),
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
                submit_bazi(page, base)
                st = page.evaluate(MEASURE)
                if not st["card"] or not st["card"]["vis"]:
                    failures.append(f"{label} 排盘结果卡不可见：{st}")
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
                    elif vp["width"] >= 681 and key in (".warm-wrap", ".bazi-persona") and r["w"] <= 641.5:
                        failures.append(f"{label} 899px边界误套桌面cap：{key} {r}")
                if desktop:
                    for key in (".result-detail-zone", "#fdCard", "#gdCard", "#crCard", "#saCard", "#icCard", "#emCard", "#ncCard"):
                        r = st["tech"].get(key)
                        if not r:
                            failures.append(f"{label} 技术/动态卡槽缺失 {key}：{st['tech']}")
                        elif r["w"] < 700:
                            failures.append(f"{label} 技术/动态卡槽误收窄 {key}：{r}")
                acts = [a for a in st["actions"] if a and a["vis"]]
                if len(acts) < 4:
                    failures.append(f"{label} 八字行动按钮缺失：{st['actions']}")
                for a in acts:
                    if a["h"] < 36:
                        failures.append(f"{label} 行动目标过矮：{a}")
                # 细看/生辰小卡/流年/排盘等技术折叠展开后仍不许溢出。
                page.evaluate(r"""() => {
                  [...document.querySelectorAll('.bazi-result-card .result-detail-zone details > summary')]
                    .slice(0,4).forEach(n=>n.click());
                }""")
                page.wait_for_timeout(250)
                opened = page.evaluate(MEASURE)
                if opened["ox"] > 0:
                    failures.append(f"{label} 技术折叠展开后横向溢出：{opened}")
                detail = opened["tech"].get(".result-detail-zone")
                if detail and detail["sw"] > detail["cw"] + 2:
                    failures.append(f"{label} 技术详情内向溢出：{detail}")
                cells = [c for c in opened["plateCells"] if c and c["vis"]]
                if len(cells) >= 4:
                    same_first_row = abs(cells[0]["y"] - cells[1]["y"]) < 2
                    third_below = cells[2]["y"] > cells[1]["y"] + 20
                    if vp["width"] <= 380 and not third_below:
                        failures.append(f"{label} 320/380四柱未改2×2：{cells[:4]}")
                    if vp["width"] >= 390 and not same_first_row:
                        failures.append(f"{label} ≥390四柱未保持四列：{cells[:4]}")
                if errors:
                    failures.append(label + " 页面 JS 错误：" + " | ".join(errors[:3]))
                ctx.close()
            browser.close()
    finally:
        stop_server(srv)
    if failures:
        print("probe_round102_bazi_reading_axis FAIL")
        for f in failures:
            print(" -", f)
        return 1
    print("probe_round102_bazi_reading_axis PASS desktop/boundary/mobile/dark/tech-folds")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
