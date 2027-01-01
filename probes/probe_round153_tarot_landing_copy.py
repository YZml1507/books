#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""R153 塔罗今日参考牌文案/布局浏览器闸。

判据：塔罗落地页今日参考牌真实出现；牌名与自然牌意和后端当日确定性牌一致；
压缩关键词不进这段首层说明，旧的生硬/羞辱式词不上屏；390/320/桌面无横向溢出且无 JS 错误。
"""
from __future__ import annotations

import datetime
import http.client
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


def main() -> int:
    try:
        from playwright.sync_api import sync_playwright
    except ImportError:
        print("probe_round153_tarot_landing_copy SKIP-ENV: playwright 未安装")
        return 2
    port = next((p for p in range(9120, 9155) if free_port(p)), None)
    if port is None:
        print("probe_round153_tarot_landing_copy SKIP-ENV: 无空闲端口")
        return 2
    env = dict(os.environ)
    env["PYTHONPATH"] = os.pathsep.join([ROOT, os.path.join(ROOT, "src")])
    env["PYTHONIOENCODING"] = "utf-8"
    env["BOOKS_LLM_DISABLE"] = "1"
    srv = subprocess.Popen(
        [sys.executable, "-m", "uvicorn", "web.app:app",
         "--host", "127.0.0.1", "--port", str(port), "--log-level", "warning"],
        cwd=ROOT, env=env, stdout=subprocess.DEVNULL,
        stderr=subprocess.STDOUT)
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
            print("probe_round153_tarot_landing_copy SKIP-ENV: 服务未就绪")
            return 2
        base = f"http://127.0.0.1:{port}"

        from guji import tarot as T
        today = datetime.date.today().isoformat()
        seed = 0
        for ch in "tarot|" + today:
            seed = (seed * 31 + ord(ch)) & 0xffffffff
        expected = T.draw(seed=seed, n=1)[0]
        expected_kw = (expected.upright_kw if expected.upright
                       else expected.reversed_kw)
        banned = ("想太美", "走真的", "玻璃心", "没人捧场", "先爱己",
                  "情绪淹", "话说狠", "手头松", "火苗弱", "最坏的过了",
                  "只有回升一条路", "欺骗", "专制", "软弱", "伪善",
                  "抽你自己的")

        with sync_playwright() as pw:
            browser = pw.chromium.launch()
            for label, vp in (
                ("mobile390", {"width": 390, "height": 844}),
                ("narrow320", {"width": 320, "height": 568}),
                ("desktop1280", {"width": 1280, "height": 800}),
            ):
                ctx = browser.new_context(viewport=vp)
                ctx.add_init_script(expanded_seed())
                page = ctx.new_page()
                errors: list[str] = []
                page.on("pageerror", lambda e: errors.append(str(e)))
                page.goto(base + "/?view=tarot", wait_until="domcontentloaded")
                page.wait_for_selector(".tarot-landing", timeout=12000)
                page.wait_for_timeout(250)
                state = page.evaluate(r"""() => {
                  const n=document.querySelector('.tarot-landing');
                  const card=document.querySelector('.tarot-landing .tarot-preview');
                  const r=n?.getBoundingClientRect();
                  const cr=card?.getBoundingClientRect();
                  return {text:n?.innerText||'', ox:document.documentElement.scrollWidth-document.documentElement.clientWidth,
                    visible:!!n&&n.checkVisibility(), h:r?.height||0, x:r?.x||0, right:r?.right||0,
                    cardX:cr?.x||0, cardRight:cr?.right||0, vw:innerWidth};
                }""")
                if (not state["visible"] or expected.name not in state["text"]
                        or expected.meaning not in state["text"] or expected_kw in state["text"]):
                    failures.append(f"{label} 今日参考牌首层未按后端自然牌意上屏：{state}")
                for bad in banned:
                    if bad in state["text"]:
                        failures.append(f"{label} 旧生硬词上屏 {bad}：{state['text']}")
                if state["ox"] > 0 or state["x"] < -0.5 or state["right"] > state["vw"] + 0.5:
                    failures.append(f"{label} 塔罗落地横向溢出：{state}")
                if errors:
                    failures.append(label + " 页面 JS 错误：" + " | ".join(errors[:3]))
                ctx.close()
            browser.close()
    finally:
        srv.terminate()
        try:
            srv.wait(timeout=10)
        except Exception:
            srv.kill()
    if failures:
        print("probe_round153_tarot_landing_copy FAIL:")
        for f in failures:
            print(" -", f)
        return 1
    print("probe_round153_tarot_landing_copy PASS: 今日参考牌自然文案/三端布局达标")
    return 0


if __name__ == "__main__":
    sys.exit(main())
