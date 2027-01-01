#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""R145 明日钩子折叠态信息 scent 回归。

判据：
1. 拆开礼物后，外层「今日手账小卡」副标题在抽屉关闭时给出具体明日摘要；
2. 真实 #dailyTomorrow 仍按 Round21/52 层级藏在两层详情里，不破坏降噪；
3. 普通日游客分支包含「明天通用「等级」 · 穿颜色 · 宜……」；
4. 390/320px 无横向溢出，页面无 JS 错误。
"""
import asyncio
import datetime as _dt
from zoneinfo import ZoneInfo
import json
import os
import sys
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

GENERIC = "心情、贵人、明日和开运小物都收在这里"


def seed_script(include_me=True):
    base = (
        "localStorage.clear();"
        "localStorage.setItem('xmguest','1');"
        "localStorage.setItem('welcomed','1');"
    )
    if not include_me:
        return base
    me = json.dumps({"y": 1990, "m": 5, "d": 15, "h": 8, "g": "女", "n": "阿宁"}, ensure_ascii=False)
    return base + "localStorage.setItem('me'," + json.dumps(me) + ");"


async def open_revealed(page, base):
    await page.goto(base + "/", wait_until="domcontentloaded")
    await page.click("#dailyCover")
    await page.wait_for_function(
        "document.getElementById('dailyJournalSub')?.textContent.includes('明天')",
        timeout=10000)


async def snapshot(page):
    return await page.evaluate(
        "({sub:document.getElementById('dailyJournalSub')?.textContent||'',"
        "tmText:document.getElementById('dailyTomorrow')?.textContent||'',"
        "tmVisible:document.getElementById('dailyTomorrow')?.checkVisibility()||false,"
        "journalOpen:document.getElementById('dailyJournal')?.open,"
        "personalOpen:document.getElementById('djPersonalFold')?.open,"
        "ox:document.documentElement.scrollWidth-document.documentElement.clientWidth,"
        "summaryH:document.querySelector('#dailyJournal summary')?.getBoundingClientRect().height||0})")


async def run_real_case(browser, base, width, dark=False):
    ctx = await browser.new_context(
        viewport={"width": width, "height": 844}, timezone_id="Asia/Shanghai",
        locale="zh-CN", color_scheme="dark" if dark else "light")
    await ctx.add_init_script(seed_script())
    page = await ctx.new_page()
    errors = []
    page.on("pageerror", lambda e: errors.append(str(e)))
    await open_revealed(page, base)
    closed = await snapshot(page)
    await page.click("#dailyJournal summary")
    await page.wait_for_timeout(120)
    parent = await snapshot(page)
    await page.click("#djPersonalFold summary")
    await page.wait_for_timeout(120)
    nested = await snapshot(page)
    await ctx.close()
    return {"closed": closed, "parent": parent, "nested": nested, "errors": errors}


async def run_normal_fixture(browser, base):
    ctx = await browser.new_context(
        viewport={"width": 390, "height": 844}, timezone_id="Asia/Shanghai", locale="zh-CN")
    await ctx.add_init_script(seed_script(False))
    page = await ctx.new_page()
    errors = []
    page.on("pageerror", lambda e: errors.append(str(e)))
    tomorrow = (_dt.datetime.now(ZoneInfo("Asia/Shanghai")).date() + _dt.timedelta(days=1)).isoformat()

    async def normal_tomorrow(route):
        u = urlsplit(route.request.url)
        if u.path == "/api/daily" and parse_qs(u.query).get("date") == [tomorrow]:
            resp = await route.fetch()
            data = await resp.json()
            data["festival"] = []
            data["level"] = "小吉"
            data["lucky"] = dict(data.get("lucky") or {})
            data["lucky"]["color"] = "鹅黄色"
            data["do"] = "宜：整理桌面、许愿祈福"
            await route.fulfill(response=resp, json=data)
            return
        await route.continue_()

    await page.route("**/api/daily?**", normal_tomorrow)
    await open_revealed(page, base)
    snap = await snapshot(page)
    await ctx.close()
    return {"snap": snap, "errors": errors}


async def run():
    try:
        from playwright.async_api import async_playwright
    except ImportError:
        print("probe_round145_tomorrow_scent SKIP-ENV: playwright 未安装")
        return 2
    try:
        srv, base = start_server()
    except RuntimeError as exc:
        print("probe_round145_tomorrow_scent SKIP-ENV:", exc)
        return 2
    failures = []
    report = {}
    try:
        async with async_playwright() as pw:
            browser = await pw.chromium.launch()
            report["mobile"] = await run_real_case(browser, base, 390)
            report["narrow_dark"] = await run_real_case(browser, base, 320, dark=True)
            report["normal"] = await run_normal_fixture(browser, base)
            await browser.close()
    finally:
        srv.terminate()
        try:
            srv.wait(timeout=8)
        except Exception:
            srv.kill()
    print("round145", json.dumps({
        "mobile": report["mobile"]["closed"],
        "narrow_dark": report["narrow_dark"]["closed"],
        "normal": report["normal"]["snap"],
    }, ensure_ascii=False))
    for label, case in (("mobile", report["mobile"]), ("narrow_dark", report["narrow_dark"])):
        closed = case["closed"]
        if not closed["sub"] or closed["sub"] == GENERIC or "明天" not in closed["sub"]:
            failures.append(f"{label} 折叠态副标题缺具体明日摘要：{closed}")
        if closed["tmVisible"] or closed["journalOpen"] or closed["personalOpen"]:
            failures.append(f"{label} 渐进披露层级被提前打开：{closed}")
        if closed["ox"] != 0:
            failures.append(f"{label} 横向溢出 {closed['ox']}px")
        if closed["summaryH"] > 62:
            failures.append(f"{label} 抽屉头异常增高：{closed['summaryH']}")
        if not case["parent"]["journalOpen"] or case["parent"]["personalOpen"] or case["parent"]["tmVisible"]:
            failures.append(f"{label} 外层打开后内层层级被破坏：{case['parent']}")
        if not case["nested"]["tmVisible"]:
            failures.append(f"{label} 两层打开后真实明日预告不可见：{case['nested']}")
        if case["errors"]:
            failures.append(label + " JS错误：" + " | ".join(case["errors"][:2]))
    ns = report["normal"]["snap"]
    want = "明天通用「小吉」 · 穿鹅黄色 · 宜整理桌面"
    if ns["sub"] != want:
        failures.append(f"普通日摘要不符：{ns['sub']!r} != {want!r}")
    if report["normal"]["errors"]:
        failures.append("normal JS错误：" + " | ".join(report["normal"]["errors"][:2]))
    if failures:
        print("probe_round145_tomorrow_scent FAIL")
        for f in failures:
            print(" -", f)
        return 1
    print("probe_round145_tomorrow_scent PASS")
    return 0


if __name__ == "__main__":
    raise SystemExit(asyncio.run(run()))
