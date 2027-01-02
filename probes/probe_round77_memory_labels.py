#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""probe_round77_memory_labels.py — 第七十七轮账号足迹用户可读标签回归。

判据：
1. 「来过的足迹」展开后不显示 rlast:<view> 内部键/拼音 ID。
2. 已知功能全部显示中文功能名；未知键只显示「其他功能」。
3. ?view=account 深链直达也能渲染「小满记得的」（R77 初始化顺序修复）。
4. 窄屏/深色下键盘展开明细可用，无横向溢出。

退出码：0 全绿；1 有回归；2 环境不可用。
"""
from __future__ import annotations

import datetime as dt
import http.client
import json
import os
import re
import subprocess
import sys
import time

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
for _p in (ROOT, os.path.join(ROOT, "src")):
    if _p not in sys.path:
        sys.path.insert(0, _p)
try:
    sys.stdout.reconfigure(encoding="utf-8")
except Exception:
    pass

from probes.probe_round27_chat_hierarchy import free_port, rich_seed  # noqa: E402

RLAST_KEYS = [
    "daily", "home", "account", "bazi", "taohua", "tarot", "liuyao",
    "hehun", "huangli", "qiming", "xingzuo", "xzm", "dream", "renge",
    "oracle", "mochi", "qian", "ansb", "muyu", "unknown",
]
EXPECTED = {
    "daily": "今日签", "home": "首页", "account": "账号",
    "bazi": "八字排盘", "taohua": "桃花运", "tarot": "塔罗占卜",
    "liuyao": "六爻占卜", "hehun": "八字合婚", "huangli": "黄历",
    "qiming": "五行起名", "xingzuo": "星座日运", "xzm": "星座速配",
    "dream": "解梦", "renge": "五行人格", "oracle": "替你决定",
    "mochi": "默契挑战", "qian": "每日一签", "ansb": "答案之书",
    "muyu": "敲敲木鱼", "unknown": "其他功能",
}


def seed_rlast() -> str:
    today = dt.date.today().isoformat()
    lines = [rich_seed(with_event=False)]
    for key in RLAST_KEYS:
        lines.append(
            "localStorage.setItem('rlast:" + key + "'," +
            json.dumps(today) + ");")
    return "\n".join(lines)


def main() -> int:
    try:
        from playwright.sync_api import sync_playwright
    except ImportError:
        print("probe_round77_memory_labels SKIP-ENV: playwright 未安装")
        return 2
    app_port = next((p for p in range(9280, 9315) if free_port(p)), None)
    if app_port is None:
        print("probe_round77_memory_labels SKIP-ENV: 无空闲端口")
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
            print("probe_round77_memory_labels SKIP-ENV: 服务未就绪")
            return 2
        base = f"http://127.0.0.1:{app_port}"
        seed = seed_rlast()
        with sync_playwright() as pw:
            browser = pw.chromium.launch()

            # 常规路径：首页 → 底部「我的」→ 展开足迹。中文标签必须全覆盖。
            ctx = browser.new_context(viewport={"width": 390, "height": 844})
            ctx.add_init_script(seed)
            page = ctx.new_page()
            errors: list[str] = []
            page.on("pageerror", lambda e: errors.append(str(e)))
            page.goto(base + "/", wait_until="domcontentloaded")
            page.wait_for_timeout(1400)
            page.evaluate("() => document.querySelector('[data-bnav=\"account\"]').click()")
            page.wait_for_timeout(350)
            row = page.locator(".mem-row.has").filter(has_text="来过的足迹").first
            if row.count() == 0:
                failures.append("常规路径找不到来过的足迹行")
            else:
                row.click()
                page.wait_for_timeout(150)
                detail = page.locator('.mem-detail[data-memd="trk"]').inner_text()
                print("detail:", detail.replace("\n", " | "))
                for key, label in EXPECTED.items():
                    if f"上次看{label}：" not in detail:
                        failures.append(f"足迹缺少中文标签 {key}->{label}：{detail}")
                for raw in RLAST_KEYS[:-1]:
                    if f"上次看{raw}：" in detail:
                        failures.append(f"足迹仍漏内部键 {raw}：{detail}")
                if "rlast" in detail or re.search(r"[A-Za-z]", detail):
                    failures.append("足迹明细仍含英文字母/内部键：" + detail)
                if detail.count("上次看其他功能：") != 1:
                    failures.append("未知键 fallback 不是唯一的一条其他功能：" + detail)
            if errors:
                failures.append("常规路径 JS 错误：" + " | ".join(errors[:2]))
            ctx.close()

            # 深链直达：初始化顺序修复后，不等用户再点一次也应渲染六组记忆。
            ctx = browser.new_context(viewport={"width": 390, "height": 844})
            ctx.add_init_script(seed)
            page = ctx.new_page()
            errors = []
            page.on("pageerror", lambda e: errors.append(str(e)))
            page.goto(base + "/?view=account", wait_until="domcontentloaded")
            page.wait_for_timeout(1200)
            deep = page.evaluate("""() => ({
              rows:document.querySelectorAll('.mem-row').length,
              memLen:(document.getElementById('memBody')?.innerText||'').length,
              active:document.getElementById('view-account')?.classList.contains('active')||false,
              text:(document.getElementById('memBody')?.innerText||'')
            })""")
            print("deep:", deep)
            if not deep["active"] or deep["rows"] != 6 or deep["memLen"] < 20 or "来过的足迹" not in deep["text"]:
                failures.append(f"?view=account 深链记忆清单仍空白：{deep}")
            if errors:
                failures.append("深链路径 JS 错误：" + " | ".join(errors[:2]))
            ctx.close()

            # 窄屏深色键盘路径：焦点 + Enter 展开，明细不产生横向溢出。
            ctx = browser.new_context(viewport={"width": 320, "height": 568})
            ctx.add_init_script(seed + "\nlocalStorage.setItem('uiTheme','dark');")
            page = ctx.new_page()
            errors = []
            page.on("pageerror", lambda e: errors.append(str(e)))
            page.goto(base + "/", wait_until="domcontentloaded")
            page.wait_for_timeout(1400)
            page.evaluate("() => document.querySelector('[data-bnav=\"account\"]').click()")
            page.wait_for_timeout(350)
            row = page.locator(".mem-row.has").filter(has_text="来过的足迹").first
            if row.count() == 0:
                failures.append("窄屏深色找不到来过的足迹行")
            else:
                row.focus()
                page.keyboard.press("Enter")
                page.wait_for_timeout(150)
                st = page.evaluate("""() => ({
                  expanded:document.querySelector('.mem-row[data-memgroup="trk"]')?.getAttribute('aria-expanded'),
                  detailHidden:document.querySelector('.mem-detail[data-memd="trk"]')?.hidden,
                  ox:document.documentElement.scrollWidth-document.documentElement.clientWidth,
                  theme:document.documentElement.dataset.theme||'',
                  detail:(document.querySelector('.mem-detail[data-memd="trk"]')?.innerText||'')
                })""")
                print("narrow-dark:", st)
                if st["expanded"] != "true" or st["detailHidden"] is not False:
                    failures.append(f"窄屏深色键盘展开失败：{st}")
                if st["ox"] > 0 or st["theme"] != "dark":
                    failures.append(f"窄屏深色横向溢出/主题异常：{st}")
                if "上次看六爻占卜：" not in st["detail"] or re.search(r"[A-Za-z]", st["detail"]):
                    failures.append(f"窄屏深色明细仍非全中文：{st}")
            if errors:
                failures.append("窄屏深色 JS 错误：" + " | ".join(errors[:2]))
            ctx.close()
            browser.close()
    finally:
        try:
            srv.terminate()
            srv.wait(timeout=5)
        except Exception:
            try:
                srv.kill()
            except Exception:
                pass
    if failures:
        print("probe_round77_memory_labels FAIL")
        for f in failures:
            print(" -", f)
        return 1
    print("probe_round77_memory_labels PASS labels/deep-link/keyboard/narrow-dark")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
