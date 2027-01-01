#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""R175 合拍指数视觉层级回归。

判据：
1. 数字在弧线下方，position:static，几何上绝不与 SVG 弧线重叠。
2. 小熊与仪表盘在同一张横向分数卡内；移动/窄屏/桌面都不溢出。
3. 数字颜色随统一分档走且与弧线同色系，端点只保留 35/99。
4. 深色模式使用提亮后的档位色，320/390/桌面均保持紧凑可读。
"""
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

CASES = {
    "high": ((1989, 10, 19), (1988, 8, 5), "rgb(201, 64, 118)"),
    "steady": ((1993, 8, 22), (1993, 4, 14), "rgb(198, 106, 34)"),
    "friction": ((1995, 3, 15), (1991, 12, 7), "rgb(169, 101, 63)"),
    "low": ((1990, 8, 16), (1989, 3, 7), "rgb(111, 102, 93)"),
}

MEASURE = r"""() => {
 const q=s=>document.querySelector('#hhResult '+s)?.getBoundingClientRect();
 const gauge=document.querySelector('#hhResult .hh-gauge');
 const scale=document.querySelector('#hhResult .hh-g-scale');
 return {
  hero:q('.hh-hero'),bear:q('.hh-bear'),gauge:q('.hh-gauge'),
  svg:q('.hh-gauge svg'),scale:q('.hh-g-scale'),num:q('.hh-g-num'),
  numPos:getComputedStyle(document.querySelector('#hhResult .hh-g-num')).position,
  numColor:getComputedStyle(document.querySelector('#hhResult .hh-g-num strong')).color,
  scaleBits:(scale?.innerText||'').trim().split(/\s+/).filter(Boolean),
  aria:gauge?.getAttribute('aria-label')||'',
  ox:document.documentElement.scrollWidth-document.documentElement.clientWidth
 };
}"""


def fill_case(page, case):
    a, b = case[0], case[1]
    for prefix, value in (("hh_a", a), ("hh_b", b)):
        page.fill(f"#{prefix}_year", str(value[0]))
        page.fill(f"#{prefix}_month", str(value[1]))
        page.fill(f"#{prefix}_day", str(value[2]))
    page.select_option("#hh_a_gender", "女")
    page.select_option("#hh_b_gender", "男")


def open_result(page, base, key):
    page.goto(base + "/?view=hehun", wait_until="domcontentloaded")
    page.wait_for_timeout(650)
    fill_case(page, CASES[key])
    page.click("#hhSubmit")
    page.wait_for_selector("#hhResult .hh-gauge", timeout=15000)
    page.wait_for_timeout(180)
    return page.evaluate(MEASURE)


def check_layout(st, name, viewport_width, failures):
    hero, bear, gauge, svg, scale, num = (st["hero"], st["bear"], st["gauge"],
                                          st["svg"], st["scale"], st["num"])
    if not all([hero, bear, gauge, svg, scale, num]):
        failures.append(f"{name} 分数卡节点缺失：{st}")
        return
    if bear["right"] > gauge["left"] + 2:
        failures.append(f"{name} 插画与仪表盘未横向并排：{st}")
    if num["top"] < svg["bottom"] - 0.5 or scale["top"] < svg["bottom"] - 1.5:
        failures.append(f"{name} 数字/刻度仍压进弧线区：{st}")
    if st["numPos"] != "static":
        failures.append(f"{name} 数字仍绝对定位压弧：{st['numPos']}")
    if st["scaleBits"] != ["35", "99"] or "范围35到99" not in st["aria"]:
        failures.append(f"{name} 端点/无障碍分域披露异常：{st}")
    if hero["width"] > viewport_width or st["ox"] != 0:
        failures.append(f"{name} 分数卡横向溢出：hero={hero['width']} ox={st['ox']}")
    limit = 230 if viewport_width >= 900 else 196
    if hero["height"] > limit:
        failures.append(f"{name} 分数卡失去紧凑性：height={hero['height']}")


def main():
    try:
        from playwright.sync_api import sync_playwright
    except ImportError:
        print("probe_round175_hehun_score_layout SKIP-ENV: playwright 未安装")
        return 2
    try:
        srv, base = start_server()
    except RuntimeError as exc:
        print("probe_round175_hehun_score_layout SKIP-ENV:", exc)
        return 2
    failures = []
    report = {"bands": {}, "layout": {}}
    try:
        with sync_playwright() as pw:
            browser = pw.chromium.launch()
            # 390px 四档：颜色与几何同时验。
            ctx = browser.new_context(
                viewport={"width": 390, "height": 844}, service_workers="block",
                timezone_id="Asia/Shanghai", locale="zh-CN")
            ctx.add_init_script("localStorage.clear();localStorage.setItem('welcomed','1');")
            for key, case in CASES.items():
                page = ctx.new_page()
                errors = []
                page.on("pageerror", lambda e: errors.append(str(e)))
                st = open_result(page, base, key)
                report["bands"][key] = st
                check_layout(st, key, 390, failures)
                if st["numColor"] != case[2]:
                    failures.append(f"{key} 数字未随档同色系：{st['numColor']} != {case[2]}")
                if errors:
                    failures.append(f"{key} JS错误：{errors[:2]}")
                page.close()
            ctx.close()

            # 320 窄屏、桌面、深色：验证布局收缩/展开与暗色提亮。
            for name, vp, theme in (
                ("narrow320", {"width": 320, "height": 568}, "light"),
                ("desktop1280", {"width": 1280, "height": 900}, "light"),
                ("dark390", {"width": 390, "height": 844}, "dark"),
            ):
                ctx = browser.new_context(
                    viewport=vp, service_workers="block",
                    timezone_id="Asia/Shanghai", locale="zh-CN")
                ctx.add_init_script(
                    "localStorage.clear();localStorage.setItem('welcomed','1');"
                    "localStorage.setItem('uiTheme','" + theme + "');")
                page = ctx.new_page()
                errors = []
                page.on("pageerror", lambda e: errors.append(str(e)))
                st = open_result(page, base, "friction")
                report["layout"][name] = st
                check_layout(st, name, vp["width"], failures)
                if name == "desktop1280" and not (360 <= st["hero"]["width"] <= 420):
                    failures.append(f"桌面分数卡宽度异常：{st['hero']['width']}")
                if name == "dark390" and st["numColor"] != "rgb(229, 182, 148)":
                    failures.append(f"深色磕绊数字未提亮：{st['numColor']}")
                if errors:
                    failures.append(f"{name} JS错误：{errors[:2]}")
                page.close()
                ctx.close()
            browser.close()
    finally:
        srv.terminate()
        try:
            srv.wait(timeout=5)
        except Exception:
            srv.kill()

    if failures:
        print("probe_round175_hehun_score_layout FAIL")
        for f in failures:
            print(" -", f)
        print("report", json.dumps(report, ensure_ascii=False, indent=2))
        return 1
    print("probe_round175_hehun_score_layout PASS:", json.dumps(report, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
