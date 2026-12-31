#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""R147 跨年季手账密度回归。

判据：
1. 桌面零记录心情历不自动展开；空态 scent 仍可见，桌面有记录仍展开预览。
2. 首层节日胶囊保留时令与行动提示，但用紧凑短句，不把贵人/宜忌挤到下一行。
3. 跨年季桌面手账高度回到 700px 内；移动/窄屏无横向溢出。
4. 完整节日解释不删，仍由 `_festTip` 服务结果页/黄历等主动阅读层。
"""
import datetime as dt
import json
import os
import sys
import urllib.parse

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
for _p in (ROOT, os.path.join(ROOT, "src")):
    if _p not in sys.path:
        sys.path.insert(0, _p)
try:
    sys.stdout.reconfigure(encoding="utf-8")
except Exception:
    pass

from probes.probe_round126_progressive_account import start_server  # noqa: E402


def seed_script(with_mood=False):
    today = dt.date.today().isoformat()
    old = (dt.date.today() - dt.timedelta(days=4)).isoformat()
    s = (
        "localStorage.clear();"
        "localStorage.setItem('xmguest','1');"
        "localStorage.setItem('welcomed','1');"
        "localStorage.setItem('me',JSON.stringify({y:1995,m:5,d:20,h:9,g:'女',n:'阿雪'}));"
        "localStorage.setItem('dailyRevealed:" + today + "','1');"
        "localStorage.setItem('usage:last','" + old + "');"
    )
    if with_mood:
        s += (
            "for(let i=13;i>=0;i--){const d=new Date();d.setDate(d.getDate()-i);"
            "const k=d.getFullYear()+'-'+String(d.getMonth()+1).padStart(2,'0')+'-'+String(d.getDate()).padStart(2,'0');"
            "localStorage.setItem('mood:'+k,String(i%4));}"
        )
    return s


def install_seasonal_route(page):
    today = dt.date.today().isoformat()

    def handle(route):
        response = route.fetch()
        try:
            data = json.loads(response.body().decode("utf-8"))
        except Exception:
            route.fulfill(response=response)
            return
        parsed = urllib.parse.urlparse(route.request.url)
        qs = urllib.parse.parse_qs(parsed.query)
        date_values = qs.get("date") or []
        # 已建档用户走 POST /api/daily，无 query；游客 GET 常带 date=today。
        is_today = not date_values or any(x in ("today", today) for x in date_values)
        if is_today:
            data["festival"] = ["跨年夜", "数九·二九"]
        route.fulfill(
            status=response.status,
            headers={k: v for k, v in response.headers.items()
                     if k.lower() not in ("content-length", "content-encoding")},
            json=data,
        )

    page.route("**/api/daily*", handle)


def measure(page):
    return page.evaluate("""() => {
      const q=s=>document.querySelector(s);
      const r=e=>e?e.getBoundingClientRect().toJSON():null;
      const pair=q('.dm-pair'), yiji=q('.dm-yiji'), fest=q('#dailyFest');
      return {
        journalH:r(q('#dailyJournal'))?.height||0,
        metaH:r(q('#djTodayBody .daily-meta'))?.height||0,
        moodOpen:!!q('#moodHistory')?.open,
        moodHidden:!!q('#moodHistory')?.hidden,
        moodSub:q('#moodHistorySub')?.textContent||'',
        moodDots:document.querySelectorAll('#moodCal .mood-dot:not(.mood-dot-empty)').length,
        festText:fest?.innerText||'',
        fullTip:window._festTip?window._festTip('跨年夜'):'',
        compactTip:window._festCompactTip?window._festCompactTip('跨年夜'):'',
        festRect:r(fest), pairRect:r(pair), yijiRect:r(yiji),
        personalHost:!!(q('#dailyYearEnd')&&q('#dailyYearEnd').closest('#djPersonalBody')),
        ox:document.documentElement.scrollWidth-document.documentElement.clientWidth
      };
    }""")


def main():
    try:
        from playwright.sync_api import sync_playwright
    except ImportError:
        print("probe_round147_seasonal_density SKIP-ENV: playwright 未安装")
        return 2
    try:
        srv, base = start_server()
    except RuntimeError as exc:
        print("probe_round147_seasonal_density SKIP-ENV:", exc)
        return 2
    failures = []
    report = {}
    try:
        with sync_playwright() as pw:
            browser = pw.chromium.launch()
            cases = (
                ("desktop-empty", {"width": 1280, "height": 800}, False, False),
                ("desktop-moods", {"width": 1280, "height": 800}, True, True),
                ("mobile390-empty", {"width": 390, "height": 844}, False, False),
                ("narrow320-empty", {"width": 320, "height": 568}, False, False),
            )
            for label, vp, with_mood, expect_open in cases:
                ctx = browser.new_context(viewport=vp, timezone_id="Asia/Shanghai", locale="zh-CN")
                ctx.add_init_script(seed_script(with_mood))
                page = ctx.new_page()
                errors = []
                page.on("pageerror", lambda e: errors.append(str(e)))
                install_seasonal_route(page)
                page.goto(base + "/", wait_until="domcontentloaded")
                page.wait_for_function("() => !!window.__lastDaily", timeout=15000)
                page.wait_for_selector("#dailyFest", state="attached", timeout=10000)
                page.wait_for_timeout(1000)
                page.evaluate("document.querySelector('#dailyJournal').open=true")
                page.wait_for_timeout(180)
                data = measure(page)
                data["errors"] = errors[:]
                report[label] = data

                if data["moodHidden"] or data["moodOpen"] != expect_open:
                    failures.append(f"{label} 心情历披露状态错误：{data}")
                if not data["festText"] or "零点前给今年收个尾" not in data["festText"]:
                    failures.append(f"{label} 节日短提示缺失/未压缩：{data['festText']}")
                if "今年最后一晚" in data["festText"] or "这一年" in data["festText"]:
                    failures.append(f"{label} 首层节日胶囊仍带完整解释：{data['festText']}")
                if data["compactTip"] != "零点前给今年收个尾":
                    failures.append(f"{label} 手写短动作表未生效：{data['compactTip']}")
                if "今年最后一晚：零点前给这一年收个尾" not in data["fullTip"]:
                    failures.append(f"{label} 主动阅读层完整节日解释被误删：{data['fullTip']}")
                if data["ox"] != 0:
                    failures.append(f"{label} 横向溢出：{data['ox']}")
                if errors:
                    failures.append(f"{label} JS 错误：{errors[:2]}")
                if label == "desktop-empty":
                    fr, pr, yr = data["festRect"], data["pairRect"], data["yijiRect"]
                    same_row = fr and pr and yr and abs(fr["y"] - pr["y"]) < 2 and abs(fr["y"] - yr["y"]) < 2
                    if not same_row:
                        failures.append(f"{label} 节日胶囊仍未与贵人/宜忌同行：{data}")
                    if data["journalH"] >= 700:
                        failures.append(f"{label} 跨年季手账仍过高：{data['journalH']}")
                    if "先点上面一个心情" not in data["moodSub"]:
                        failures.append(f"{label} 零记录教学 scent 丢失：{data}")
                if label == "desktop-moods" and data["moodDots"] != 14:
                    failures.append(f"{label} 有记录桌面预览色点不完整：{data}")
                if label.startswith("mobile") or label.startswith("narrow"):
                    # 移动/窄屏仍沿用 R52 高度预算，且长节日可自然换行但不能撑破既有阈值。
                    limit = 850 if vp["width"] == 390 else 910
                    if data["journalH"] > limit:
                        failures.append(f"{label} 移动手账高度超预算：{data['journalH']} > {limit}")
                ctx.close()
            browser.close()
    finally:
        srv.terminate()
        try:
            srv.wait(timeout=8)
        except Exception:
            srv.kill()
    print("round147", json.dumps(report, ensure_ascii=False))
    if failures:
        print("probe_round147_seasonal_density FAIL")
        for f in failures:
            print(" -", f)
        return 1
    print("probe_round147_seasonal_density PASS")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
