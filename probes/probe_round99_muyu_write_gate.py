#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""probe_round99_muyu_write_gate.py — 第九十九轮木鱼公开写闸降级回归。

判据：
1. 写开服务：GET /api/muyu 带 writable=true，前端不把共享共敲降级成写闸文案。
2. 写关服务：GET 带 writable=false，木鱼页显示诚实降级句，绝不显示「全铺子」口径。
3. 写关下真实敲击仍累计本地今天/总计；待上报队列被清掉，防抖窗口后没有 POST /api/muyu 重试。
4. 桌面/手机/深色无横向溢出、无 JS 错误。
"""
from __future__ import annotations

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

from probes.probe_round27_chat_hierarchy import free_port  # noqa: E402
from probes.probe_round29_daily_card import expanded_seed  # noqa: E402


def start_server(port: int, write_disable: bool) -> subprocess.Popen:
    env = dict(os.environ)
    env["PYTHONPATH"] = os.pathsep.join([ROOT, os.path.join(ROOT, "src")])
    env["PYTHONIOENCODING"] = "utf-8"
    env["BOOKS_LLM_DISABLE"] = "1"
    if write_disable:
        env["BOOKS_WRITE_DISABLE"] = "1"
    else:
        env.pop("BOOKS_WRITE_DISABLE", None)
    return subprocess.Popen(
        [sys.executable, "-m", "uvicorn", "web.app:app",
         "--host", "127.0.0.1", "--port", str(port),
         "--log-level", "warning"],
        cwd=ROOT, env=env, stdout=subprocess.DEVNULL,
        stderr=subprocess.STDOUT)


def stop_server(proc: subprocess.Popen) -> None:
    try:
        proc.terminate()
        proc.wait(timeout=5)
    except Exception:
        try:
            proc.kill()
        except Exception:
            pass


def wait_ready(port: int) -> bool:
    deadline = time.time() + 90
    while time.time() < deadline:
        try:
            c = http.client.HTTPConnection("127.0.0.1", port, timeout=3)
            c.request("GET", "/api/health")
            if c.getresponse().status == 200:
                return True
        except Exception:
            time.sleep(0.5)
    return False


def get_json(port: int, path: str) -> dict:
    c = http.client.HTTPConnection("127.0.0.1", port, timeout=5)
    c.request("GET", path)
    resp = c.getresponse()
    return json.loads(resp.read().decode("utf-8"))


def main() -> int:
    try:
        from playwright.sync_api import sync_playwright
    except ImportError:
        print("probe_round99_muyu_write_gate SKIP-ENV: playwright 未安装")
        return 2
    ports = []
    for start, end in ((9310, 9340), (9340, 9370)):
        port = next((p for p in range(start, end) if free_port(p)), None)
        if port is None:
            print("probe_round99_muyu_write_gate SKIP-ENV: 无空闲端口")
            return 2
        ports.append(port)
    open_srv = start_server(ports[0], False)
    shut_srv = start_server(ports[1], True)
    failures: list[str] = []
    try:
        if not wait_ready(ports[0]) or not wait_ready(ports[1]):
            print("probe_round99_muyu_write_gate SKIP-ENV: 服务未就绪")
            return 2
        open_api = get_json(ports[0], "/api/muyu")
        shut_api = get_json(ports[1], "/api/muyu")
        if open_api.get("writable") is not True:
            failures.append(f"写开 GET writable 不是 true：{open_api}")
        if shut_api.get("writable") is not False:
            failures.append(f"写关 GET writable 不是 false：{shut_api}")

        with sync_playwright() as pw:
            browser = pw.chromium.launch()

            # 写开环境：能力状态必须保持 true；写闸降级句不得误出。
            ctx = browser.new_context(
                viewport={"width": 1280, "height": 800}, service_workers="block",
                timezone_id="Asia/Shanghai")
            ctx.add_init_script(expanded_seed())
            page = ctx.new_page()
            errors: list[str] = []
            page.on("pageerror", lambda e: errors.append(str(e)))
            page.goto(f"http://127.0.0.1:{ports[0]}/?view=muyu", wait_until="domcontentloaded")
            page.wait_for_timeout(900)
            open_state = page.evaluate(r"""() => ({
              shared:window._muyuShared,
              globalText:(document.getElementById('muyuGlobal')||{}).textContent||'',
              globalHidden:(document.getElementById('muyuGlobal')||{}).hidden,
              ox:document.documentElement.scrollWidth-document.documentElement.clientWidth})""")
            if open_state["shared"] is not True:
                failures.append(f"写开前端 shared 状态不是 true：{open_state}")
            if "共敲数今天歇着" in open_state["globalText"]:
                failures.append(f"写开误显示写闸降级句：{open_state}")
            if open_state["ox"] > 0:
                failures.append(f"写开桌面横向溢出：{open_state}")
            if errors:
                failures.append("写开页面 JS 错误：" + " | ".join(errors[:3]))
            ctx.close()

            # 写关环境：移动/深色/桌面都必须是诚实降级；敲击不发 POST。
            for label, vp, theme in (
                ("desktop1280", {"width": 1280, "height": 800}, ""),
                ("mobile390", {"width": 390, "height": 844}, ""),
                ("narrow320-dark", {"width": 320, "height": 568}, "dark"),
            ):
                ctx = browser.new_context(
                    viewport=vp, service_workers="block",
                    timezone_id="Asia/Shanghai")
                seed = expanded_seed()
                if theme:
                    seed += "\nlocalStorage.setItem('uiTheme','dark');"
                ctx.add_init_script(seed)
                page = ctx.new_page()
                errors = []
                posts: list[str] = []
                page.on("pageerror", lambda e: errors.append(str(e)))
                page.on("request", lambda r: posts.append(r.url) if r.method == "POST" and "/api/muyu" in r.url else None)
                page.goto(f"http://127.0.0.1:{ports[1]}/?view=muyu", wait_until="domcontentloaded")
                page.wait_for_selector("#muyuGlobal:not([hidden])", timeout=10000)
                page.wait_for_timeout(250)
                before = page.evaluate(r"""() => ({
                  shared:window._muyuShared,
                  globalText:document.getElementById('muyuGlobal').textContent,
                  big:(document.querySelector('.muyu-stat-big')||{}).textContent||'',
                  ox:document.documentElement.scrollWidth-document.documentElement.clientWidth})""")
                if before["shared"] is not False:
                    failures.append(f"{label} 写关 shared 未降为 false：{before}")
                if before["globalText"] != "共敲数今天歇着，你敲的小满照样记着":
                    failures.append(f"{label} 写关降级句不对：{before}")
                if "全铺子" in before["globalText"]:
                    failures.append(f"{label} 写关仍显示全铺子假口径：{before}")

                for _ in range(3):
                    page.locator(".muyu-fish").click()
                    page.wait_for_timeout(90)
                page.wait_for_timeout(3100)
                after = page.evaluate(r"""() => ({
                  big:(document.querySelector('.muyu-stat-big')||{}).textContent||'',
                  total:(document.querySelector('.muyu-stat-row b')||{}).textContent||'',
                  globalText:document.getElementById('muyuGlobal').textContent,
                  today:localStorage.getItem('muyu:' + (()=>{const d=new Date();return d.getFullYear()+'-'+String(d.getMonth()+1).padStart(2,'0')+'-'+String(d.getDate()).padStart(2,'0')})()),
                  pend:window._muyuPend,
                  ox:document.documentElement.scrollWidth-document.documentElement.clientWidth})""")
                if after["big"] != "3" or after["today"] != "3":
                    failures.append(f"{label} 写关本地敲击计数丢失：{after}")
                if after["pend"] != 0:
                    failures.append(f"{label} 写关待上报队列未清空：{after}")
                if posts:
                    failures.append(f"{label} 写关仍 POST /api/muyu：{posts[:3]}")
                if "全铺子" in after["globalText"] or "共敲数今天歇着" not in after["globalText"]:
                    failures.append(f"{label} 写关敲击后降级文案被污染：{after}")
                if after["ox"] > 0:
                    failures.append(f"{label} 写关横向溢出：{after}")
                if errors:
                    failures.append(label + " 页面 JS 错误：" + " | ".join(errors[:3]))
                ctx.close()
            browser.close()
    finally:
        stop_server(open_srv)
        stop_server(shut_srv)
    if failures:
        print("probe_round99_muyu_write_gate FAIL")
        for f in failures:
            print(" -", f)
        return 1
    print("probe_round99_muyu_write_gate PASS write-open/write-gated/desktop/mobile/dark")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
