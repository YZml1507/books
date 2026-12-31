#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""R133 年月日 memorable-date 输入回归。

判据：
1. 11 组/33 个年月日字段均为 text + inputmode=numeric + pattern + maxlength +
   enterkeyhint；时辰/卦数等其他 number 字段不被误改。
2. 整段日期粘贴只分发值，不自动跳焦；input/change 事件维持 data-touched/data-me 语义。
3. 有效满长输入不弹“最多 N 个字”，真正溢出才提醒；移动布局不横溢出。
4. 粘贴后的值能走真实八字提交。
"""
from __future__ import annotations

import json
import os
import re
import sys
from pathlib import Path

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
for _p in (ROOT, os.path.join(ROOT, "src")):
    if _p not in sys.path:
        sys.path.insert(0, _p)
try:
    sys.stdout.reconfigure(encoding="utf-8")
except Exception:
    pass

from probes.probe_round27_chat_hierarchy import free_port  # noqa: E402
from probes.probe_round99_muyu_write_gate import start_server, stop_server, wait_ready  # noqa: E402

INDEX = Path(ROOT) / "web/static/index.html"
APP = Path(ROOT) / "web/static/app.js"
CSS = Path(ROOT) / "web/static/styles.css"

TRIPLES = [
    ("acctY", "acctM", "acctD"),
    ("year", "month", "day"),
    ("ly_year", "ly_month", "ly_day"),
    ("hl_year", "hl_month", "hl_day"),
    ("qm_year", "qm_month", "qm_day"),
    ("th_year", "th_month", "th_day"),
    ("rg_year", "rg_month", "rg_day"),
    ("hh_a_year", "hh_a_month", "hh_a_day"),
    ("hh_b_year", "hh_b_month", "hh_b_day"),
    ("b_year", "b_month", "b_day"),
]


def static_checks(failures: list[str]) -> None:
    html = INDEX.read_text(encoding="utf-8")
    app = APP.read_text(encoding="utf-8")
    css = CSS.read_text(encoding="utf-8")
    tags = re.findall(r"<input\b[^>]*>", html, re.S)
    by_id = {}
    daily = []
    for tag in tags:
        im = re.search(r'\bid="([^"]+)"', tag)
        if im:
            by_id[im.group(1)] = tag
        dm = re.search(r'\bdata-k="([ymd])"', tag)
        if dm:
            daily.append((dm.group(1), tag))

    date_tags = [t for t in tags if 'date-part' in t]
    if len(date_tags) != 33:
        failures.append(f"date-part 数量不是 33：{len(date_tags)}")
    expected = {"y": ("4", "next"), "m": ("2", "next"), "d": ("2", "done")}
    for triple in TRIPLES:
        for ident, part in zip(triple, "ymd"):
            tag = by_id.get(ident)
            if not tag:
                failures.append(f"缺少年月日字段 {ident}")
                continue
            ml, key = expected[part]
            for needle in (
                'type="text"', 'inputmode="numeric"', 'pattern="[0-9]*"',
                'class="date-part"', f'maxlength="{ml}"', f'enterkeyhint="{key}"',
            ):
                if needle not in tag:
                    failures.append(f"{ident} 缺 {needle}")
            if 'type="number"' in tag or re.search(r'\s(?:min|max)="', tag):
                failures.append(f"{ident} 仍带 number/min/max 语义")
    if sorted(k for k, _t in daily) != ["d", "m", "y"]:
        failures.append("dailyAsk 三段 date-part 缺失")
    for k, tag in daily:
        ml, key = expected[k]
        if f'maxlength="{ml}"' not in tag or f'enterkeyhint="{key}"' not in tag:
            failures.append(f"dailyAsk {k} maxlength/enterkeyhint 错")

    for needle in (
        "var _DATE_TRIPLES", "function _parseDatePasteText",
        "document.addEventListener('paste'", "new Event('input'",
        "document.addEventListener('beforeinput'",
        ".field:has(> input.date-part)",
    ):
        haystack = app if needle != ".field:has(> input.date-part)" else css
        if needle not in haystack:
            failures.append(f"R133 接线缺 {needle}")
    block = app[app.find("var _DATE_TRIPLES"):app.find("/* 用户手动输入即解除预填标记")]
    if ".focus(" in block:
        failures.append("R133 粘贴分发不得自动跳焦")
    if "'acctH'" in block or "'hour'" in block or "'qm_hour'" in block:
        failures.append("R133 不应把时辰/小时纳入年月日三段")
    print("date-static", json.dumps({
        "dateParts": len(date_tags), "triples": len(TRIPLES) + 1,
    }, ensure_ascii=False))


def _paste(page, selector: str, text: str) -> dict:
    return page.evaluate(
        """([sel, text]) => {
          const node = document.querySelector(sel);
          node.focus();
          const dt = new DataTransfer();
          dt.setData('text/plain', text);
          node.dispatchEvent(new ClipboardEvent('paste', {
            clipboardData: dt, bubbles: true, cancelable: true,
          }));
          return {active: document.activeElement === node,
                  activeId: document.activeElement && document.activeElement.id,
                  activeK: document.activeElement && document.activeElement.dataset.k};
        }""",
        [selector, text])


def browser_checks(failures: list[str]) -> None:
    try:
        from playwright.sync_api import sync_playwright
    except ImportError:
        print("date-browser SKIP-ENV: playwright 未安装")
        return
    port = next((p for p in range(10240, 10275) if free_port(p)), None)
    if port is None:
        print("date-browser SKIP-ENV: 无空闲端口")
        return
    srv = start_server(port, False)
    try:
        if not wait_ready(port):
            print("date-browser SKIP-ENV: 服务未就绪")
            return
        with sync_playwright() as p:
            browser = p.chromium.launch()
            page = browser.new_page(viewport={"width": 390, "height": 844},
                                    color_scheme="dark")
            errors = []
            page.on("pageerror", lambda e: errors.append(str(e)))
            page.goto(f"http://127.0.0.1:{port}/?view=bazi", wait_until="load",
                      timeout=30000)
            page.wait_for_timeout(900)
            if page.locator("#authWall").is_visible():
                page.click("#acctGuest")
                page.wait_for_timeout(350)

            attrs = page.evaluate("""['year','month','day'].map(id => {
              const e = document.getElementById(id);
              return {id, type:e.type, mode:e.getAttribute('inputmode'),
                      pattern:e.getAttribute('pattern'), max:e.getAttribute('maxlength'),
                      hint:e.getAttribute('enterkeyhint'), cls:e.className};
            })""")
            if [x["type"] for x in attrs] != ["text", "text", "text"]:
                failures.append(f"浏览器 date type 错：{attrs}")

            boxes = page.evaluate("""['year','month','day'].map(id => {
              const r = document.getElementById(id).getBoundingClientRect();
              return {id, x:r.x, y:r.y, w:r.width, h:r.height};
            })""")
            hscroll = page.evaluate("document.documentElement.scrollWidth - document.documentElement.clientWidth")
            if hscroll > 0:
                failures.append(f"移动生日输入横向溢出 {hscroll}px")
            if max(x["y"] for x in boxes) - min(x["y"] for x in boxes) > 2:
                failures.append(f"390px 年月日不在同一输入行：{boxes}")

            # 满长是有效生日，不应误报；继续多敲一位才提示且焦点不自动跳走。
            page.click("#year")
            page.type("#year", "1995", delay=15)
            page.wait_for_timeout(150)
            toast0 = page.locator(".toast-msg").all_inner_texts()
            focus0 = page.evaluate("document.activeElement && document.activeElement.id")
            if any("4 位数字就够" in x for x in toast0):
                failures.append("输满 4 位有效年份被误报截断")
            if focus0 != "year":
                failures.append(f"输满年份后焦点被自动移走：{focus0}")
            page.type("#year", "6", delay=15)
            page.wait_for_timeout(180)
            toast1 = page.locator(".toast-msg").all_inner_texts()
            if page.input_value("#year") != "1995" or not any("4 位数字就够" in x for x in toast1):
                failures.append(f"年份溢出未正确拦截/提醒：value={page.input_value('#year')} toast={toast1}")

            # 各格式粘贴分发；焦点留在原字段，data-touched/data-me 语义随真实 input 事件走。
            page.evaluate("""['year','month','day'].forEach(id => {
              const e = document.getElementById(id); e.value = ''; e.dataset.me = '1';
            })""")
            focus = _paste(page, "#month", "１９９６年２月７日")
            vals = [page.input_value("#year"), page.input_value("#month"), page.input_value("#day")]
            meta = page.evaluate("""['year','month','day'].map(id => {
              const e = document.getElementById(id);
              return {touched:e.dataset.touched, me:e.dataset.me || '', maxHit:e.dataset.maxHit || ''};
            })""")
            if vals != ["1996", "02", "07"]:
                failures.append(f"中文全角粘贴未分发：{vals}")
            if not focus["active"] or focus["activeId"] != "month":
                failures.append(f"粘贴后焦点被移走：{focus}")
            if any(x["touched"] != "1" or x["me"] or x["maxHit"] for x in meta):
                failures.append(f"粘贴后 touched/me/maxHit 语义错：{meta}")

            cases = [
                ("#ly_year", "#ly_year,#ly_month,#ly_day", "19950817", ["1995", "08", "17"]),
                ("#hl_month", "#hl_year,#hl_month,#hl_day", "1995/8/7", ["1995", "08", "07"]),
                ("#qm_day", "#qm_year,#qm_month,#qm_day", "1995-08-17", ["1995", "08", "17"]),
                ("#th_year", "#th_year,#th_month,#th_day", "1995年8月17日", ["1995", "08", "17"]),
                ("#rg_year", "#rg_year,#rg_month,#rg_day", "1995 8 7", ["1995", "08", "07"]),
            ]
            matrix = []
            for target, group, text, expected in cases:
                ids = group.split(",")
                page.evaluate("""ids => ids.forEach(sel => { document.querySelector(sel).value = ''; })""", ids)
                _paste(page, target, text)
                got = [page.input_value(sel) for sel in ids]
                matrix.append({"text": text, "got": got})
                if got != expected:
                    failures.append(f"粘贴格式 {text} 分发错：{got}")
            # dailyAsk 走 data-k 分组（无 id），是独立解析分支。
            page.goto(f"http://127.0.0.1:{port}/", wait_until="load", timeout=30000)
            page.wait_for_timeout(650)
            if page.locator("#authWall").is_visible():
                page.click("#acctGuest")
                page.wait_for_timeout(250)
            page.click("#dailyCover")
            page.wait_for_timeout(180)
            page.evaluate("""document.querySelectorAll('.da-in[data-k="y"],.da-in[data-k="m"],.da-in[data-k="d"]')
              .forEach(e => { e.value=''; e.dataset.me='1'; })""")
            daily_focus = _paste(page, '.da-in[data-k="m"]', "1996/2/7")
            daily_vals = page.evaluate("""[...document.querySelectorAll('.da-in[data-k="y"],.da-in[data-k="m"],.da-in[data-k="d"]')].map(e => e.value)""")
            daily_meta = page.evaluate("""[...document.querySelectorAll('.da-in[data-k="y"],.da-in[data-k="m"],.da-in[data-k="d"]')].map(e => ({touched:e.dataset.touched, me:e.dataset.me || ''}))""")
            if daily_vals != ["1996", "02", "07"]:
                failures.append(f"dailyAsk 粘贴未分发：{daily_vals}")
            if not daily_focus["active"] or daily_focus["activeK"] != "m":
                failures.append(f"dailyAsk 粘贴后焦点被移走：{daily_focus}")
            if any(x["touched"] != "1" or x["me"] for x in daily_meta):
                failures.append(f"dailyAsk 粘贴后 touched/me 语义错：{daily_meta}")

            # 本命盘抽屉是最窄的非 compact 弹性行：320px 下年月日也必须同组同行，
            # 不能把「日」甩到下一行。时辰换行可以接受。
            page.set_viewport_size({"width": 320, "height": 844})
            page.goto(f"http://127.0.0.1:{port}/?view=xingzuo", wait_until="load", timeout=30000)
            page.wait_for_timeout(550)
            if page.locator("#authWall").is_visible():
                page.click("#acctGuest")
                page.wait_for_timeout(220)
            page.locator("summary", has_text="查我的本命盘").first.click()
            page.wait_for_timeout(150)
            birth_boxes = page.evaluate("""['b_year','b_month','b_day'].map(id => {
              const r = document.getElementById(id).getBoundingClientRect();
              return {id, y:r.y, w:r.width, x:r.x};
            })""")
            birth_ox = page.evaluate("document.documentElement.scrollWidth - document.documentElement.clientWidth")
            if len({round(x["y"], 1) for x in birth_boxes}) != 1 or birth_ox:
                failures.append(f"320px 本命盘年月日未同组同行/溢出：{birth_boxes} ox={birth_ox}")
            page.set_viewport_size({"width": 390, "height": 844})

            print("date-browser", json.dumps({
                "attrs": attrs, "boxes": boxes, "paste": vals, "matrix": matrix,
                "toastOnValid": toast0, "toastOnOverflow": toast1,
                "dailyPaste": daily_vals, "birth320": birth_boxes,
            }, ensure_ascii=False))

            # 真实提交：分发出的 padded text 与 num() 契约兼容。
            page.goto(f"http://127.0.0.1:{port}/?view=bazi", wait_until="load", timeout=30000)
            page.wait_for_timeout(650)
            if page.locator("#authWall").is_visible():
                page.click("#acctGuest")
                page.wait_for_timeout(250)
            page.evaluate("""['year','month','day'].forEach(id => { document.getElementById(id).value = ''; })""")
            _paste(page, "#year", "1996-02-07")
            page.select_option("#gender", "女")
            page.click("#submit")
            page.wait_for_timeout(2400)
            result = page.locator("#result").inner_text()
            if "排盘结果" not in result or "1996-2-7" not in result:
                failures.append("粘贴后的年月日不能完成真实排盘提交：" + result[:120])
            if errors:
                failures.append("页面 JS 错误：" + " | ".join(errors[:3]))
            browser.close()
    finally:
        stop_server(srv)


def main() -> int:
    os.environ["BOOKS_LLM_DISABLE"] = "1"
    failures: list[str] = []
    static_checks(failures)
    browser_checks(failures)
    if failures:
        print("probe_round133_date_input FAIL")
        for f in failures:
            print(" -", f)
        return 1
    print("probe_round133_date_input PASS")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
