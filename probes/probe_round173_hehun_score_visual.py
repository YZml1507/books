#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""R173 合拍指数视觉—分数同口径回归。

判据：
1. 后端新增 match_band/match_scale/match_reasons，且与 warm 判词同档。
2. 表盘按真实 35–99 分域画：stroke-dashoffset 与分数线性对应。
3. 高/中/磨/低四档使用同档颜色、档位文案和小熊插画。
4. 分数下方必须有一句人话原因，不许再回到“图、数、判词各说各话”。
"""
import json
import math
import os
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

CASES = {
    "high": {
        "a": (1989, 10, 19), "b": (1988, 8, 5), "score": 86,
        "label": "上等合拍", "img": "/static/cream/hehun-bear.jpg",
        "stroke": "rgb(232, 93, 143)", "reason": "日支子/辰半合",
    },
    "steady": {
        "a": (1993, 8, 22), "b": (1993, 4, 14), "score": 79,
        "label": "中上磨合", "img": "/static/cream/hehun-bear-steady.jpg",
        "stroke": "rgb(232, 162, 92)", "reason": "日主同气相属",
    },
    "friction": {
        "a": (1995, 3, 15), "b": (1991, 12, 7), "score": 52,
        "label": "磕绊偏多", "img": "/static/cream/hehun-bear-friction.jpg",
        "stroke": "rgb(201, 133, 93)", "reason": "日支巳/亥相冲",
    },
    "low": {
        "a": (1990, 8, 16), "b": (1989, 3, 7), "score": 43,
        "label": "偏不合适", "img": "/static/cream/hehun-bear-friction.jpg",
        "stroke": "rgb(155, 141, 128)", "reason": "本命五行相克",
    },
}


def post_json(url, payload):
    data = json.dumps(payload).encode("utf-8")
    req = urllib.request.Request(
        url, data=data, headers={"Content-Type": "application/json"})
    with urllib.request.urlopen(req, timeout=20) as resp:
        return json.loads(resp.read().decode("utf-8"))


def payload(case):
    a, b = case["a"], case["b"]
    return {
        "a_year": a[0], "a_month": a[1], "a_day": a[2],
        "a_hour": 10, "a_gender": "女",
        "b_year": b[0], "b_month": b[1], "b_day": b[2],
        "b_hour": 10, "b_gender": "男",
    }


def fill_case(page, case):
    for prefix, value in (("hh_a", case["a"]), ("hh_b", case["b"])):
        page.fill(f"#{prefix}_year", str(value[0]))
        page.fill(f"#{prefix}_month", str(value[1]))
        page.fill(f"#{prefix}_day", str(value[2]))
    page.select_option("#hh_a_gender", "女")
    page.select_option("#hh_b_gender", "男")


def main():
    try:
        from playwright.sync_api import sync_playwright
    except ImportError:
        print("probe_round173_hehun_score_visual SKIP-ENV: playwright 未安装")
        return 2
    try:
        srv, base = start_server()
    except RuntimeError as exc:
        print("probe_round173_hehun_score_visual SKIP-ENV:", exc)
        return 2
    failures = []
    report = {}
    try:
        # API 契约：后端必须给前端唯一分档事实源。
        api = post_json(base + "/api/hehun", payload(CASES["friction"]))
        report["api_friction"] = {
            "score": api.get("match_score"),
            "band": api.get("match_band"),
            "label": api.get("match_band_label"),
            "scale": api.get("match_scale"),
            "reasons": api.get("match_reasons"),
        }
        if api.get("match_score") != 52 or api.get("match_band") != "friction":
            failures.append(f"API friction 分/档错误：{report['api_friction']}")
        if api.get("match_band_label") != "磕绊偏多":
            failures.append(f"API friction 档位文案错误：{api.get('match_band_label')}")
        if (api.get("match_scale") or {}) != {"min": 35, "max": 99}:
            failures.append(f"API 分域错误：{api.get('match_scale')}")
        _mr = api.get("match_reasons") or {}
        if "日支巳/亥相冲" not in (_mr.get("minus") or []):
            failures.append(f"API 减分原因缺失：{_mr}")
        if "纳音相生" not in (_mr.get("plus") or []):
            failures.append(f"API 加分原因缺失：{_mr}")
        _first = ((api.get("warm") or {}).get("reply") or [""])[0]
        if "磕绊偏多" not in _first:
            failures.append(f"API 视觉档与 warm 判词不同：{_first}")

        with sync_playwright() as pw:
            browser = pw.chromium.launch()
            ctx = browser.new_context(
                viewport={"width": 390, "height": 844},
                service_workers="block", timezone_id="Asia/Shanghai",
                locale="zh-CN")
            ctx.add_init_script("localStorage.clear();localStorage.setItem('welcomed','1');")
            for key, case in CASES.items():
                page = ctx.new_page()
                errors = []
                page.on("pageerror", lambda e: errors.append(str(e)))
                page.goto(base + "/?view=hehun", wait_until="domcontentloaded")
                page.wait_for_timeout(700)
                fill_case(page, case)
                page.click("#hhSubmit")
                page.wait_for_selector("#hhResult .hh-gauge", timeout=15000)
                page.wait_for_timeout(250)
                st = page.evaluate("""() => ({
                  score:document.querySelector('#hhResult .hh-g-num strong')?.textContent,
                  band:document.querySelector('#hhResult .hh-g-band')?.textContent,
                  cls:document.querySelector('#hhResult .hh-gauge')?.className || '',
                  img:document.querySelector('#hhResult .hh-bear')?.getAttribute('src'),
                  why:document.querySelector('#hhResult .hh-why')?.textContent || '',
                  scale:document.querySelector('#hhResult .hh-g-scale')?.innerText || '',
                  aria:document.querySelector('#hhResult .hh-gauge')?.getAttribute('aria-label') || '',
                  off:Number(document.querySelector('#hhResult .hh-g-fl')?.getAttribute('stroke-dashoffset')),
                  stroke:getComputedStyle(document.querySelector('#hhResult .hh-g-fl')).stroke,
                  ox:document.documentElement.scrollWidth-document.documentElement.clientWidth
                })""")
                report[key] = st
                if st["score"] != str(case["score"]):
                    failures.append(f"{key} 分数不符：{st}")
                if st["band"] != case["label"] or f"band-{key}" not in st["cls"]:
                    failures.append(f"{key} 档位/类名不符：{st}")
                if st["img"] != case["img"]:
                    failures.append(f"{key} 插画未随档切换：{st}")
                if st["stroke"] != case["stroke"]:
                    failures.append(f"{key} 颜色未随档切换：{st['stroke']} != {case['stroke']}")
                if case["reason"] not in st["why"]:
                    failures.append(f"{key} 原因句缺失：{st['why']}")
                if "35" not in st["scale"] or "99" not in st["scale"] or "范围35到99" not in st["aria"]:
                    failures.append(f"{key} 分域披露缺失：{st}")
                expect = math.pi * 55 * (1 - (case["score"] - 35) / 64)
                if abs(st["off"] - expect) > 0.15:
                    failures.append(f"{key} 弧度未按35-99映射：off={st['off']} expect={expect:.1f}")
                if st["ox"] != 0 or errors:
                    failures.append(f"{key} 横向溢出/JS错误：ox={st['ox']} errors={errors[:2]}")
                page.close()
            browser.close()
    finally:
        srv.terminate()
        try:
            srv.wait(timeout=5)
        except Exception:
            srv.kill()

    if failures:
        print("probe_round173_hehun_score_visual FAIL")
        for f in failures:
            print(" -", f)
        print("report", json.dumps(report, ensure_ascii=False, indent=2))
        return 1
    print("probe_round173_hehun_score_visual PASS:",
          json.dumps({k: v for k, v in report.items() if k != 'api_friction'},
                     ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
