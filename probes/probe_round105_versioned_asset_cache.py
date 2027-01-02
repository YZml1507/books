#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""probe_round105_versioned_asset_cache.py — 第一百零五轮版本化主资源缓存回归。

判据：
1. /static/app.js 与 /static/styles.css 裸 URL 仍 no-cache+ETag，GET/HEAD 同口径。
2. 带 ?v=<shell-hash> 的同路径发 public,max-age=31536000,immutable。
3. 浏览器首次加载后 reload 不再为两个版本化主资源发网络请求。
"""
from __future__ import annotations

import os
import re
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

IMMUTABLE = "public, max-age=31536000, immutable"


def main() -> int:
    failures: list[str] = []
    client = TestClient(app)
    sw = open(os.path.join(ROOT, "web/static/sw.js"), encoding="utf-8").read()
    m = re.search(r"books-shell-(\w+)", sw)
    shell = m.group(1) if m else "test"
    for path in ("/static/app.js", "/static/styles.css"):
        bare = client.get(path, headers={"Accept-Encoding": "identity"})
        ver = client.get(path + "?v=" + shell, headers={"Accept-Encoding": "identity"})
        ver_head = client.head(path + "?v=" + shell, headers={"Accept-Encoding": "identity"})
        if bare.headers.get("cache-control") != "no-cache":
            failures.append(f"{path} 裸URL缓存异常：{bare.headers.get('cache-control')}")
        if ver.headers.get("cache-control") != IMMUTABLE:
            failures.append(f"{path} 版本URL未immutable：{ver.headers.get('cache-control')}")
        for key in ("etag", "content-length", "cache-control"):
            if ver.headers.get(key) != ver_head.headers.get(key):
                failures.append(f"{path} 版本GET/HEAD {key} 分裂：{ver.headers.get(key)} vs {ver_head.headers.get(key)}")
        if len(ver.content) != len(bare.content):
            failures.append(f"{path} 版本/裸URL字节不一致：{len(ver.content)}/{len(bare.content)}")

    try:
        from playwright.sync_api import sync_playwright
    except ImportError:
        print("probe_round105_versioned_asset_cache SKIP-ENV: playwright 未安装")
        return 2
    port = next((p for p in range(9600, 9635) if free_port(p)), None)
    if port is None:
        print("probe_round105_versioned_asset_cache SKIP-ENV: 无空闲端口")
        return 2
    srv = start_server(port, False)
    try:
        if not wait_ready(port):
            print("probe_round105_versioned_asset_cache SKIP-ENV: 服务未就绪")
            return 2
        with sync_playwright() as pw:
            browser = pw.chromium.launch()
            ctx = browser.new_context(
                viewport={"width": 390, "height": 844}, service_workers="block",
                timezone_id="Asia/Shanghai")
            ctx.add_init_script(expanded_seed())
            page = ctx.new_page()
            errors: list[str] = []
            page.on("pageerror", lambda e: errors.append(str(e)))
            hits: list[tuple[str, int]] = []
            page.on("response", lambda r: hits.append((r.url, r.status)))
            page.goto(f"http://127.0.0.1:{port}/", wait_until="networkidle")
            first_assets = [x for x in hits if "/static/app.js" in x[0] or "/static/styles.css" in x[0]]
            if len(first_assets) < 2:
                failures.append(f"首载主资源缺失：{first_assets}")
            hits.clear()
            page.reload(wait_until="networkidle")
            # Playwright 的 response 事件对缓存命中也可能出现；resource timing
            # 才是用户侧事实——transferSize=0/duration=0 表示没有再占网络往返。
            timings = page.evaluate("""performance.getEntriesByType('resource')
              .filter(e=>e.name.includes('/static/app.js')||e.name.includes('/static/styles.css'))
              .map(e=>({name:e.name,transferSize:e.transferSize,encodedBodySize:e.encodedBodySize,duration:e.duration}))""")
            hot = [t for t in timings if "/static/app.js" in t["name"] or "/static/styles.css" in t["name"]]
            if len(hot) < 2 or any(t["transferSize"] != 0 or t["duration"] > 1 for t in hot):
                failures.append(f"reload 主资源仍占网络往返：{hot}")
            st = page.evaluate("""() => ({ox:document.documentElement.scrollWidth-document.documentElement.clientWidth,
              grid:!!document.querySelector('#funcGrid')?.checkVisibility(),more:!!document.querySelector('#funcMoreBtn')?.checkVisibility()})""")
            if st["ox"] > 0 or not st["grid"] or not st["more"]:
                failures.append(f"reload 后首页布局异常：{st}")
            if errors:
                failures.append("页面 JS 错误：" + " | ".join(errors[:3]))
            ctx.close()
            browser.close()
    finally:
        stop_server(srv)
    if failures:
        print("probe_round105_versioned_asset_cache FAIL")
        for f in failures:
            print(" -", f)
        return 1
    print("probe_round105_versioned_asset_cache PASS versioned-immutable/bare-no-cache/reload-memory-cache")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
