#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""probe_round58_deep_icon_cleanup.py — 第五十八轮深层结构图标回归。

判据：
1. toast 本地语义图标保留，但消息首尾装饰性系统 emoji 被统一剥掉。
2. 分区标题、账号组、聊天空态记忆/店况行不再用系统 emoji 当结构图标。
3. 八字小惊喜 .sm-tip / 灵魂名片 .nc-row 深层解释行不靠系统 emoji 做列表符号。
4. 行为链路仍可走：聊天侧栏可开、八字可出盘、旺方位/灵魂名片可展开。

退出码：0 全绿；1 有回归；2 环境不可用。
"""
from __future__ import annotations

import http.client
import os
import socket
import subprocess
import sys
import time
from datetime import date, timedelta

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
for _p in (ROOT, os.path.join(ROOT, "src")):
    if _p not in sys.path:
        sys.path.insert(0, _p)
try:
    sys.stdout.reconfigure(encoding="utf-8")
except Exception:
    pass

TODAY = date.today().isoformat()
YESTERDAY = (date.today() - timedelta(days=1)).isoformat()
OLD = (date.today() - timedelta(days=4)).isoformat()


def free_port(p: int) -> bool:
    with socket.socket() as s:
        return s.connect_ex(("127.0.0.1", p)) != 0


def seed_script(theme: str = "") -> str:
    js = (
        "localStorage.setItem('xmguest','1');"
        "localStorage.setItem('welcomed','1');"
        "localStorage.setItem('me',JSON.stringify({y:1995,m:5,d:20,h:9,g:'女',n:'阿雪'}));"
        f"localStorage.setItem('dailyRevealed:{TODAY}','1');"
        f"localStorage.setItem('chat:topics',JSON.stringify([{{d:'{OLD}',t:'工作'}}]));"
        f"localStorage.setItem('usage:d:{YESTERDAY}','1');"
        f"localStorage.setItem('usage:d:{OLD}','1');"
    )
    if theme:
        js += f"localStorage.setItem('uiTheme','{theme}');"
    return js


def main() -> int:
    try:
        from playwright.sync_api import sync_playwright
    except ImportError:
        print("probe_round58_deep_icon_cleanup SKIP-ENV: playwright 未安装")
        return 2
    app_port = next((p for p in range(8846, 8875) if free_port(p)), None)
    if app_port is None:
        print("probe_round58_deep_icon_cleanup SKIP-ENV: 无空闲端口")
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
            print("probe_round58_deep_icon_cleanup SKIP-ENV: 服务未就绪")
            return 2
        base = f"http://127.0.0.1:{app_port}"

        home_audit = r"""() => {
          const re=/[\u{1F000}-\u{1FAFF}\u{2600}-\u{27BF}]/u;
          const txt=(s)=>[...document.querySelectorAll(s)].map(e=>(e.innerText||e.textContent||'').trim()).filter(Boolean);
          return {
            ia:txt('.ia-label'), acct:txt('.btn-group-lab'),
            iaBad:txt('.ia-label').filter(x=>re.test(x)),
            acctBad:txt('.btn-group-lab').filter(x=>re.test(x)),
            overflow:document.documentElement.scrollWidth-document.documentElement.clientWidth
          };
        }"""

        with sync_playwright() as pw:
            browser = pw.chromium.launch()
            for label, vp, theme in (
                ("desktop1280", {"width": 1280, "height": 800}, ""),
                ("mobile390", {"width": 390, "height": 844}, ""),
                ("narrow320", {"width": 320, "height": 568}, ""),
                ("mobile390-dark", {"width": 390, "height": 844}, "dark"),
            ):
                ctx = browser.new_context(viewport=vp)
                ctx.add_init_script(seed_script(theme))
                page = ctx.new_page()
                errors: list[str] = []
                page.on("pageerror", lambda e: errors.append(str(e)))
                page.goto(base + "/", wait_until="domcontentloaded")
                page.wait_for_timeout(1600)

                data = page.evaluate(home_audit)
                if data["iaBad"] or data["acctBad"]:
                    failures.append(f"{label} 分区/账号标题仍有系统 emoji：{data}")
                if data["overflow"] > 0:
                    failures.append(f"{label} 横向溢出 {data['overflow']}")

                page.evaluate("showToast('🏺 心情罐子测试提示 🌱','ok')")
                page.wait_for_timeout(150)
                toast = page.evaluate(r"""() => {
                  const re=/[\u{1F000}-\u{1FAFF}\u{2600}-\u{27BF}]/u;
                  const m=document.querySelector('.toast-msg');
                  const use=document.querySelector('.toast-icon use');
                  return {text:m?m.innerText:'',emoji:m?re.test(m.innerText):false,
                    icon:use?use.getAttribute('href'):'',visible:!!m};
                }""")
                if (not toast["visible"] or toast["emoji"] or
                        toast["text"] != "心情罐子测试提示" or
                        not toast["icon"].startswith("#i-")):
                    failures.append(f"{label} toast 装饰 emoji 未收口：{toast}")

                opener = ".recent-toggle" if vp["width"] >= 840 else "[data-bnav='chat']"
                page.evaluate(f"document.querySelector({opener!r})?.click()")
                page.wait_for_timeout(500)
                chat = page.evaluate(r"""() => {
                  const re=/[\u{1F000}-\u{1FAFF}\u{2600}-\u{27BF}]/u;
                  const pick=(s)=>{const e=document.querySelector(s);return e?((e.innerText||e.textContent||'').trim()):''};
                  const rows={
                    open:!!document.querySelector('#recentSidebar.open'),
                    memory:pick('.chat-memory-label'), memo:pick('.chat-empty-memo'),
                    week:pick('.chat-empty-week'), shop:pick('.chat-empty-shop'),
                    memline:pick('.chat-empty-memline')
                  };
                  rows.bad=Object.entries(rows).filter(([k,v])=>k!=='open'&&v&&re.test(v.replace(/[✨☀️🌙🎂]/g,''))).map(([k,v])=>k+':'+v);
                  return rows;
                }""")
                if not chat["open"]:
                    failures.append(f"{label} 聊天侧栏未打开：{chat}")
                if chat["bad"]:
                    failures.append(f"{label} 聊天空态结构行仍有系统 emoji：{chat['bad']}")
                if "小满记得你提过" not in chat["memory"] or "小满" not in chat["shop"]:
                    failures.append(f"{label} 聊天空态中文文案被误删：{chat}")
                if errors:
                    failures.append(label + " 页面 JS 错误：" + " | ".join(errors[:3]))
                ctx.close()

            # 八字深层小惊喜：移动端验一条真实出盘链即可，覆盖 .sm-tip 与灵魂名片行。
            ctx = browser.new_context(viewport={"width": 390, "height": 844})
            ctx.add_init_script(seed_script())
            page = ctx.new_page()
            errors = []
            page.on("pageerror", lambda e: errors.append(str(e)))
            page.goto(base + "/?view=bazi", wait_until="domcontentloaded")
            page.wait_for_selector("#submit", timeout=10000)
            page.select_option("#gender", "女")
            page.evaluate("document.getElementById('baziAdvanced').open = true")
            page.fill("#hour", "19")
            page.fill("#question", "最近感情怎么样？")
            page.evaluate("document.querySelector('#submit').click()")
            page.wait_for_selector(".bazi-result-card", timeout=10000)
            page.wait_for_timeout(300)
            page.evaluate("document.querySelector('#saZoneToggle')?.click()")
            page.wait_for_timeout(150)
            page.evaluate("document.querySelector('#shareFortuneDir')?.click()")
            page.wait_for_timeout(350)
            page.evaluate("document.querySelector('#shareNamecard')?.click()")
            page.wait_for_timeout(350)
            deep = page.evaluate(r"""() => {
              const re=/[\u{1F000}-\u{1FAFF}\u{2600}-\u{27BF}]/u;
              const rows=[...document.querySelectorAll('#fdCard .fd-dir,#fdCard .sm-tip,#ncCard .sm-tip,#ncCard .nc-head')]
                .map(e=>({cls:String(e.className),text:(e.innerText||'').trim()}))
                .filter(x=>x.text);
              return {
                fdOpen:!!document.querySelector('#fdCard .fd-card'),
                ncOpen:!!document.querySelector('#ncCard .nc-card'),
                n:rows.length,bad:rows.filter(x=>re.test(x.text)).slice(0,10),
                fdIcon:document.querySelector('#fdCard .fd-dir use')?.getAttribute('href')||'',
                sample:rows.slice(0,5),keys:[...document.querySelectorAll('#ncCard .nc-row strong')].map(e=>e.innerText)
              };
            }""")
            if not deep["fdOpen"] or not deep["ncOpen"] or deep["n"] < 4:
                failures.append(f"八字深层卡未展开完整：{deep}")
            if not deep["fdIcon"].startswith("#i-"):
                failures.append(f"旺方位标题未本地化：{deep['fdIcon']}")
            if deep["bad"]:
                failures.append(f"八字深层解释行仍以系统 emoji 开头：{deep['bad']}")
            for key in ("旺方", "图腾", "晶石"):
                if key not in deep["keys"]:
                    failures.append(f"灵魂名片关键行被误删：{key} {deep['keys']}")
            if errors:
                failures.append("八字页 JS 错误：" + " | ".join(errors[:3]))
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
        print("probe_round58_deep_icon_cleanup FAIL")
        for f in failures:
            print(" -", f)
        return 1
    print("probe_round58_deep_icon_cleanup PASS desktop/mobile/narrow/dark/bazi-deep")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
