#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""R130 ZCOOL 标题字体精确子集回归。

判据：
1. 冷首访只请求 zcool-kuaile-display-r130.woff2，不再请求旧 97KB 子集。
2. 线上静态服务下发的字体与仓库文件逐字节一致，体积保持 <35KB。
3. 标题层确实以 ZCOOL 为第一字体；库存字符除源字体本缺的「筊」外都可
   用该字体渲染（明星名/安全标题/静态标题不再大面积落回文楷）。
"""
import hashlib
import http.client
import json
import os
import subprocess
import sys
import time
import urllib.request

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
for _p in (ROOT, os.path.join(ROOT, "src")):
    if _p not in sys.path:
        sys.path.insert(0, _p)
try:
    sys.stdout.reconfigure(encoding="utf-8")
except Exception:
    pass

from probes.probe_round27_chat_hierarchy import free_port  # noqa: E402

FONT_REL = "web/static/fonts/zcool-kuaile-display-r130.woff2"
INV_REL = "assets-src/fonts/zcool-kuaile-needed.txt"
SOURCE_MISSING = {"筊"}  # 官方 ZCOOL 2.001 本无此 glyph；现网一直回退。


def start_server():
    app_port = next((p for p in range(9988, 10025) if free_port(p)), None)
    if app_port is None:
        raise RuntimeError("无空闲端口")
    env = dict(os.environ)
    env["PYTHONPATH"] = os.pathsep.join([ROOT, os.path.join(ROOT, "src")])
    env["PYTHONIOENCODING"] = "utf-8"
    env["BOOKS_LLM_DISABLE"] = "1"
    srv = subprocess.Popen(
        [sys.executable, "-m", "uvicorn", "web.app:app",
         "--host", "127.0.0.1", "--port", str(app_port),
         "--log-level", "warning"],
        stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, env=env)
    for _ in range(70):
        try:
            c = http.client.HTTPConnection("127.0.0.1", app_port, timeout=1)
            c.request("GET", "/api/health")
            if c.getresponse().status == 200:
                return srv, app_port
        except Exception:
            pass
        time.sleep(0.2)
    srv.terminate()
    raise RuntimeError("服务未就绪")


def main():
    from playwright.sync_api import sync_playwright
    font_path = os.path.join(ROOT, FONT_REL)
    inv_path = os.path.join(ROOT, INV_REL)
    font_bytes = open(font_path, "rb").read()
    inventory = open(inv_path, encoding="utf-8").read().replace("\n", "")
    font_size = len(font_bytes)
    font_sha = hashlib.sha256(font_bytes).hexdigest()
    srv, port = start_server()
    failures = []
    try:
        # 静态路由不能偷换文件：响应字节必须与仓库产物一致。
        url = f"http://127.0.0.1:{port}/static/fonts/zcool-kuaile-display-r130.woff2"
        with urllib.request.urlopen(url, timeout=5) as resp:
            body = resp.read()
        served_sha = hashlib.sha256(body).hexdigest()
        print("font-file", json.dumps({
            "size": font_size, "served": len(body), "sha256": font_sha[:16],
            "same": served_sha == font_sha,
        }, ensure_ascii=False))
        if served_sha != font_sha:
            failures.append("静态服务字体与仓库产物不一致")
        if not 10000 < font_size < 35000:
            failures.append(f"字体体积越界：{font_size}")

        with sync_playwright() as p:
            browser = p.chromium.launch(headless=True)
            ctx = browser.new_context(viewport={"width": 390, "height": 844},
                                      is_mobile=True, has_touch=True)
            page = ctx.new_page()
            page.goto(f"http://127.0.0.1:{port}/", wait_until="load", timeout=20000)
            page.wait_for_timeout(700)
            res = page.evaluate("""() => performance.getEntriesByType('resource')
              .filter(r => r.name.includes('zcool-kuaile'))
              .map(r => ({name: r.name, transfer: r.transferSize, encoded: r.encodedBodySize}))""")
            print("font-resources", json.dumps(res, ensure_ascii=False))
            if not any("zcool-kuaile-display-r130.woff2" in r["name"] for r in res):
                failures.append("冷首访未加载新 ZCOOL 显示子集")
            if any("zcool-kuaile-subset.woff2" in r["name"] for r in res):
                failures.append("冷首访仍请求旧 97KB ZCOOL 子集")
            transfers = [r["transfer"] for r in res
                         if "zcool-kuaile-display-r130.woff2" in r["name"]]
            if transfers and max(transfers) > 38000:
                failures.append(f"新字体传输体积异常：{transfers}")

            font_check = page.evaluate("""async ({inventory, sourceMissing}) => {
              await document.fonts.ready;
              const missing = [];
              for (const ch of inventory) {
                if (sourceMissing.includes(ch)) continue;
                if (!document.fonts.check('16px "ZCOOL KuaiLe"', ch)) missing.push(ch);
              }
              const ff = [...document.fonts].find(f => f.family === 'ZCOOL KuaiLe');
              const styleOf = (sel) => {
                const n = document.querySelector(sel);
                return n ? getComputedStyle(n).fontFamily : '';
              };
              return {
                faceStatus: ff ? ff.status : 'missing',
                missing,
                brand: styleOf('.brand-title'),
                auth: styleOf('.auth-wall-sign'),
                h2: styleOf('.card h2'),
              };
            }""", {"inventory": inventory, "sourceMissing": list(SOURCE_MISSING)})
            print("font-coverage", json.dumps({
                "faceStatus": font_check["faceStatus"],
                "missingCount": len(font_check["missing"]),
                "missing": "".join(font_check["missing"]),
                "brand": font_check["brand"][:80],
                "auth": font_check["auth"][:80],
                "h2": font_check["h2"][:80],
            }, ensure_ascii=False))
            if font_check["faceStatus"] != "loaded":
                failures.append(f"ZCOOL FontFace 未 loaded：{font_check['faceStatus']}")
            if font_check["missing"]:
                failures.append("库存字符未覆盖：" + "".join(font_check["missing"]))
            for key in ("brand", "auth", "h2"):
                if "ZCOOL KuaiLe" not in font_check[key]:
                    failures.append(f"{key} 计算字体未以 ZCOOL 为第一选择：{font_check[key]}")
            ctx.close()
            browser.close()
    finally:
        srv.terminate()
        try:
            srv.wait(timeout=3)
        except Exception:
            srv.kill()
    if failures:
        print("probe_round130_zcool_font_budget FAIL")
        for f in failures:
            print(" -", f)
        return 1
    print("probe_round130_zcool_font_budget PASS")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
