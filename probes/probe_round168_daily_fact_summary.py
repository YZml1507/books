#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""probe_round168_daily_fact_summary.py — 日签事实转译层闸。

判据：
1. fortune_summary 不再裸报“有N处小阻力/助力”的内部坐标计数；
   关系形状三池 exact 钉扎，坏关系存在不粉饰。
2. 有关系事实时不再追加五行强元素第三句；五行只在无关系事实时 fallback。
3. daily_cache cv 读写同抬 11；当日 API summary 与游客首页同文。
4. 390 浅色/320 深色：日签短句可读、无旧模板、无横向溢出/JS 错误。

退出码：0 全绿；1 有回归；2 环境不可用。
"""
from __future__ import annotations

import http.client
import json
import os
import re
import socket
import subprocess
import sys
import time
import urllib.request
from datetime import datetime
from zoneinfo import ZoneInfo

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
try:
    sys.stdout.reconfigure(encoding="utf-8")
except Exception:
    pass

BANNED = (
    "处小阻力", "处助力", "稳一点就好", "适合把事情往前推",
    "火气比较足", "五行平和，无大冲大合", "平平稳稳就是福",
)
SEED_BASE = (
    "localStorage.setItem('xmguest','1');"
    "localStorage.setItem('welcomed','1');"
    "(function(){var d=new Date(),iso=d.getFullYear()+'-'+String(d.getMonth()+1).padStart(2,'0')+'-'+String(d.getDate()).padStart(2,'0');"
    "localStorage.setItem('dailyRevealed:'+iso,'1');})();"
)


def free_port(p: int) -> bool:
    with socket.socket() as s:
        return s.connect_ex(("127.0.0.1", p)) != 0


def static_checks() -> list[str]:
    failures: list[str] = []
    sys.path.insert(0, ROOT)
    sys.path.insert(0, os.path.join(ROOT, "src"))
    from web.services import fortune_summary  # noqa: PLC0415

    src = open(os.path.join(ROOT, "web/services.py"), encoding="utf-8").read()
    day = datetime(2027, 1, 1, 12)
    cases = {
        "mixed": ({"relations": [{"type": "相害"}, {"type": "六合"}]},
                  "今天有些事需要放慢，另一些可以照常推进。"),
        "good": ({"relations": [{"type": "六合"}]},
                 "今天有可以借力的地方。"),
        "bad": ({"relations": [{"type": "相刑"}]},
                "今天做事更容易遇到小卡点。"),
        "strong": ({"relations": [], "five_elements": {"strong": ["火"]}},
                   "盘里火气偏旺：反应快，情绪也更容易急。"),
        "flat": ({"relations": [], "five_elements": {"strong": []}},
                 "今天盘面比较平和，按自己的节奏来就好。"),
    }
    for name, (fixture, expected) in cases.items():
        got = fortune_summary(fixture, day)
        print("fixture", name, got)
        if got != expected:
            failures.append(f"fortune_summary.{name} 文案漂移：{got}")
    mixed = fortune_summary({"relations": [{"type": "相害"}, {"type": "六合"}],
                             "five_elements": {"strong": ["火"]}}, day)
    if "火气" in mixed or "；" in mixed:
        failures.append("关系事实后仍追加五行第三层：" + mixed)
    for needle in (
        '_FACT_MIXED_LEAD', '_FACT_GOOD_LEAD', '_FACT_BAD_LEAD',
        '"cv": 11', 'if _c.get("cv") == 11',
    ):
        if needle not in src:
            failures.append("Round168 静态钉缺失：" + needle)
    for bad in BANNED:
        if bad in src:
            failures.append("旧日签事实模板回潮：" + bad)
    return failures


def main() -> int:
    failures = static_checks()
    if failures:
        print("probe_round168_daily_fact_summary FAIL(static)")
        for f in failures:
            print("-", f)
        return 1
    try:
        from playwright.sync_api import sync_playwright
    except ImportError:
        print("probe_round168_daily_fact_summary SKIP-ENV: playwright 未安装")
        return 2
    port = next((p for p in range(9688, 9725) if free_port(p)), None)
    if port is None:
        print("probe_round168_daily_fact_summary SKIP-ENV: 无空闲端口")
        return 2
    env = dict(os.environ)
    env["PYTHONPATH"] = os.pathsep.join([ROOT, os.path.join(ROOT, "src")])
    env["PYTHONIOENCODING"] = "utf-8"
    env["BOOKS_LLM_DISABLE"] = "1"
    env["BOOKS_PAIPAN_HISTORY_DISABLE"] = "1"
    srv = subprocess.Popen(
        [sys.executable, "-m", "uvicorn", "web.app:app", "--host", "127.0.0.1",
         "--port", str(port), "--log-level", "warning"],
        cwd=ROOT, env=env, stdout=subprocess.DEVNULL, stderr=subprocess.STDOUT)
    try:
        deadline = time.time() + 40
        while time.time() < deadline:
            try:
                c = http.client.HTTPConnection("127.0.0.1", port, timeout=2)
                c.request("GET", "/api/health")
                if c.getresponse().status == 200:
                    break
            except Exception:
                time.sleep(0.3)
        else:
            print("probe_round168_daily_fact_summary SKIP-ENV: 服务未就绪")
            return 2
        today = datetime.now(ZoneInfo("Asia/Shanghai")).date().isoformat()
        with urllib.request.urlopen(
                f"http://127.0.0.1:{port}/api/daily?date={today}", timeout=15) as r:
            dj = json.loads(r.read().decode("utf-8"))
        print("api-daily", {"date": today, "cv": dj.get("cv"), "summary": dj.get("summary")})
        summary = dj.get("summary") or ""
        if dj.get("cv") != 11:
            failures.append("/api/daily cv 未抬 11")
        if re.search(r"有\d+处(小阻力|助力)", summary):
            failures.append("/api/daily 仍裸报内部计数：" + summary)
        for bad in BANNED:
            if bad in summary:
                failures.append("/api/daily 旧模板回潮：" + bad)
        if len(summary) > 90:
            failures.append(f"/api/daily summary 仍过长：{len(summary)} {summary}")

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
                    ctx.add_init_script(SEED_BASE)
                    page = ctx.new_page()
                    errors: list[str] = []
                    page.on("pageerror", lambda e: errors.append(str(e)))
                    page.goto(f"http://127.0.0.1:{port}/", wait_until="domcontentloaded")
                    page.wait_for_selector("#dailySummary", timeout=15000)
                    page.wait_for_function(
                        "() => (document.getElementById('dailySummary')?.textContent || '').length > 15",
                        timeout=15000)
                    page.wait_for_timeout(350)
                    got = page.evaluate("""() => ({
                      summary:(document.getElementById('dailySummary')||{}).textContent||'',
                      ox:document.documentElement.scrollWidth-document.documentElement.clientWidth
                    })""")
                    print(label + "-daily", got)
                    if (dj.get("summary") or "") not in got["summary"]:
                        failures.append(f"{label} 首页 summary 未与 API 同文：{got}")
                    if re.search(r"有\d+处(小阻力|助力)", got["summary"]):
                        failures.append(f"{label} 首页仍裸报内部计数：{got}")
                    for bad in BANNED:
                        if bad in got["summary"]:
                            failures.append(f"{label} 首页旧模板回潮：{bad}")
                    if got["ox"] > 0 or errors:
                        failures.append(f"{label} 首页溢出/JS 错误：{got['ox']} {errors[:1]}")
                    ctx.close()
            finally:
                browser.close()
    finally:
        srv.terminate()
        try:
            srv.wait(timeout=5)
        except subprocess.TimeoutExpired:
            srv.kill()
    if failures:
        print("probe_round168_daily_fact_summary FAIL")
        for f in failures:
            print("-", f)
        return 1
    print("probe_round168_daily_fact_summary PASS: 日签事实转译层达标")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
