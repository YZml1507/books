#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""R131 主 JS/CSS Brotli/zopfli-gzip 内容协商回归。

判据：
1. 支持 br 的请求拿到 Content-Encoding: br，gzip 主路径使用 zopfli 预压缩；
   两者解压后都与本地 jsmin/rcssmin 产物逐字节一致，identity/br;q=0 保留回退。
2. Vary/Cache-Control/HEAD 语义不被破坏。
3. 真实 Chromium 冷首访中 app.js/styles.css 传输体积进入 Brotli 档，
   不再按 gzip 档传输。
"""
import gzip
import http.client
import json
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

import brotli  # noqa: E402
import jsmin  # noqa: E402
import rcssmin  # noqa: E402
from zopfli.gzip import compress as zopfli_compress  # noqa: E402
from probes.probe_round27_chat_hierarchy import free_port  # noqa: E402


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


def fetch(port, path, accept_encoding, method="GET"):
    c = http.client.HTTPConnection("127.0.0.1", port, timeout=8)
    c.request(method, path, headers={"Accept-Encoding": accept_encoding})
    resp = c.getresponse()
    body = resp.read()
    headers = {k.lower(): v for k, v in resp.getheaders()}
    status = resp.status
    c.close()
    return status, headers, body


def decoded(body, encoding):
    if encoding == "br":
        return brotli.decompress(body)
    if encoding == "gzip":
        return gzip.decompress(body)
    return body


def main():
    expected = {
        "app": jsmin.jsmin(open(os.path.join(ROOT, "web/static/app.js"),
                                 encoding="utf-8").read()).encode("utf-8"),
        "css": rcssmin.cssmin(open(os.path.join(ROOT, "web/static/styles.css"),
                                    encoding="utf-8").read()).encode("utf-8"),
    }
    paths = {"app": "/static/app.js?v=r131", "css": "/static/styles.css?v=r131"}
    srv, port = start_server()
    failures = []
    report = {"assets": {}, "browser": {}}
    try:
        for key, path in paths.items():
            want = expected[key]
            br_len = len(brotli.compress(want, quality=9))
            gz_len = len(zopfli_compress(want, numiterations=2))
            rows = []
            cases = [
                ("browser", "gzip, deflate, br, zstd", "br"),
                ("gzip-only", "gzip", "gzip"),
                ("identity", "identity", ""),
                ("br-disabled", "br;q=0", ""),
                ("gzip-br-disabled", "gzip, br;q=0", "gzip"),
                ("wildcard", "*", "br"),
                ("uppercase", "BR", "br"),
                ("gzip-preferred", "gzip;q=1, br;q=0.1", "gzip"),
                ("br-preferred", "gzip;q=0.1, br;q=1", "br"),
            ]
            for label, ae, expected_enc in cases:
                status, headers, body = fetch(port, path, ae)
                enc = headers.get("content-encoding", "")
                try:
                    raw = decoded(body, enc)
                    same = raw == want
                except Exception:
                    same = False
                    raw = b""
                rows.append({"case": label, "status": status, "enc": enc,
                             "len": len(body), "same": same})
                if status != 200:
                    failures.append(f"{key}/{label} 状态异常：{status}")
                if enc != expected_enc:
                    failures.append(f"{key}/{label} 编码错：{enc!r} != {expected_enc!r}")
                if not same:
                    failures.append(f"{key}/{label} 解压字节与本地压缩源不一致")
                if expected_enc == "gzip" and len(body) != gz_len:
                    failures.append(f"{key}/{label} gzip 长度错：{len(body)} != {gz_len}")
                if "accept-encoding" not in headers.get("vary", "").lower():
                    failures.append(f"{key}/{label} 缺 Vary: Accept-Encoding")
                if "immutable" not in headers.get("cache-control", ""):
                    failures.append(f"{key}/{label} 版本化缓存语义丢失")
            status, headers, body = fetch(port, path, "gzip, br", method="HEAD")
            if status != 200 or body:
                failures.append(f"{key}/HEAD 状态或body异常：{status}/{len(body)}")
            if headers.get("content-encoding") != "br":
                failures.append(f"{key}/HEAD 未继承 br 内容协商")
            if headers.get("content-length") != str(br_len):
                failures.append(
                    f"{key}/HEAD content-length 错：{headers.get('content-length')} != {br_len}")
            status, headers, body = fetch(port, path, "gzip", method="HEAD")
            if status != 200 or body or headers.get("content-encoding") != "gzip":
                failures.append(f"{key}/gzip HEAD 协商异常：{status}/{len(body)}/{headers.get('content-encoding')}")
            if headers.get("content-length") != str(gz_len):
                failures.append(
                    f"{key}/gzip HEAD content-length 错：{headers.get('content-length')} != {gz_len}")
            report["assets"][key] = {"brLen": br_len, "gzLen": gz_len,
                                      "rawLen": len(want), "cases": rows}

        from playwright.sync_api import sync_playwright
        with sync_playwright() as p:
            browser = p.chromium.launch(headless=True)
            ctx = browser.new_context(viewport={"width": 390, "height": 844},
                                      is_mobile=True, has_touch=True)
            page = ctx.new_page()
            page.goto(f"http://127.0.0.1:{port}/", wait_until="load", timeout=20000)
            page.wait_for_timeout(700)
            res = page.evaluate("""() => performance.getEntriesByType('resource')
              .filter(r => r.name.includes('/static/app.js') || r.name.includes('/static/styles.css'))
              .map(r => ({name: r.name, transfer: r.transferSize, encoded: r.encodedBodySize, decoded: r.decodedBodySize}))""")
            print("browser-resources", json.dumps(res, ensure_ascii=False))
            appres = [r for r in res if "/static/app.js" in r["name"]]
            cssres = [r for r in res if "/static/styles.css" in r["name"]]
            report["browser"] = {"app": appres, "css": cssres}
            if not appres or not cssres:
                failures.append("浏览器冷首访缺 app.js/styles.css resource timing")
            if appres and max(r["transfer"] for r in appres) > 310000:
                failures.append(f"app.js 浏览器传输未进 Brotli 档：{appres}")
            if cssres and max(r["transfer"] for r in cssres) > 60000:
                failures.append(f"styles.css 浏览器传输未进 Brotli 档：{cssres}")
            ctx.close()
            browser.close()
    finally:
        srv.terminate()
        try:
            srv.wait(timeout=3)
        except Exception:
            srv.kill()
    print("round131-report", json.dumps({
        "assets": {k: {"brLen": v["brLen"], "gzLen": v["gzLen"], "rawLen": v["rawLen"]}
                   for k, v in report["assets"].items()},
    }, ensure_ascii=False))
    if failures:
        print("probe_round131_brotli_static_assets FAIL")
        for f in failures:
            print(" -", f)
        return 1
    print("probe_round131_brotli_static_assets PASS")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
