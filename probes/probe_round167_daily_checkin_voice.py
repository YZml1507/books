#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""probe_round167_daily_checkin_voice.py — 日签/打卡/咒语语气系统闸。

判据：
1. copy_bank daily 四档各 12 条、yi/ji 各 16 条且唯一；checkin.feedback
   与前端 CHECKIN_FEEDBACK 键/序/逐字完全镜像。
2. 高频文案不再回潮到过期网梗、虚构承诺或预设生活：小确幸/撸猫/冲鸭/
   薅羊毛/财神站你这边/上岸稳了/有人偷偷想你/好运充值成功/限量版等。
3. daily_cache cv 读写至少为 10（后续文案代际可继续抬高）；当日 API summary 使用新池且与首页同文。
4. 390 浅色/320 深色首页：日签 summary、今日咒语、真实点击后的打卡回执
   都来自新池，且无横向溢出/JS 错误。

退出码：0 全绿；1 有回归；2 环境不可用。
"""
from __future__ import annotations

import hashlib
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
    "小确幸", "撸个猫", "奶茶", "心巴", "冲鸭", "开挂", "隐藏款",
    "吃瓜吃到撑", "小板凳", "摸鱼许可证", "偷懒无罪", "摸鱼搭子",
    "好运本运", "横着走", "财神今天站你这边", "被钱眷顾", "薅",
    "偏财正财", "糖度超标", "蜜桃味", "偷偷想你", "甜系 buff",
    "上岸稳了", "事事顺遂", "一路绿灯", "保佑", "好运充值成功",
    "限量版", "浓度拉满", "双向奔赴", "成功率翻倍", "运势爆棚",
    "主角光环", "先吃糖", "过程即是奖励", "细节手感", "放过自己",
    "一条好汉", "防御型选手", "buffer", "后台默默加载",
    "明天再来挑一个", "连签路上", "好运搭子", "明天的小满",
    "攒着好运", "明天再抽", "签筒一直在",
)
EXPECTED_DAILY = "适合记账或补一条记录，心里更有数"
EXPECTED_FEEDBACK = "想求财就先看清账，今天适合做点实在整理"
EXPECTED_MANTRA = "先把今天过好"


def free_port(p: int) -> bool:
    with socket.socket() as s:
        return s.connect_ex(("127.0.0.1", p)) != 0


def pick(seq, *salt):
    return seq[int(hashlib.sha1(
        "|".join(str(s) for s in salt).encode()).hexdigest()[:8], 16) % len(seq)]


def js_array_at(src: str, key: str) -> list[str]:
    m = re.search(r"^  '" + re.escape(key) + r"': \[(.*)\],?$",
                  src, re.M)
    if not m:
        return []
    return [x.replace("\\'", "'") for x in
            re.findall(r"'((?:[^'\\]|\\.)*)'", m.group(1))]


def static_checks() -> tuple[list[str], dict, list[str]]:
    failures: list[str] = []
    cb = json.load(open(os.path.join(ROOT, "src/guji/copy_bank.json"), encoding="utf-8"))
    app = open(os.path.join(ROOT, "web/static/app.js"), encoding="utf-8").read()
    svc = open(os.path.join(ROOT, "web/services.py"), encoding="utf-8").read()

    levels = (cb.get("daily") or {}).get("levels") or {}
    for key in ("吉", "平", "小吉", "凶"):
        arr = levels.get(key) or []
        if len(arr) != 12 or len(set(arr)) != 12:
            failures.append(f"daily.levels.{key} 长度/唯一性回归：{len(arr)}/{len(set(arr))}")
    for key in ("yi", "ji"):
        arr = (cb.get("daily") or {}).get(key) or []
        if len(arr) != 16 or len(set(arr)) != 16:
            failures.append(f"daily.{key} 长度/唯一性回归：{len(arr)}/{len(set(arr))}")
    if EXPECTED_DAILY not in levels.get("平", []):
        failures.append("日签新池代表性行动句缺失")

    fb = (cb.get("checkin") or {}).get("feedback") or {}
    expected_keys = ["开运蛋", "吃瓜运", "摸鱼运", "破水逆运", "暴富签", "甜甜运", "上岸运", "顺顺签", "生日签", "_default"]
    if list(fb.keys()) != expected_keys:
        failures.append("checkin.feedback 键/序漂移：" + ",".join(fb.keys()))
    for key in expected_keys:
        arr = fb.get(key) or []
        want_len = 3 if key == "_default" else 6
        if len(arr) != want_len or len(set(arr)) != want_len:
            failures.append(f"checkin.feedback.{key} 长度/唯一性回归：{len(arr)}/{len(set(arr))}")
        if js_array_at(app, key) != arr:
            failures.append(f"checkin.feedback.{key} 前后端镜像失配")
    if EXPECTED_FEEDBACK not in fb.get("暴富签", []):
        failures.append("打卡新回执代表性句缺失")

    mm = re.search(r"var _MANTRA_POOL = \[\n(.*?)\n\];", app, re.S)
    mantra = [x.replace("\\'", "'") for x in
              re.findall(r"'((?:[^'\\]|\\.)*)'", mm.group(1))] if mm else []
    if len(mantra) != 36 or len(set(mantra)) != 36:
        failures.append(f"_MANTRA_POOL 长度/唯一性回归：{len(mantra)}/{len(set(mantra))}")
    if EXPECTED_MANTRA not in mantra:
        failures.append("今日咒语新池代表性句缺失")
    cm = re.search(r"var closers = \[(.*?)\];", app, re.S)
    closers = [x.replace("\\'", "'") for x in
               re.findall(r"'((?:[^'\\]|\\.)*)'", cm.group(1))] if cm else []
    if len(closers) != 7 or len(set(closers)) != 7:
        failures.append(f"打卡收口池长度/唯一性回归：{len(closers)}/{len(set(closers))}")

    joined = "\n".join(
        [x for arr in levels.values() for x in arr] +
        list((cb.get("daily") or {}).get("yi") or []) +
        list((cb.get("daily") or {}).get("ji") or []) +
        [x for arr in fb.values() for x in arr] + mantra + closers)
    for bad in BANNED:
        if bad in joined:
            failures.append("高频日签/打卡/咒语旧语气回潮：" + bad)
    _cv_write = re.search(r'"cv": (\d+)', svc)
    _cv_read = re.search(r'if _c\.get\("cv"\) == (\d+)', svc)
    if not (_cv_write and _cv_read and int(_cv_write.group(1)) >= 10
            and int(_cv_read.group(1)) >= 10):
        failures.append("daily_cache cv 未保持至少 10")
    return failures, cb, mantra


SEED_BASE = (
    "localStorage.setItem('xmguest','1');"
    "localStorage.setItem('welcomed','1');"
    "(function(){var d=new Date(),iso=d.getFullYear()+'-'+String(d.getMonth()+1).padStart(2,'0')+'-'+String(d.getDate()).padStart(2,'0');"
    "localStorage.setItem('dailyRevealed:'+iso,'1');})();"
)


def main() -> int:
    failures, cb, mantra = static_checks()
    if failures:
        print("probe_round167_daily_checkin_voice FAIL(static)")
        for f in failures:
            print("-", f)
        return 1
    try:
        from playwright.sync_api import sync_playwright
    except ImportError:
        print("probe_round167_daily_checkin_voice SKIP-ENV: playwright 未安装")
        return 2
    port = next((p for p in range(9676, 9712) if free_port(p)), None)
    if port is None:
        print("probe_round167_daily_checkin_voice SKIP-ENV: 无空闲端口")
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
            print("probe_round167_daily_checkin_voice SKIP-ENV: 服务未就绪")
            return 2

        today = datetime.now(ZoneInfo("Asia/Shanghai")).date().isoformat()
        with urllib.request.urlopen(
                f"http://127.0.0.1:{port}/api/daily?date={today}", timeout=15) as r:
            dj = json.loads(r.read().decode("utf-8"))
        print("api-daily", {"date": today, "cv": dj.get("cv"), "level": dj.get("level"), "summary": dj.get("summary")})
        if not isinstance(dj.get("cv"), int) or dj.get("cv") < 10:
            failures.append("/api/daily cv 未保持至少 10")
        mood = pick((cb["daily"]["levels"] or {}).get(dj.get("level") or "平") or [], today, "sum")
        if mood and mood not in (dj.get("summary") or ""):
            failures.append(f"/api/daily summary 未使用新池：{mood} :: {dj.get('summary')}")
        for bad in BANNED:
            if bad in json.dumps(dj, ensure_ascii=False):
                failures.append("/api/daily 旧语气回潮：" + bad)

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
                        "() => (document.getElementById('dailySummary')?.textContent || '').length > 20",
                        timeout=15000)
                    # R209：咒语默认收纳；本探针测用户展开后的文案链路。
                    page.evaluate("() => { const d=document.getElementById('dailyExtras'); if (d) d.open=true; }")
                    page.wait_for_selector("#dailyMantra", timeout=15000)
                    page.wait_for_timeout(400)
                    got = page.evaluate("""async () => {
                      renderCheckin(todayIso());
                      const btn = document.querySelector('#dailyCheckin .checkin-opt.ck-back') ||
                        document.querySelector('#dailyCheckin .checkin-opt');
                      if (btn) btn.click();
                      await new Promise(r => setTimeout(r, 360));
                      return {
                        summary:(document.getElementById('dailySummary')||{}).textContent||'',
                        mantra:(document.getElementById('dailyMantra')||{}).innerText||'',
                        mantraData:(document.getElementById('dailyMantra')||{dataset:{}}).dataset.m||'',
                        fx:(document.getElementById('checkinFx')||{}).innerText||'',
                        ox:document.documentElement.scrollWidth-document.documentElement.clientWidth
                      };
                    }""")
                    print(label + "-home-checkin", got)
                    if (dj.get("summary") or "") not in got["summary"]:
                        failures.append(f"{label} 日签 summary 未与 API 同文：{got}")
                    if got["mantraData"] not in mantra or "今日咒语" not in got["mantra"]:
                        failures.append(f"{label} 今日咒语未来自新池：{got}")
                    if not any(x and x in got["fx"] for arr in cb["checkin"]["feedback"].values() for x in arr):
                        failures.append(f"{label} 打卡回执未来自新池：{got}")
                    visible = got["summary"] + "\n" + got["mantra"] + "\n" + got["fx"]
                    for bad in BANNED:
                        if bad in visible:
                            failures.append(f"{label} 首页可见旧语气回潮：{bad}")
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
        print("probe_round167_daily_checkin_voice FAIL")
        for f in failures:
            print("-", f)
        return 1
    print("probe_round167_daily_checkin_voice PASS: 日签/打卡/咒语高频语气达标")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
