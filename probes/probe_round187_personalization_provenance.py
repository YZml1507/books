#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""R187 个性化来源透明回归。

判据：
1. 未建档首屏读数明示「今日通用能量」，已建档保持「你的今日能量」；
2. 明日折叠钩子在已建档时使用 personal.tomorrow_energy，未建档时明示通用；
3. 展开的明日行把个人分与通用 level/宜忌分层，不混成同一判断；
4. 节日仍优先做钩子；320/390/深色/桌面无横向溢出与 JS 错误。
"""
import datetime as _dt
from zoneinfo import ZoneInfo
import json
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

from probes.probe_round126_progressive_account import start_server  # noqa: E402
from playwright.sync_api import sync_playwright  # noqa: E402


def guest_seed():
    return "localStorage.clear();localStorage.setItem('xmguest','1');localStorage.setItem('welcomed','1');"


def personal_seed():
    me = json.dumps({"y": 1990, "m": 5, "d": 15, "h": 8, "g": "女", "n": "阿宁"}, ensure_ascii=False)
    return guest_seed() + "localStorage.setItem('me'," + json.dumps(me) + ");"


SNAP = """() => ({
  scoreText: document.getElementById('dailyScore')?.innerText || '',
  scoreTitle: document.getElementById('dailyScore')?.getAttribute('title') || '',
  sub: document.getElementById('dailyJournalSub')?.textContent || '',
  tmText: document.getElementById('dailyTomorrow')?.textContent || '',
  tmVisible: document.getElementById('dailyTomorrow')?.checkVisibility() || false,
  personal: window.__lastDaily?.personal || null,
  ox: document.documentElement.scrollWidth - innerWidth,
  checkin: (() => { const r = document.getElementById('dailyCheckin')?.getBoundingClientRect();
    return r ? {top:r.top,height:r.height} : null; })(),
  summaryH: document.querySelector('#dailyJournal summary')?.getBoundingClientRect().height || 0
})"""


def open_revealed(page, base, label):
    page.goto(base + "/?r187=" + label, wait_until="domcontentloaded")
    page.wait_for_selector("#dailyCover", timeout=15000)
    page.click("#dailyCover")
    page.wait_for_function(
        "document.getElementById('dailyJournalSub')?.textContent.includes('明天')",
        timeout=15000)
    page.wait_for_timeout(250)


def open_nested(page):
    page.click("#dailyJournal summary")
    page.wait_for_timeout(120)
    page.click("#djPersonalFold summary")
    page.wait_for_timeout(160)


def run_case(browser, base, personal, width, height, dark, label):
    ctx = browser.new_context(
        viewport={"width": width, "height": height}, service_workers="block",
        locale="zh-CN", timezone_id="Asia/Shanghai",
        color_scheme="dark" if dark else "light")
    ctx.add_init_script(personal_seed() if personal else guest_seed())
    page = ctx.new_page()
    errors = []
    page.on("pageerror", lambda e: errors.append(str(e)))
    open_revealed(page, base, label)
    closed = page.evaluate(SNAP)
    open_nested(page)
    nested = page.evaluate(SNAP)
    page.screenshot(path=f"/tmp/r187_{label}.png", full_page=False)
    ctx.close()
    return {"closed": closed, "nested": nested, "errors": errors}


def run_festival_case(browser, base, personal):
    ctx = browser.new_context(
        viewport={"width": 390, "height": 844}, service_workers="block",
        locale="zh-CN", timezone_id="Asia/Shanghai")
    ctx.add_init_script(personal_seed() if personal else guest_seed())
    page = ctx.new_page()
    errors = []
    page.on("pageerror", lambda e: errors.append(str(e)))
    tomorrow = (_dt.datetime.now(ZoneInfo("Asia/Shanghai")).date() + _dt.timedelta(days=1)).isoformat()

    def festival_route(route):
        url = route.request.url
        if route.request.method == "GET" and "/api/daily" in url and ("date=" + tomorrow) in url:
            resp = route.fetch()
            data = resp.json()
            data["festival"] = ["测试节"]
            route.fulfill(response=resp, json=data)
            return
        route.continue_()

    page.route("**/api/daily**", festival_route)
    open_revealed(page, base, "festival_p" if personal else "festival_g")
    snap = page.evaluate(SNAP)
    open_nested(page)
    nested = page.evaluate(SNAP)
    ctx.close()
    return {"closed": snap, "nested": nested, "errors": errors}


srv, BASE = start_server()
failures = []
report = {}
try:
    with sync_playwright() as p:
        browser = p.chromium.launch(headless=True)
        for personal, width, height, dark, label in [
            (False, 320, 568, False, "guest320"),
            (False, 390, 844, False, "guest390"),
            (True, 320, 568, False, "personal320"),
            (True, 390, 844, False, "personal390"),
            (True, 320, 568, True, "personal320dark"),
            (True, 1280, 900, False, "personaldesktop"),
        ]:
            report[label] = run_case(browser, BASE, personal, width, height, dark, label)
        report["fest_guest"] = run_festival_case(browser, BASE, False)
        report["fest_personal"] = run_festival_case(browser, BASE, True)
        browser.close()
finally:
    srv.kill()

print("round187", json.dumps({
    k: {"sub": v["closed"]["sub"], "tm": v["nested"]["tmText"][:90],
        "score": v["closed"]["scoreText"][:40]}
    for k, v in report.items()
}, ensure_ascii=False))

for label, case in report.items():
    if label.startswith("fest_"):
        continue
    personal = label.startswith("personal")
    closed, nested = case["closed"], case["nested"]
    if case["errors"]:
        failures.append(f"{label} JS错误：{case['errors'][:2]}")
    if closed["ox"] != 0 or nested["ox"] != 0:
        failures.append(f"{label} 横向溢出：{closed['ox']}/{nested['ox']}")
    if not closed["checkin"] or closed["checkin"]["height"] < 250:
        failures.append(f"{label} 首签几何异常：{closed['checkin']}")
    if closed["summaryH"] > 64:
        failures.append(f"{label} 手账摘要异常增高：{closed['summaryH']}")
    if personal:
        pe = (closed["personal"] or {}).get("tomorrow_energy") or {}
        if "你的今日能量" not in closed["scoreText"] or "按你的生日" not in closed["scoreTitle"]:
            failures.append(f"{label} 个人能量来源不明：{closed['scoreText']} / {closed['scoreTitle']}")
        if not pe.get("score") or f"明天你的 {pe['score']} 分" not in closed["sub"]:
            failures.append(f"{label} 折叠明日钩子未用个人分：{closed['sub']} pe={pe}")
        if "穿" in closed["sub"] or "宜" in closed["sub"]:
            failures.append(f"{label} 个人折叠钩子混入未标注通用宜忌：{closed['sub']}")
        if f"明天你的 {pe.get('score')} 分" not in nested["tmText"] or "｜通用「" not in nested["tmText"]:
            failures.append(f"{label} 展开明日行未分层：{nested['tmText']}")
    else:
        if "今日通用能量" not in closed["scoreText"] or "你的今日能量" in closed["scoreText"]:
            failures.append(f"{label} 通用能量标签错误：{closed['scoreText']}")
        if "未存生日时的今日通用估算" not in closed["scoreTitle"]:
            failures.append(f"{label} 通用能量 tooltip 错误：{closed['scoreTitle']}")
        if "明天通用「" not in closed["sub"]:
            failures.append(f"{label} 通用明日钩子未标来源：{closed['sub']}")
        if not nested["tmText"].startswith("明天通用「"):
            failures.append(f"{label} 通用展开明日行未标来源：{nested['tmText']}")
    if not nested["tmVisible"]:
        failures.append(f"{label} 两层展开后明日行不可见")

for label, personal in (("fest_guest", False), ("fest_personal", True)):
    case = report[label]
    sub, tm = case["closed"]["sub"], case["nested"]["tmText"]
    if case["errors"]:
        failures.append(f"{label} JS错误：{case['errors'][:2]}")
    if not sub.startswith("明天测试节") or not tm.startswith("明天测试节"):
        failures.append(f"{label} 节日未优先：sub={sub} tm={tm}")
    if personal and "｜你的 " not in tm:
        failures.append(f"{label} 节日个人分缺失：{tm}")
    if personal and "｜通用「" not in tm:
        failures.append(f"{label} 节日个人行通用档位未标来源：{tm}")
    if personal and ("穿" in sub or "宜" in sub):
        failures.append(f"{label} 节日个人折叠钩子混入未标注通用宜忌：{sub}")
    if not personal and "｜通用「" not in tm:
        failures.append(f"{label} 节日通用档位未标来源：{tm}")

if failures:
    print("probe_round187_personalization_provenance FAIL")
    for failure in failures:
        print(" -", failure)
    sys.exit(1)
print("probe_round187_personalization_provenance PASS: 通用/个人能量与明日预告来源分层清晰")
