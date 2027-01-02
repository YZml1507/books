#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""probe_round166_daily_voice_copy.py — 日运/节日提示语气系统闸。

核心承诺：
1. 星座日运四个内容池仍为 24 条确定性文案，但不带网络梗、操纵感或重复「今日」。
2. 黄历值宫拼接句用「今天/那天轮到X座当班，宜……」，不再叠双冒号和时间词。
3. 节日完整提示/首层短提示前后端有序镜像，不写过度承诺、性别/家庭预设或网络语。

退出码：0 全绿；1 有回归；2 环境不可用。
"""
from __future__ import annotations

import datetime
import json
import os
import re
import sys
import urllib.request

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
for _p in (ROOT, os.path.join(ROOT, "src")):
    if _p not in sys.path:
        sys.path.insert(0, _p)
try:
    sys.stdout.reconfigure(encoding="utf-8")
except Exception:
    pass

from probes.probe_round126_progressive_account import start_server  # noqa: E402

BANNED = (
    "一把梭", "戳一下", "上头", "占便宜", "回血", "直球", "奶茶",
    "薅羊毛", "剁手", "小确幸", "开人", "刷在", "来电", "回忆杀",
    "容易灵", "鬼混", "躺平", "她在等", "他不太会说", "告诉她",
    "你最贵", "谁还不是个宝宝", "最坏也就是现在", "成功率翻倍",
    "走哪条路都对", "偏财运好", "另类投资", "梦是愿望", "抛硬币",
    "意外收入", "意外收获", "直觉很准", "发光的日子", "细节控",
    "运气也在", "魅力四射", "完美主义", "领导力", "财运不错",
)
EXPECTED_NOTE = "宜开口：想到的话，找合适的人说"
EXPECTED_MSG = "{when}轮到天秤座当班，宜开口：想到的话，找合适的人说"
EXPECTED_FEST = "新年第一天：写下一个小而具体的愿望"
EXPECTED_LOVE = "适合约一顿饭或一次散步，面对面更容易说开。"
EXPECTED_CAREER = "适合收尾，清掉一件拖着的任务。"
EXPECTED_WEALTH = "闲置物品可以挂出去，换回一点空间和钱。"


def js_rows(src: str, name: str) -> list[tuple[str, str]]:
    m = re.search(r"var " + re.escape(name) + r" = \[(.*?)\n\];", src, re.S)
    if not m:
        return []
    return re.findall(r"\['([^']+)', '([^']+)'\]", m.group(1))


def py_rows(src: str) -> list[tuple[str, str]]:
    m = re.search(r"_FEST_TIP = \[\n(.*?)\n\]", src, re.S)
    if not m:
        return []
    return re.findall(r'\("([^"]+)", "((?:[^"\\]|\\.)*)"\)', m.group(1))


def static_checks() -> list[str]:
    failures: list[str] = []
    from guji import xingzuo

    pools = (
        ("daily", xingzuo._DAILY_BEATS),
        ("love", xingzuo._LOVE_BEATS),
        ("career", xingzuo._CAREER_BEATS),
        ("wealth", xingzuo._WEALTH_BEATS),
    )
    for name, pool in pools:
        if len(pool) != 24 or len(set(pool)) != 24:
            failures.append(f"{name} 池长度/唯一性回归：{len(pool)}/{len(set(pool))}")
    joined = "\n".join(x for _, pool in pools for x in pool)
    joined += "\n" + "\n".join(
        str(row.get(k, "")) for row in xingzuo.SIGNS.values()
        for k in ("note", "love", "career", "wealth"))
    for bad in BANNED:
        if bad in joined:
            failures.append("星座日运网络/压力文案回潮：" + bad)
    if any(x.startswith("今日宜") for x in xingzuo._DAILY_BEATS):
        failures.append("总句池重复「今日宜」时间词")
    if any("：" not in x for x in xingzuo._DAILY_BEATS):
        failures.append("总句池丢失“宜X：行动”结构")

    services_src = open(os.path.join(ROOT, "web/services.py"), encoding="utf-8").read()
    app_src = open(os.path.join(ROOT, "web/static/app.js"), encoding="utf-8").read()
    back = py_rows(services_src)
    front = js_rows(app_src, "_FEST_TIP")
    compact = js_rows(app_src, "_FEST_COMPACT_TIP")
    if len(back) != 44 or back != front:
        failures.append(f"节日完整提示前后端镜像失配：backend={len(back)} frontend={len(front)}")
    if len(compact) != 44 or [x[0] for x in compact] != [x[0] for x in front]:
        failures.append("节日短提示数量/顺序未与完整提示对齐")
    fest_joined = "\n".join(v for _, v in back + compact)
    for bad in BANNED:
        if bad in fest_joined:
            failures.append("节日提示网络/预设文案回潮：" + bad)
    if dict(front).get("元旦") != EXPECTED_FEST:
        failures.append("元旦完整提示未按 Round166 改写")
    if dict(compact).get("元旦") != "写下一个小愿望":
        failures.append("元旦短提示未按 Round166 改写")
    if 'f"{_when}轮到{sign}座当班，{note}"' not in services_src:
        failures.append("黄历值宫句未改成逗号拼接")
    return failures


def main() -> int:
    failures = static_checks()
    if failures:
        print("probe_round166_daily_voice_copy FAIL(static)")
        for f in failures:
            print("-", f)
        return 1
    try:
        from playwright.sync_api import sync_playwright
    except ImportError:
        print("probe_round166_daily_voice_copy SKIP-ENV: playwright 未安装")
        return 2
    try:
        srv, base = start_server()
    except RuntimeError as exc:
        print("probe_round166_daily_voice_copy SKIP-ENV:", exc)
        return 2
    try:
        with urllib.request.urlopen(base + "/api/xingzuo?date=2027-01-01", timeout=10) as r:
            xz = json.loads(r.read().decode("utf-8"))
        print("api-xingzuo", {"today_sign": xz.get("today_sign"), "today_note": xz.get("today_note")})
        if xz.get("today_sign") != "天秤" or xz.get("today_note") != EXPECTED_NOTE:
            failures.append(f"/api/xingzuo 值宫句异常：{xz.get('today_sign')} {xz.get('today_note')}")
        api_text = json.dumps(xz, ensure_ascii=False)
        for bad in BANNED + ("今日宜",):
            if bad in api_text:
                failures.append("/api/xingzuo 可见文案回潮：" + bad)

        with sync_playwright() as pw:
            browser = pw.chromium.launch()
            try:
                for label, width, height, dark in (
                    ("390-light", 390, 844, False),
                    ("320-dark", 320, 568, True),
                ):
                    ctx = browser.new_context(
                        viewport={"width": width, "height": height},
                        service_workers="block", timezone_id="Asia/Shanghai",
                        color_scheme="dark" if dark else "light")
                    ctx.add_init_script(
                        "localStorage.setItem('xmguest','1');localStorage.setItem('welcomed','1');")
                    page = ctx.new_page()
                    errors: list[str] = []
                    page.on("pageerror", lambda e: errors.append(str(e)))
                    page.goto(base + "/?view=xingzuo", wait_until="domcontentloaded")
                    page.wait_for_selector(".xz-detail", timeout=15000)
                    page.click("#xzDateToggle")
                    page.evaluate("""() => {
                      xz_year.value='2027'; xz_year.dispatchEvent(new Event('change',{bubbles:true}));
                      xz_month.value='1'; xz_month.dispatchEvent(new Event('change',{bubbles:true}));
                      xz_day.value='1'; xz_day.dispatchEvent(new Event('change',{bubbles:true}));
                    }""")
                    page.click("#xzSubmit")
                    page.wait_for_function(
                        "() => document.getElementById('xzDateLabel')?.textContent === '2027年1月1日'",
                        timeout=10000)
                    page.wait_for_timeout(500)
                    xz_state = page.evaluate("""() => ({
                      note:document.querySelector('.xz-today-note')?.innerText||'',
                      palace:document.querySelector('.xz-palace-note')?.innerText||'',
                      detail:document.querySelector('.xz-detail')?.innerText||'',
                      ox:document.documentElement.scrollWidth-document.documentElement.clientWidth
                    })""")
                    print(label + "-xingzuo", xz_state)
                    if EXPECTED_NOTE not in xz_state["note"]:
                        failures.append(f"{label} 星座页值宫句未上屏：{xz_state}")
                    if "纠结时把选项写下来，比较完再决定。" not in xz_state["palace"]:
                        failures.append(f"{label} 宫位底色仍是旧伪哲理：{xz_state}")
                    for good in (EXPECTED_LOVE, EXPECTED_CAREER, EXPECTED_WEALTH):
                        if good not in xz_state["detail"]:
                            failures.append(f"{label} 星座页三维句缺失：{good}")
                    for bad in BANNED + ("今日宜",):
                        if bad in xz_state["detail"] or bad in xz_state["note"] or bad in xz_state["palace"]:
                            failures.append(f"{label} 星座页旧文案回潮：{bad}")
                    if xz_state["ox"] > 0 or errors:
                        failures.append(f"{label} 星座页溢出/JS 错误：{xz_state['ox']} {errors[:1]}")
                    ctx.close()

                    ctx = browser.new_context(
                        viewport={"width": width, "height": height},
                        service_workers="block", timezone_id="Asia/Shanghai",
                        color_scheme="dark" if dark else "light")
                    ctx.add_init_script(
                        "localStorage.setItem('xmguest','1');localStorage.setItem('welcomed','1');")
                    page = ctx.new_page()
                    errors = []
                    page.on("pageerror", lambda e: errors.append(str(e)))
                    page.goto(base + "/?view=huangli&date=2027-01-01", wait_until="domcontentloaded")
                    page.wait_for_selector(".hl-csmsg", timeout=15000)
                    page.wait_for_timeout(500)
                    hl = page.evaluate("""() => ({
                      cs:document.querySelector('.hl-csmsg')?.innerText||'',
                      fest:document.querySelector('.hl-festival')?.innerText||'',
                      ox:document.documentElement.scrollWidth-document.documentElement.clientWidth
                    })""")
                    print(label + "-huangli", hl)
                    _when = "今天" if datetime.date.today().isoformat() == "2027-01-01" else "那天"
                    if EXPECTED_MSG.format(when=_when) not in hl["cs"]:
                        failures.append(f"{label} 黄历值宫拼接句异常：{hl}")
                    if "当班：今日宜" in hl["cs"] or "当班：宜" in hl["cs"]:
                        failures.append(f"{label} 黄历值宫仍双冒号/重复今日：{hl}")
                    if EXPECTED_FEST not in hl["fest"]:
                        failures.append(f"{label} 元旦完整提示未上屏：{hl}")
                    for bad in ("容易灵", "鬼混", "躺平"):
                        if bad in hl["fest"]:
                            failures.append(f"{label} 节日旧提示回潮：{bad}")
                    if hl["ox"] > 0 or errors:
                        failures.append(f"{label} 黄历页溢出/JS 错误：{hl['ox']} {errors[:1]}")
                    ctx.close()
            finally:
                browser.close()
    finally:
        srv.terminate()
        try:
            srv.wait(timeout=5)
        except Exception:
            srv.kill()

    if failures:
        print("probe_round166_daily_voice_copy FAIL")
        for f in failures:
            print("-", f)
        return 1
    print("probe_round166_daily_voice_copy PASS: 日运/节日提示语气与镜像达标")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
