#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""probe_round104_css_minified_serving.py — 第一百零四轮 CSS 服务时压缩回归。

判据：
1. GET /static/styles.css 返回 rcssmin 产物而非 496KB 源文件，且显著小于源文件。
2. GET/HEAD 同 ETag、同 Content-Length；ETag 二次请求返回 304。
3. app.js 既有压缩路由同样 GET/HEAD 同口径（R104 顺手修复的分裂）。
4. 浏览器真实加载首页时 CSSOM 生效（品牌/宫格/底部导航关键布局正常），无横向溢出/JS 错误。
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

from fastapi.testclient import TestClient  # noqa: E402

from probes.probe_round27_chat_hierarchy import free_port  # noqa: E402
from probes.probe_round29_daily_card import expanded_seed  # noqa: E402
from probes.probe_round99_muyu_write_gate import start_server, stop_server, wait_ready  # noqa: E402
from web.app import app  # noqa: E402


def main() -> int:
    failures: list[str] = []
    try:
        import rcssmin
    except ImportError:
        print("probe_round104_css_minified_serving SKIP-ENV: rcssmin 未安装")
        return 2
    raw = open(os.path.join(ROOT, "web/static/styles.css"), encoding="utf-8").read()
    mini = rcssmin.cssmin(raw).encode("utf-8")
    client = TestClient(app)
    got = client.get("/static/styles.css", headers={"Accept-Encoding": "identity"})
    head = client.head("/static/styles.css", headers={"Accept-Encoding": "identity"})
    if got.status_code != 200 or head.status_code != 200:
        failures.append(f"styles GET/HEAD 状态异常：{got.status_code}/{head.status_code}")
    if got.content != mini:
        failures.append(f"styles GET 不是精确 rcssmin 产物：{len(got.content)}/{len(mini)}")
    if len(got.content) >= len(raw.encode("utf-8")) * 0.85:
        failures.append(f"styles 压缩收益不足：{len(got.content)} raw={len(raw.encode('utf-8'))}")
    for key in ("etag", "content-length", "cache-control"):
        if got.headers.get(key) != head.headers.get(key):
            failures.append(f"styles GET/HEAD {key} 分裂：{got.headers.get(key)} vs {head.headers.get(key)}")
    again = client.get("/static/styles.css", headers={
        "Accept-Encoding": "identity", "If-None-Match": got.headers.get("etag", "")})
    if again.status_code != 304:
        failures.append(f"styles ETag 未304：{again.status_code}")
    js_get = client.get("/static/app.js", headers={"Accept-Encoding": "identity"})
    js_head = client.head("/static/app.js", headers={"Accept-Encoding": "identity"})
    for key in ("etag", "content-length", "cache-control"):
        if js_get.headers.get(key) != js_head.headers.get(key):
            failures.append(f"appjs GET/HEAD {key} 分裂：{js_get.headers.get(key)} vs {js_head.headers.get(key)}")

    # 浏览器端到端确认压缩后的 CSSOM 没有破坏首页关键布局。
    try:
        from playwright.sync_api import sync_playwright
    except ImportError:
        print("probe_round104_css_minified_serving SKIP-ENV: playwright 未安装")
        return 2
    port = next((p for p in range(9565, 9600) if free_port(p)), None)
    if port is None:
        print("probe_round104_css_minified_serving SKIP-ENV: 无空闲端口")
        return 2
    srv = start_server(port, False)
    try:
        if not wait_ready(port):
            print("probe_round104_css_minified_serving SKIP-ENV: 服务未就绪")
            return 2
        with sync_playwright() as pw:
            browser = pw.chromium.launch()
            for label, vp in (("mobile390", {"width": 390, "height": 844}),
                              ("narrow320-dark", {"width": 320, "height": 568})):
                ctx = browser.new_context(
                    viewport=vp, service_workers="block", timezone_id="Asia/Shanghai")
                seed = expanded_seed()
                if "dark" in label:
                    seed += "\nlocalStorage.setItem('uiTheme','dark');"
                ctx.add_init_script(seed)
                page = ctx.new_page()
                errors: list[str] = []
                page.on("pageerror", lambda e: errors.append(str(e)))
                page.goto(f"http://127.0.0.1:{port}/", wait_until="domcontentloaded")
                page.wait_for_timeout(1300)
                st = page.evaluate(r"""() => {
                  const R=q=>{const n=document.querySelector(q);if(!n)return null;const r=n.getBoundingClientRect();
                    return {x:r.x,y:r.y,w:r.width,h:r.height,vis:n.checkVisibility(),disp:getComputedStyle(n).display}};
                  return {ox:document.documentElement.scrollWidth-document.documentElement.clientWidth,
                    brand:R('.brand'),grid:R('#funcGrid'),more:R('#funcMoreBtn'),nav:R('.bottom-nav'),
                    brandColor:getComputedStyle(document.querySelector('.brand')||document.body).color};
                }""")
                if st["ox"] > 0:
                    failures.append(f"{label} 压缩CSS后首页横向溢出：{st}")
                for key in ("brand", "grid", "more", "nav"):
                    if not st[key] or not st[key]["vis"] or st[key]["w"] <= 0:
                        failures.append(f"{label} 压缩CSS后首页关键件异常 {key}：{st}")
                if errors:
                    failures.append(label + " JS错误：" + " | ".join(errors[:3]))
                ctx.close()
            browser.close()
    finally:
        stop_server(srv)
    if failures:
        print("probe_round104_css_minified_serving FAIL")
        for f in failures:
            print(" -", f)
        return 1
    print("probe_round104_css_minified_serving PASS bytes/etag/head/browser-cssom")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
