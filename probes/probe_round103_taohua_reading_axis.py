#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""probe_round103_taohua_reading_axis.py — 第一百零三轮桃花桌面阅读轴回归。

判据：
1. ≥900px 桃花 hit-cite/横幅/warm/坐标与节奏折叠/提示/交叉引用/尾钩/品牌尾 ≤640px 且居中；R218 后聊天在 warm 内动作排，不再单独落卡尾。
2. 899px 以下、移动和深色窄屏保持原流体布局，真实桃花无横向溢出/JS 错误。
3. 判词双卡、气质画像/分享/聊聊行动仍可见可达，轻量技术折叠展开不溢出。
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
 ['.hit-cite','.deco-banner','.warm-wrap','.warm-pro-fold','.th-rhythm-fold',
  '.th-notes','.cross-ref','.tail-hook','.th-result-actions','.card-brand']
  .forEach(q=>read[q]=s('#thResult '+q));
 return {vw:innerWidth,ox:document.documentElement.scrollWidth-document.documentElement.clientWidth,
  card:s('#thResult .th-result-card'),read,
  keyCards:[...document.querySelectorAll('#thResult .th-key-card')].map(R),
  actions:[...document.querySelectorAll('#thResult .th-result-actions button, #thResult .th-result-actions .fav-btn, #thResult .th-result-card > .chat-entry')].map(R)};
}"""


def submit_taohua(page, base: str) -> None:
    page.goto(base + "/?view=taohua", wait_until="domcontentloaded")
    page.wait_for_timeout(650)
    for key, value in {"th_year": "1995", "th_month": "5", "th_day": "20"}.items():
        page.fill("#" + key, value)
    page.select_option("#th_gender", "女")
    page.evaluate("document.getElementById('thSubmit')?.click()")
    page.wait_for_selector("#thResult .th-result-card .warm-wrap", timeout=10000)
    page.wait_for_timeout(800)


def main() -> int:
    try:
        from playwright.sync_api import sync_playwright
    except ImportError:
        print("probe_round103_taohua_reading_axis SKIP-ENV: playwright 未安装")
        return 2
    port = next((p for p in range(9525, 9560) if free_port(p)), None)
    if port is None:
        print("probe_round103_taohua_reading_axis SKIP-ENV: 无空闲端口")
        return 2
    srv = start_server(port, False)
    failures: list[str] = []
    try:
        if not wait_ready(port):
            print("probe_round103_taohua_reading_axis SKIP-ENV: 服务未就绪")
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
                submit_taohua(page, base)
                st = page.evaluate(MEASURE)
                if not st["card"] or not st["card"]["vis"]:
                    failures.append(f"{label} 桃花结果卡不可见：{st}")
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
                    elif vp["width"] >= 681 and key in (".warm-wrap", ".deco-banner") and r["w"] <= 641.5:
                        failures.append(f"{label} 899px边界误套桌面cap：{key} {r}")
                keys = [r for r in st["keyCards"] if r and r["vis"]]
                if len(keys) < 2:
                    failures.append(f"{label} 判词/缘分入口卡缺失：{st['keyCards']}")
                acts = [a for a in st["actions"] if a and a["vis"]]
                if len(acts) < 3:
                    failures.append(f"{label} 桃花行动按钮缺失：{st['actions']}")
                for a in acts:
                    if a["h"] < 36:
                        failures.append(f"{label} 行动目标过矮：{a}")
                page.evaluate(r"""() => {
                  [...document.querySelectorAll('#thResult .warm-pro-fold > summary, #thResult .th-rhythm-fold > summary')]
                    .forEach(n=>n.click());
                }""")
                page.wait_for_timeout(220)
                opened = page.evaluate(MEASURE)
                if opened["ox"] > 0:
                    failures.append(f"{label} 技术折叠展开后横向溢出：{opened}")
                for key in (".warm-pro-fold", ".th-rhythm-fold"):
                    r = opened["read"].get(key)
                    if r and r["sw"] > r["cw"] + 2:
                        failures.append(f"{label} 技术折叠内向溢出 {key}：{r}")
                if errors:
                    failures.append(label + " 页面 JS 错误：" + " | ".join(errors[:3]))
                ctx.close()
            browser.close()
    finally:
        stop_server(srv)
    if failures:
        print("probe_round103_taohua_reading_axis FAIL")
        for f in failures:
            print(" -", f)
        return 1
    print("probe_round103_taohua_reading_axis PASS desktop/boundary/mobile/dark/tech-folds")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
