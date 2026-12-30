#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""probe_round119_tarot_album_detail.py — 第一百十九轮牌册详情回归闸。

用户可见口径：
  1. 我的牌册里，已点亮牌是可聚焦的真 button；未点亮牌不伪装成可点。
  2. 点击/Enter 已点亮牌后，详情紧跟该牌在网格中展开，包含大牌面、
     正位关键词、逆位关键词和象征说明。
  3. 详情来自 /api/paipan/tarot_collection 的静态 meta，与牌表一致。
  4. 收起后焦点回到原牌；320px 无横向溢出。

退出码：0 全绿；1 有回归；2 环境不可用。
"""
from __future__ import annotations

import http.client
import json
import os
import socket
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

PORT_CANDIDATES = list(range(8810, 8840))


def free_port(p: int) -> bool:
    with socket.socket() as s:
        return s.connect_ex(("127.0.0.1", p)) != 0


def main() -> int:
    try:
        from playwright.sync_api import sync_playwright
    except ImportError:
        print("probe_round119_tarot_album_detail SKIP-ENV: playwright 未安装")
        return 2
    port = next((p for p in PORT_CANDIDATES if free_port(p)), None)
    if port is None:
        print("probe_round119_tarot_album_detail SKIP-ENV: 无空闲端口")
        return 2

    env = dict(os.environ)
    env["PYTHONPATH"] = os.pathsep.join([ROOT, os.path.join(ROOT, "src")])
    env["PYTHONIOENCODING"] = "utf-8"
    env["BOOKS_LLM_DISABLE"] = "1"
    env["BOOKS_PAIPAN_HISTORY_DISABLE"] = "1"
    srv = subprocess.Popen(
        [sys.executable, "-m", "uvicorn", "web.app:app",
         "--host", "127.0.0.1", "--port", str(port), "--log-level", "warning"],
        cwd=ROOT, env=env, stdout=subprocess.DEVNULL, stderr=subprocess.STDOUT)
    failures: list[str] = []
    try:
        deadline = time.time() + 90
        while time.time() < deadline:
            try:
                c = http.client.HTTPConnection("127.0.0.1", port, timeout=3)
                c.request("GET", "/api/health")
                if c.getresponse().status == 200:
                    break
            except Exception:
                time.sleep(0.5)
        else:
            print("probe_round119_tarot_album_detail SKIP-ENV: 服务未就绪")
            return 2

        with urllib.request.urlopen(
                f"http://127.0.0.1:{port}/api/paipan/tarot_collection",
                timeout=5) as resp:
            coll = json.loads(resp.read().decode("utf-8"))
        if len(coll.get("meta") or {}) != 78:
            failures.append(f"collection meta 不是 78 张：{len(coll.get('meta') or {})}")

        seed = (
            "localStorage.setItem('xmguest','1');"
            "localStorage.setItem('welcomed','1');"
            "localStorage.setItem('me',JSON.stringify({y:1990,m:5,d:15,h:10,g:'f'}));"
        )
        with sync_playwright() as pw:
            browser = pw.chromium.launch()
            ctx = browser.new_context(
                viewport={"width": 320, "height": 700}, service_workers="block",
                timezone_id="Asia/Shanghai")
            ctx.add_init_script(seed)
            page = ctx.new_page()
            errors: list[str] = []
            page.on("pageerror", lambda e: errors.append(str(e)))
            page.goto(f"http://127.0.0.1:{port}/", wait_until="load")
            page.evaluate("() => showView('tarot')")
            page.wait_for_selector("#trQ1", timeout=10000)
            page.fill("#tr_question", "工作")
            page.evaluate("() => document.getElementById('trQ1').click()")
            page.wait_for_selector("#trResult .tarot-card-inner.flipped", timeout=15000)
            page.evaluate(
                "() => {const d=document.getElementById('tarotAlbumDrawer');"
                "d.open=true;d.dispatchEvent(new Event('toggle'))}")
            page.wait_for_selector("#tarotAlbum button.tarot-cell.got", timeout=10000)

            structure = page.evaluate(
                """() => ({
                  gotButton: !!document.querySelector('#tarotAlbum button.tarot-cell.got'),
                  gotDiv: !!document.querySelector('#tarotAlbum div.tarot-cell.got'),
                  ungotButton: !!document.querySelector('#tarotAlbum button.tarot-cell:not(.got)'),
                  tabindexless: Array.from(document.querySelectorAll('#tarotAlbum .tarot-cell:not(.got)')).every(e => e.getAttribute('tabindex') === null)
                })""")
            print(f"牌册结构：{structure}")
            if not structure["gotButton"] or structure["gotDiv"] or structure["ungotButton"] or not structure["tabindexless"]:
                failures.append(f"牌册可点性结构错：{structure}")

            # 键盘路径：聚焦真实按钮，Enter 打开详情。
            page.evaluate("() => document.querySelector('#tarotAlbum button.tarot-cell.got').focus()")
            page.keyboard.press("Enter")
            page.wait_for_selector("#tarotAlbumDetail .ta-detail", timeout=5000)
            opened = page.evaluate(
                """() => {
                  const btn = document.querySelector('#tarotAlbum button.tarot-cell.got');
                  const d = document.getElementById('tarotAlbumDetail');
                  const img = d.querySelector('.ta-detail-img');
                  const name = btn.getAttribute('data-tcard');
                  return {
                    name,
                    parent: d.parentElement.className,
                    nextId: btn.nextElementSibling && btn.nextElementSibling.id,
                    pressed: btn.getAttribute('aria-pressed'),
                    focus: document.activeElement.id,
                    text: d.innerText,
                    img: img ? {complete:img.complete,w:img.naturalWidth,h:img.naturalHeight,src:img.getAttribute('src')} : null,
                    overflow: document.documentElement.scrollWidth > 320
                  };
                }""")
            print(f"键盘打开详情：{opened}")
            meta = (coll.get("meta") or {}).get(opened["name"] or "") or {}
            if opened["parent"] != "tarot-album-grid" or opened["nextId"] != "tarotAlbumDetail":
                failures.append(f"详情未紧跟被点牌在网格内展开：{opened}")
            if opened["pressed"] != "true" or opened["focus"] != "tarotAlbumDetail":
                failures.append(f"详情 aria/focus 状态错：{opened}")
            if not opened["img"] or not opened["img"]["complete"] or (opened["img"]["w"], opened["img"]["h"]) != (380, 677):
                failures.append(f"详情大牌面未按 380×677 加载：{opened}")
            for needle in (opened["name"], "正位", "逆位", meta.get("up", "缺正位"), meta.get("rev", "缺逆位"), meta.get("meaning", "缺说明")):
                if needle and needle not in opened["text"]:
                    failures.append(f"详情缺文案 {needle!r}：{opened['text'][:120]}")
            if opened["overflow"]:
                failures.append("320px 详情出现横向溢出")

            page.evaluate("() => document.querySelector('[data-tclose]').click()")
            page.wait_for_timeout(250)
            closed = page.evaluate(
                """() => {
                  const btn = document.querySelector('#tarotAlbum button.tarot-cell.got');
                  const r = btn.getBoundingClientRect();
                  return {
                    empty: !document.querySelector('#tarotAlbumDetail .ta-detail'),
                    focusBack: document.activeElement === btn,
                    visibleBack: r.bottom > 0 && r.top < innerHeight,
                    pressed: btn.getAttribute('aria-pressed')
                  };
                }""")
            print(f"收起详情：{closed}")
            if not closed["empty"] or not closed["focusBack"] or not closed["visibleBack"] or closed["pressed"] != "false":
                failures.append(f"收起后状态/焦点/可见性未回退：{closed}")
            if errors:
                failures.append("页面 JS 错误：" + " | ".join(errors[:3]))
            ctx.close()
            browser.close()
    finally:
        srv.terminate()
        try:
            srv.wait(timeout=8)
        except Exception:
            srv.kill()

    if failures:
        print("probe_round119_tarot_album_detail FAIL:")
        for f in failures:
            print(" -", f)
        return 1
    print("probe_round119_tarot_album_detail PASS: 已点亮牌可键盘打开详情/ meta 一致/收起焦点回退/320px 无溢出")
    return 0


if __name__ == "__main__":
    sys.exit(main())
