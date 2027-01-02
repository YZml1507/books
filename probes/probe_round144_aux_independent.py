#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""R144 日卡辅助模块独立补水回归。

反向速度夹具：十二宫快、明天预告慢。判据：
1. 主 daily 先渲染；
2. 十二宫先于明天预告出现；
3. 昨天接续与日卡聊天入口不被明天预告拖住；
4. 明天预告最终仍补水，页面无 JS 错误。
"""
import asyncio
import datetime as _dt
import json
import os
import sys
import time
from zoneinfo import ZoneInfo
from urllib.parse import parse_qs, urlsplit

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
for _p in (ROOT, os.path.join(ROOT, "src")):
    if _p not in sys.path:
        sys.path.insert(0, _p)
try:
    sys.stdout.reconfigure(encoding="utf-8")
except Exception:
    pass

from probes.probe_round126_progressive_account import start_server  # noqa: E402


async def run():
    try:
        from playwright.async_api import async_playwright
    except ImportError:
        print("probe_round144_aux_independent SKIP-ENV: playwright 未安装")
        return 2
    try:
        srv, base = start_server()
    except RuntimeError as exc:
        print("probe_round144_aux_independent SKIP-ENV:", exc)
        return 2
    failures = []
    try:
        async with async_playwright() as pw:
            browser = await pw.chromium.launch()
            ctx = await browser.new_context(
                viewport={"width": 390, "height": 844}, service_workers="block",
                timezone_id="Asia/Shanghai", locale="zh-CN")
            # 浏览器上下文钉在 Asia/Shanghai；UTC/CST 跨日边界若用宿主机
            # UTC 今日，会把主日卡请求误判成“明天”的慢速夹具。
            today = _dt.datetime.now(ZoneInfo("Asia/Shanghai")).date()
            tomorrow = (today + _dt.timedelta(days=1)).isoformat()
            yesterday = (today - _dt.timedelta(days=1)).isoformat()
            seed = (
                "localStorage.clear();"
                "localStorage.setItem('xmguest','1');"
                "localStorage.setItem('welcomed','1');"
                "localStorage.setItem('hlask'," + json.dumps(json.dumps([
                    {"q": "今天适合搬家吗", "a": yesterday, "d": yesterday}
                ], ensure_ascii=False)) + ");"
            )
            await ctx.add_init_script(seed)
            page = await ctx.new_page()
            errors = []
            seen = {"x_slow": 0, "tm_slow": 0}
            page.on("pageerror", lambda e: errors.append(str(e)))

            async def uneven_aux(route):
                u = urlsplit(route.request.url)
                if u.path == "/api/xingzuo":
                    seen["x_slow"] += 1
                    await asyncio.sleep(0.25)
                    await route.continue_()
                    return
                if u.path == "/api/daily" and parse_qs(u.query).get("date") == [tomorrow]:
                    seen["tm_slow"] += 1
                    await asyncio.sleep(1.8)
                    await route.continue_()
                    return
                await route.continue_()

            await page.route("**/api/**", uneven_aux)
            t0 = time.time()
            await page.goto(base + "/", wait_until="domcontentloaded")
            first = {"main": None, "xz": None, "tm": None, "recall": None, "chat": None}
            at_main = None
            deadline = time.time() + 8
            while time.time() < deadline and not all(v is not None for v in first.values()):
                state = await page.evaluate(
                    "({main:(()=>{const s=document.getElementById('dailySummary');"
                    "const d=document.getElementById('dailyDate');"
                    "return !!(s&&d&&d.textContent.indexOf('加载')<0&&"
                    "s.textContent.length>10&&s.textContent.indexOf('正在看')<0)})(),"
                    "xz:(()=>{const e=document.getElementById('dailyXingzuo');return !!(e&&!e.hidden)})(),"
                    "tm:(()=>{const e=document.getElementById('dailyTomorrow');"
                    "return !!(e&&!e.hidden&&e.textContent.indexOf('明天')>=0)})(),"
                    "recall:(()=>{const e=document.getElementById('dailyRecall');return !!(e&&!e.hidden)})(),"
                    "chat:!!document.querySelector('#dailyCard > .chat-entry')})")
                now = time.time() - t0
                for key in first:
                    if first[key] is None and state.get(key):
                        first[key] = round(now, 2)
                if at_main is None and state.get("main"):
                    at_main = await page.evaluate(
                        "({tm:document.getElementById('dailyTomorrow')?.textContent||'',"
                        "tmHidden:document.getElementById('dailyTomorrow')?.hidden,"
                        "xzHidden:document.getElementById('dailyXingzuo')?.hidden})")
                await page.wait_for_timeout(45)
            report = {"first": first, "at_main": at_main, "seen": seen, "errors": errors}
            print("round144", json.dumps(report, ensure_ascii=False))
            for key, label in (("main", "主 daily"), ("xz", "十二宫"), ("tm", "明天预告"),
                               ("recall", "昨天接续"), ("chat", "日卡聊天入口")):
                if first[key] is None:
                    failures.append(label + "未出现")
            if first["xz"] is not None and first["tm"] is not None and first["xz"] >= first["tm"]:
                failures.append(f"十二宫仍被明天预告串行拖住：{first}")
            for key in ("recall", "chat"):
                if first[key] is not None and first["tm"] is not None and first[key] >= first["tm"]:
                    failures.append(f"{key} 仍等明天预告：{first}")
            if at_main and (at_main.get("tm") or at_main.get("tmHidden") is not True):
                failures.append(f"主卡上屏时明天空胶囊仍露出：{at_main}")
            if not seen["x_slow"] or not seen["tm_slow"]:
                failures.append(f"快慢夹具未生效：{seen}")
            if errors:
                failures.append("页面 JS 错误：" + " | ".join(errors[:3]))
            await ctx.close()
            await browser.close()
    finally:
        srv.terminate()
        try:
            srv.wait(timeout=8)
        except Exception:
            srv.kill()
    if failures:
        print("probe_round144_aux_independent FAIL")
        for f in failures:
            print(" -", f)
        return 1
    print("probe_round144_aux_independent PASS")
    return 0


if __name__ == "__main__":
    raise SystemExit(asyncio.run(run()))
