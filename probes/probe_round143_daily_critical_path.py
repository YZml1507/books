#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""R143 日卡关键渲染路径回归。

人为拖慢十二宫与明天预告接口后：
1. 主 daily 的日期/摘要必须先渲染，此时辅助模块仍空；
2. 辅助接口到达后明天预告与十二宫原位补水；
3. 页面无 JS 错误。
"""
import asyncio
import datetime as _dt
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

SEED = (
    "localStorage.clear();"
    "localStorage.setItem('xmguest','1');"
    "localStorage.setItem('welcomed','1');"
)


async def poll_state(page, expr, timeout_ms=9000):
    deadline = time.time() + timeout_ms / 1000
    while time.time() < deadline:
        if await page.evaluate(expr):
            return True
        await page.wait_for_timeout(60)
    return False


async def run():
    try:
        from playwright.async_api import async_playwright
    except ImportError:
        print("probe_round143_daily_critical_path SKIP-ENV: playwright 未安装")
        return 2
    try:
        srv, base = start_server()
    except RuntimeError as exc:
        print("probe_round143_daily_critical_path SKIP-ENV:", exc)
        return 2
    failures = []
    try:
        async with async_playwright() as pw:
            browser = await pw.chromium.launch()
            ctx = await browser.new_context(
                viewport={"width": 390, "height": 844}, service_workers="block",
                timezone_id="Asia/Shanghai", locale="zh-CN")
            await ctx.add_init_script(SEED)
            page = await ctx.new_page()
            errors = []
            page.on("pageerror", lambda e: errors.append(str(e)))
            # 浏览器上下文钉在 Asia/Shanghai；UTC/CST 跨日边界若用宿主机
            # UTC 今日，会把主日卡请求误判成“明天”的慢速夹具。
            today = _dt.datetime.now(ZoneInfo("Asia/Shanghai")).date()
            tomorrow = (today + _dt.timedelta(days=1)).isoformat()
            seen = {"x_slow": 0, "tm_slow": 0}

            async def slow_aux(route):
                u = urlsplit(route.request.url)
                if u.path == "/api/xingzuo":
                    seen["x_slow"] += 1
                    await asyncio.sleep(1.4)
                    await route.continue_()
                    return
                if u.path == "/api/daily" and parse_qs(u.query).get("date") == [tomorrow]:
                    seen["tm_slow"] += 1
                    await asyncio.sleep(1.8)
                    await route.continue_()
                    return
                await route.continue_()

            await page.route("**/api/**", slow_aux)
            t0 = time.time()
            await page.goto(base + "/", wait_until="domcontentloaded")
            main_ok = await poll_state(
                page,
                "(()=>{const s=document.getElementById('dailySummary');"
                "const d=document.getElementById('dailyDate');"
                "return !!(s&&d&&d.textContent.indexOf('加载')<0&&"
                "s.textContent.length>10&&s.textContent.indexOf('正在看')<0)})()",
                12000)
            at_main = await page.evaluate(
                "({d:document.getElementById('dailyDate')?.textContent||'',"
                "s:document.getElementById('dailySummary')?.textContent||'',"
                "tm:document.getElementById('dailyTomorrow')?.textContent||'',"
                "tmHidden:document.getElementById('dailyTomorrow')?.hidden,"
                "xzHidden:document.getElementById('dailyXingzuo')?.hidden})")
            main_t = time.time() - t0
            tm_ok = await poll_state(
                page,
                "(()=>{const e=document.getElementById('dailyTomorrow');"
                "return !!(e&&!e.hidden&&e.textContent.indexOf('明天')>=0)})()",
                9000)
            xz_ok = await poll_state(
                page,
                "(()=>{const e=document.getElementById('dailyXingzuo');return !!(e&&!e.hidden)})()",
                5000)
            aux_t = time.time() - t0
            print("round143", {
                "main_t": round(main_t, 2), "aux_t": round(aux_t, 2),
                "at_main": at_main, "tm_ok": tm_ok, "xz_ok": xz_ok,
                "seen": seen, "errors": errors})
            if not main_ok:
                failures.append("主 daily 内容未渲染")
            if main_ok and (at_main.get("tm") or at_main.get("tmHidden") is not True or at_main.get("xzHidden") is False):
                failures.append(f"辅助接口仍与主内容同班上屏：{at_main}")
            if not tm_ok:
                failures.append("明天预告未在辅助响应后补水")
            if not xz_ok:
                failures.append("十二宫模块未在辅助响应后补水")
            if not seen["x_slow"] or not seen["tm_slow"]:
                failures.append(f"辅助接口慢速夹具未生效：{seen}")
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
        print("probe_round143_daily_critical_path FAIL")
        for f in failures:
            print(" -", f)
        return 1
    print("probe_round143_daily_critical_path PASS")
    return 0


if __name__ == "__main__":
    raise SystemExit(asyncio.run(run()))
