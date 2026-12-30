#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""R114 被动峰日提醒上下文回归。

判据：
1. 深链/已在叶页时，慢 /api/daily 回包不得把「电最足」被动 toast 弹到
   当前任务上，也不能视觉遮挡「生成周记卡」。
2. 提醒只挂起不丢失：回到首页且礼物仍未拆时补出；再进叶页时由现有
   showView 清理链移除。
3. warn/error 与主动操作反馈不受此闸门影响。
"""
import http.client
import json
import os
import subprocess
import sys
import time
from datetime import datetime, timedelta, timezone

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
for _p in (ROOT, os.path.join(ROOT, "src")):
    if _p not in sys.path:
        sys.path.insert(0, _p)
try:
    sys.stdout.reconfigure(encoding="utf-8")
except Exception:
    pass

from probes.probe_round27_chat_hierarchy import free_port  # noqa: E402

SEED = (
    "localStorage.setItem('xmguest','1');"
    "localStorage.setItem('welcomed','1');"
    "localStorage.setItem('me',JSON.stringify({y:1990,m:5,d:15,h:10,g:'f'}));"
    "localStorage.setItem('visits','2026-12-29');"
)


def today_cn():
    return datetime.now(timezone(timedelta(hours=8))).date()


def force_peak_today(payload):
    today = today_cn()
    personal = payload.setdefault("personal", {})
    week = personal.get("week_energy")
    if not isinstance(week, list) or len(week) != 7:
        week = [{"g": "偏印"} for _ in range(7)]
    for i, item in enumerate(week):
        if not isinstance(item, dict):
            item = {"g": "偏印"}
            week[i] = item
        item["d"] = (today + timedelta(days=i)).isoformat()
        item["s"] = 88 if i == 0 else 40 + i
    personal["week_energy"] = week
    return payload


def main() -> int:
    try:
        from playwright.sync_api import sync_playwright
    except ImportError:
        print("probe_round114_passive_toast_scope SKIP-ENV: playwright 未安装")
        return 2
    app_port = next((p for p in range(9480, 9515) if free_port(p)), None)
    if app_port is None:
        print("probe_round114_passive_toast_scope SKIP-ENV: 无空闲端口")
        return 2
    env = dict(os.environ)
    env["PYTHONPATH"] = os.pathsep.join([ROOT, os.path.join(ROOT, "src")])
    env["PYTHONIOENCODING"] = "utf-8"
    env["BOOKS_LLM_DISABLE"] = "1"
    srv = subprocess.Popen(
        [sys.executable, "-m", "uvicorn", "web.app:app",
         "--host", "127.0.0.1", "--port", str(app_port),
         "--log-level", "warning"],
        cwd=ROOT, env=env, stdout=subprocess.DEVNULL,
        stderr=subprocess.STDOUT)
    failures: list[str] = []
    try:
        deadline = time.time() + 90
        while time.time() < deadline:
            try:
                c = http.client.HTTPConnection("127.0.0.1", app_port, timeout=3)
                c.request("GET", "/api/health")
                if c.getresponse().status == 200:
                    break
            except Exception:
                time.sleep(0.5)
        else:
            print("probe_round114_passive_toast_scope SKIP-ENV: 服务未就绪")
            return 2
        base = f"http://127.0.0.1:{app_port}"

        with sync_playwright() as pw:
            browser = pw.chromium.launch()

            def install_delayed_peak(page):
                def handle(route):
                    if route.request.method == "POST" and "/api/daily" in route.request.url:
                        time.sleep(1.15)
                        try:
                            resp = route.fetch()
                            payload = force_peak_today(resp.json())
                            route.fulfill(response=resp, json=payload)
                        except Exception:
                            route.continue_()
                    else:
                        route.continue_()
                page.route("**/api/daily*", handle)

            for label, start, motion in (
                ("deep-moodweek", "/?view=moodweek", "no-preference"),
                ("deep-moodweek-reduced", "/?view=moodweek", "reduce"),
            ):
                ctx = browser.new_context(
                    viewport={"width": 390, "height": 760}, service_workers="block",
                    reduced_motion=motion, timezone_id="Asia/Shanghai", locale="zh-CN")
                ctx.add_init_script(SEED)
                page = ctx.new_page()
                errors: list[str] = []
                page.on("pageerror", lambda e: errors.append(str(e)))
                install_delayed_peak(page)
                page.goto(base + start, wait_until="domcontentloaded")
                page.wait_for_selector("#view-moodweek.active", timeout=10000)
                page.wait_for_timeout(2450)
                d = page.evaluate(r"""() => {
                  const q=s=>document.querySelector(s), R=e=>{if(!e)return null;const r=e.getBoundingClientRect();return {y:r.y,b:r.bottom,vis:e.checkVisibility()}};
                  const toasts=[...document.querySelectorAll('.toast-item')].map(t=>({text:t.innerText,cls:t.className,...R(t)}));
                  return {view:document.body.dataset.view,toasts,pending:window.__esPeakPending||null,
                    share:R(q('#moodWeekShare')),ox:document.documentElement.scrollWidth-innerWidth};
                }""")
                print(label, json.dumps(d, ensure_ascii=False))
                if errors:
                    failures.append(f"{label} JS错误：{errors[:2]}")
                if d["ox"] > 0:
                    failures.append(f"{label} 横向溢出 {d['ox']}")
                peak = [t for t in d["toasts"] if "电最足" in t["text"]]
                if peak:
                    failures.append(f"{label} 叶页迟回仍弹出峰日toast：{peak}")
                if not d["pending"] or "电最足" not in d["pending"].get("msg", ""):
                    failures.append(f"{label} 叶页未挂起峰日提醒：{d['pending']}")
                if peak and d["share"] and peak[0]["b"] > d["share"]["y"]:
                    failures.append(f"{label} 峰日toast视觉遮挡生成周记卡：{peak[0]} share={d['share']}")

                page.evaluate("showView('home')")
                page.wait_for_timeout(260)
                home = page.evaluate(r"""() => [...document.querySelectorAll('.toast-item')].map(t=>({text:t.innerText,cls:t.className,y:t.getBoundingClientRect().y}))""")
                print(label + "-home", json.dumps(home, ensure_ascii=False))
                if not any("电最足" in t["text"] for t in home):
                    failures.append(f"{label} 回首页未补出峰日提醒：{home}")

                page.evaluate("showView('moodweek')")
                page.wait_for_timeout(180)
                leaf = page.evaluate(r"""() => [...document.querySelectorAll('.toast-item')].map(t=>({text:t.innerText,cls:t.className}))""")
                if any("电最足" in t["text"] for t in leaf):
                    failures.append(f"{label} 再进叶页峰日提醒未清除：{leaf}")

                page.evaluate("showToast('探针错误提示', 'error')")
                page.wait_for_timeout(80)
                err_toast = page.evaluate(r"""() => [...document.querySelectorAll('.toast-item')].map(t=>({text:t.innerText,cls:t.className}))""")
                if not any("探针错误提示" in t["text"] and "toast-error" in t["cls"] for t in err_toast):
                    failures.append(f"{label} error toast 被误伤：{err_toast}")
                ctx.close()

            # 首页仍是原提醒场景：慢回后应直接出现。
            ctx = browser.new_context(
                viewport={"width": 390, "height": 760}, service_workers="block",
                timezone_id="Asia/Shanghai", locale="zh-CN")
            ctx.add_init_script(SEED)
            page = ctx.new_page()
            errors = []
            page.on("pageerror", lambda e: errors.append(str(e)))
            install_delayed_peak(page)
            page.goto(base + "/", wait_until="domcontentloaded")
            page.wait_for_selector("#homeMain", timeout=10000)
            page.wait_for_timeout(2450)
            home_first = page.evaluate(r"""() => [...document.querySelectorAll('.toast-item')].map(t=>({text:t.innerText,cls:t.className,y:t.getBoundingClientRect().y}))""")
            print("home-first", json.dumps(home_first, ensure_ascii=False))
            if errors:
                failures.append(f"home-first JS错误：{errors[:2]}")
            if not any("电最足" in t["text"] for t in home_first):
                failures.append(f"home-first 首页峰日提醒未出现：{home_first}")
            ctx.close()
            browser.close()
    finally:
        srv.terminate()
        try:
            srv.wait(timeout=8)
        except subprocess.TimeoutExpired:
            srv.kill()
    if failures:
        print("probe_round114_passive_toast_scope FAIL:")
        for f in failures:
            print(" -", f)
        return 1
    print("probe_round114_passive_toast_scope PASS: 叶页不弹/挂起回首页/切页清理/error不误伤")
    return 0


if __name__ == "__main__":
    sys.exit(main())
