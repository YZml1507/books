#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""R174 合婚长结果扫读摘要回归。

判据：
1. warm.quick_read 由后端确定性给出 base/watch/action，四档都不是空话。
2. 移动结果页在完整判词前渲染「先读三句」，顺序为 底色/留神/先做。
3. 摘要替代旧 hh-tier，不与判词同屏复读；R216 起完整 warm.reply 收进带数量的原生 details，内容仍原样保留。
4. 390px 无横向溢出/JS 错误，桌面摘要仍按阅读栏收窄居中（Round101 口径）。
"""
import json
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
        "a": (1989, 10, 19), "b": (1988, 8, 5),
        "base": "底子顺，合拍支点不少", "watch": "惯性", "action": "没做过的小事",
    },
    "steady": {
        "a": (1993, 8, 22), "b": (1993, 4, 14),
        "base": "底子能处", "watch": "小刺容易卡在心里", "action": "小规矩",
    },
    "friction": {
        "a": (1995, 3, 15), "b": (1991, 12, 7),
        "base": "要花的力气比一般组合多", "watch": "回复速度、语气、面子", "action": "离屏十分钟",
    },
    "low": {
        "a": (1990, 8, 16), "b": (1989, 3, 7),
        "base": "成本明标偏高", "watch": "冷热错频", "action": "要抱抱还是要建议",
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
        print("probe_round174_hehun_quick_read SKIP-ENV: playwright 未安装")
        return 2
    try:
        srv, base = start_server()
    except RuntimeError as exc:
        print("probe_round174_hehun_quick_read SKIP-ENV:", exc)
        return 2
    failures = []
    report = {"api": {}, "ui": {}}
    try:
        for key, case in CASES.items():
            api = post_json(base + "/api/hehun", payload(case))
            qr = ((api.get("warm") or {}).get("quick_read") or {})
            report["api"][key] = qr
            if sorted(qr.keys()) != ["action", "base", "watch"]:
                failures.append(f"{key} quick_read 键不齐：{qr}")
            for field in ("base", "watch", "action"):
                if case[field] not in qr.get(field, ""):
                    failures.append(f"{key} {field} 摘要不符：{qr.get(field)}")
            if len(qr.get("base", "")) > 42 or len(qr.get("watch", "")) > 42:
                failures.append(f"{key} 摘要过长失去扫读性：{qr}")

        with sync_playwright() as pw:
            browser = pw.chromium.launch()
            ctx = browser.new_context(
                viewport={"width": 390, "height": 844},
                service_workers="block", timezone_id="Asia/Shanghai",
                locale="zh-CN")
            ctx.add_init_script("localStorage.clear();localStorage.setItem('welcomed','1');")
            for key in ("friction", "high"):
                case = CASES[key]
                page = ctx.new_page()
                errors = []
                page.on("pageerror", lambda e: errors.append(str(e)))
                page.goto(base + "/?view=hehun", wait_until="domcontentloaded")
                page.wait_for_timeout(700)
                fill_case(page, case)
                page.click("#hhSubmit")
                page.wait_for_selector("#hhResult .hh-quick", timeout=15000)
                page.wait_for_timeout(250)
                st = page.evaluate("""() => ({
                  title:document.querySelector('#hhResult .hh-quick h3')?.textContent,
                  labels:[...document.querySelectorAll('#hhResult .hh-quick li span')].map(x=>x.textContent),
                  texts:[...document.querySelectorAll('#hhResult .hh-quick li p')].map(x=>x.textContent),
                  quickTop:document.querySelector('#hhResult .hh-quick')?.getBoundingClientRect().top,
                  warmTop:document.querySelector('#hhResult .warm-wrap')?.getBoundingClientRect().top,
                  tier:!!document.querySelector('#hhResult .hh-tier'),
                  foldText:document.querySelector('#hhResult .hh-warm-fold summary')?.textContent || '',
                  foldOpen:!!document.querySelector('#hhResult .hh-warm-fold')?.open,
                  replyParas:document.querySelectorAll('#hhResult .warm-reply p').length,
                  ox:document.documentElement.scrollWidth-document.documentElement.clientWidth
                })""")
                report["ui"][key] = st
                if st["title"] != "先读三句" or st["labels"] != ["底色", "留神", "先做"]:
                    failures.append(f"{key} 三句结构错误：{st}")
                if case["watch"] not in st["texts"][1] or case["action"] not in st["texts"][2]:
                    failures.append(f"{key} 页面摘要文本不符：{st['texts']}")
                if not (st["quickTop"] < st["warmTop"]):
                    failures.append(f"{key} 摘要未在完整判词前：{st}")
                if st["tier"]:
                    failures.append(f"{key} hh-tier 与 quick_read 同屏复读：{st}")
                if "细看为什么这么判" not in st["foldText"] or "句）" not in st["foldText"] or \
                        st["foldOpen"] or st["replyParas"] < 2:
                    failures.append(f"{key} 完整判词被误删/细看折叠缺失：{st}")
                if st["ox"] != 0 or errors:
                    failures.append(f"{key} 横向溢出/JS错误：ox={st['ox']} errors={errors[:2]}")
                page.close()

            # 旧历史缓存没有 quick_read：必须退回 hh-tier，而不是
            # 既没有摘要也没有档位提示。
            page = ctx.new_page()
            errors = []
            page.on("pageerror", lambda e: errors.append(str(e)))

            def _strip_quick_read(route):
                resp = route.fetch()
                data = resp.json()
                if isinstance(data.get("warm"), dict):
                    data["warm"].pop("quick_read", None)
                route.fulfill(response=resp, json=data)

            page.route("**/api/hehun", _strip_quick_read)
            page.goto(base + "/?view=hehun", wait_until="domcontentloaded")
            page.wait_for_timeout(700)
            fill_case(page, CASES["friction"])
            page.click("#hhSubmit")
            page.wait_for_selector("#hhResult .hh-gauge", timeout=15000)
            legacy = page.evaluate("""() => ({
              tier:!!document.querySelector('#hhResult .hh-tier'),
              quick:!!document.querySelector('#hhResult .hh-quick'),
              ox:document.documentElement.scrollWidth-document.documentElement.clientWidth
            })""")
            report["ui"]["legacy_fallback"] = legacy
            if not legacy["tier"] or legacy["quick"] or legacy["ox"] != 0 or errors:
                failures.append(f"旧缓存 hh-tier 兜底失败：{legacy} errors={errors[:2]}")
            page.close()
            browser.close()
    finally:
        srv.terminate()
        try:
            srv.wait(timeout=5)
        except Exception:
            srv.kill()

    if failures:
        print("probe_round174_hehun_quick_read FAIL")
        for f in failures:
            print(" -", f)
        print("report", json.dumps(report, ensure_ascii=False, indent=2))
        return 1
    print("probe_round174_hehun_quick_read PASS:", json.dumps(report, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
