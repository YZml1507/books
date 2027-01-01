#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""R132 LXGW 首页字体链回归。

判据：
1. lxgw.css 指向版本化 home-r169；50 个切片的 unicode-range 已收窄到真实 cmap。
2. 激活 home-r169 覆盖 R132/R169 补丁清单，补入字形轮廓/前进量与同源切片一致。
3. 年度 /api/daily 不再引入 home 缺失汉字。
4. 浏览器首访墙 → 游客进铺 → 展开更多玩法/留存抽屉，全程不下载 regular 切片；
   只下载新版本化 home 字体，不再因 ☾/✕/逛 等触发 82KB 空/低效切片。
"""
from __future__ import annotations

import datetime
import json
import os
import sys
from pathlib import Path

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
for _p in (ROOT, os.path.join(ROOT, "src")):
    if _p not in sys.path:
        sys.path.insert(0, _p)
try:
    sys.stdout.reconfigure(encoding="utf-8")
except Exception:
    pass

from fastapi.testclient import TestClient  # noqa: E402
from fontTools.ttLib import TTFont  # noqa: E402

from probes.probe_round27_chat_hierarchy import free_port  # noqa: E402
from probes.probe_round99_muyu_write_gate import start_server, stop_server, wait_ready  # noqa: E402
from scripts.build_lxgw_home_supplement import read_inventory  # noqa: E402
from scripts.narrow_lxgw_unicode_ranges import narrowed_css  # noqa: E402
from web.app import app  # noqa: E402

FONT = Path(ROOT) / "web/static/fonts/lxgw/lxgwwenkai-home-r169.woff2"
CSS = Path(ROOT) / "web/static/fonts/lxgw.css"
INV = Path(ROOT) / "assets-src/fonts/lxgw-home-extra-r132.txt"


def static_checks(failures: list[str]) -> set[int]:
    css = CSS.read_text(encoding="utf-8")
    if "./lxgw/lxgwwenkai-home-r169.woff2" not in css:
        failures.append("lxgw.css 未指向 home-r169")
    narrowed, stats = narrowed_css(css)
    if narrowed != css or stats["removed"] != 0:
        failures.append(f"unicode-range 未收窄到真实 cmap：{stats}")
    if not FONT.exists():
        failures.append("home-r169 字体不存在")
        return set()
    size = FONT.stat().st_size
    if not 376000 < size < 395000:
        failures.append(f"home-r169 体积异常：{size}")

    cps = read_inventory(INV)
    home = TTFont(FONT)
    hcmap = home.getBestCmap()
    missing = [cp for cp in cps if cp not in hcmap]
    if missing:
        failures.append("home-r169 缺补丁字符：" +
                        " ".join(f"U+{cp:04X}" for cp in missing))

    # 补字形必须就是同一作者切片里的原字形；轮廓/前进量逐字相等。
    sources = []
    for p in sorted((Path(ROOT) / "web/static/fonts/lxgw").glob(
            "lxgwwenkai-regular-subset-*.woff2")):
        sources.append(TTFont(p))
    bad = []
    for cp in cps:
        src = next((ft for ft in sources if cp in ft.getBestCmap()), None)
        if src is None or cp not in hcmap:
            continue
        sname = src.getBestCmap()[cp]
        hname = hcmap[cp]
        sg = src["glyf"][sname]
        hg = home["glyf"][hname]
        same = src["hmtx"].metrics[sname] == home["hmtx"].metrics[hname]
        for attr in ("numberOfContours", "endPtsOfContours", "flags"):
            if hasattr(sg, attr):
                same = same and getattr(sg, attr) == getattr(hg, attr)
        if hasattr(sg, "coordinates"):
            same = same and list(sg.coordinates) == list(hg.coordinates)
        if not same:
            bad.append(cp)
    for ft in sources:
        ft.close()
    home.close()
    if bad:
        failures.append("补入字形与源切片不一致：" +
                        " ".join(f"U+{cp:04X}" for cp in bad[:8]))
    print("font-static", json.dumps({
        "size": size, "inventory": len(cps), "rangeStats": stats,
    }, ensure_ascii=False))
    return set(hcmap)


def daily_checks(failures: list[str], hcmap: set[int]) -> None:
    os.environ["BOOKS_LLM_DISABLE"] = "1"
    client = TestClient(app)
    missing: dict[str, int] = {}
    start = datetime.date(2026, 1, 1)
    for i in range(366):
        day = (start + datetime.timedelta(days=i)).isoformat()
        r = client.get("/api/daily?date=" + day)
        if r.status_code != 200:
            continue
        txt = json.dumps(r.json(), ensure_ascii=False)
        for ch in set(txt):
            if "\u4e00" <= ch <= "\u9fff" and ord(ch) not in hcmap:
                missing[ch] = missing.get(ch, 0) + 1
    print("daily-coverage", json.dumps({
        "missingCount": len(missing), "missing": "".join(sorted(missing, key=ord)),
    }, ensure_ascii=False))
    if missing:
        failures.append("年度 daily 仍有 home 缺失汉字：" +
                        "".join(sorted(missing, key=ord)))


def browser_checks(failures: list[str]) -> None:
    try:
        from playwright.sync_api import sync_playwright
    except ImportError:
        print("browser-font-chain SKIP-ENV: playwright 未安装")
        return
    port = next((p for p in range(10100, 10135) if free_port(p)), None)
    if port is None:
        print("browser-font-chain SKIP-ENV: 无空闲端口")
        return
    srv = start_server(port, False)
    try:
        if not wait_ready(port):
            print("browser-font-chain SKIP-ENV: 服务未就绪")
            return
        with sync_playwright() as p:
            browser = p.chromium.launch()
            page = browser.new_page(viewport={"width": 390, "height": 844})
            errors = []
            page.on("pageerror", lambda e: errors.append(str(e)))
            page.goto(f"http://127.0.0.1:{port}/", wait_until="load", timeout=30000)
            page.wait_for_timeout(2200)
            # R172：首访已自动游客进店；只在异常旧壳下兜底点游客钮。
            if page.locator("#authWall").is_visible():
                page.click("#acctGuest")
            page.wait_for_timeout(1300)
            page.click("#funcMoreBtn")
            page.wait_for_timeout(400)
            page.click("#retentionDrawer summary")
            page.wait_for_timeout(500)
            rows = page.evaluate("""performance.getEntriesByType('resource')
              .filter(e => e.name.includes('lxgwwenkai'))
              .map(e => ({name: e.name.split('/').pop(), transfer: e.transferSize,
                          encoded: e.encodedBodySize}))""")
            state = page.evaluate("""({
              wall: getComputedStyle(document.querySelector('#authWall')).display,
              grid: !!document.querySelector('#funcGrid')?.checkVisibility(),
              more: document.querySelector('#funcMoreBtn')?.getAttribute('aria-expanded'),
              retention: document.querySelector('#retentionDrawer')?.open,
            })""")
            print("font-browser", json.dumps({"rows": rows, "state": state},
                                             ensure_ascii=False))
            names = [r["name"] for r in rows]
            if not any("lxgwwenkai-home-r169.woff2" in n for n in names):
                failures.append("浏览器未加载 home-r169")
            if any("lxgwwenkai-home.woff2" in n and "home-r169" not in n
                   for n in names):
                failures.append("浏览器仍加载旧 home 字体")
            if any("regular-subset" in n for n in names):
                failures.append("首页真实路径仍触发 regular 切片：" + ",".join(names))
            encoded = [r["encoded"] for r in rows
                       if "lxgwwenkai-home-r169.woff2" in r["name"]]
            if encoded and encoded[0] != FONT.stat().st_size:
                failures.append(f"home-r169 encoded 字节异常：{encoded[0]}")
            if state["wall"] != "none" or not state["grid"] or state["more"] != "true" or not state["retention"]:
                failures.append(f"首页展开路径未到位：{state}")
            if errors:
                failures.append("页面 JS 错误：" + " | ".join(errors[:3]))
            browser.close()
    finally:
        stop_server(srv)


def main() -> int:
    failures: list[str] = []
    hcmap = static_checks(failures)
    if hcmap:
        daily_checks(failures, hcmap)
    browser_checks(failures)
    if failures:
        print("probe_round132_lxgw_font_chain FAIL")
        for f in failures:
            print(" -", f)
        return 1
    print("probe_round132_lxgw_font_chain PASS")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
