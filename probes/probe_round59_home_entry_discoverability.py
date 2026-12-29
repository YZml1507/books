#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""probe_round59_home_entry_discoverability.py — 第五十九轮首页入口显性化回归。

判据：
1. 五个场景 chip 在移动端不再横向藏；窄屏全部可见且容器无横向滚动。
2. 「更多玩法」是明确的本地图标功能展开卡，不再像透明说明文字。
3. DOM/视觉渐进披露顺序为常用 5 入口 → 开关 → 次级 14 入口；展开后开关留在内容前面。
4. 键盘可开可收，aria 状态与文案同步，深浅色/窄屏无横向溢出。

退出码：0 全绿；1 有回归；2 环境不可用。
"""
from __future__ import annotations

import http.client
import os
import socket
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

EXPECTED_VISIBLE = ["renge", "tarot", "bazi", "huangli", "chat"]
EXPECTED_HIDDEN = ["taohua", "hehun", "xingzuo", "dream", "moodweek", "mantra", "qiming",
                   "liuyao", "account", "oracle", "mochi", "qian",
                   "ansb", "muyu"]


def free_port(p: int) -> bool:
    with socket.socket() as s:
        return s.connect_ex(("127.0.0.1", p)) != 0


def seed_script(theme: str = "") -> str:
    js = (
        "localStorage.setItem('xmguest','1');"
        "localStorage.setItem('welcomed','1');"
        "localStorage.setItem('me',JSON.stringify({y:1995,m:5,d:20,h:9,g:'女',n:'阿雪'}));"
    )
    if theme:
        js += f"localStorage.setItem('uiTheme','{theme}');"
    return js


def main() -> int:
    try:
        from playwright.sync_api import sync_playwright
    except ImportError:
        print("probe_round59_home_entry_discoverability SKIP-ENV: playwright 未安装")
        return 2
    app_port = next((p for p in range(8876, 8905) if free_port(p)), None)
    if app_port is None:
        print("probe_round59_home_entry_discoverability SKIP-ENV: 无空闲端口")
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
            print("probe_round59_home_entry_discoverability SKIP-ENV: 服务未就绪")
            return 2
        base = f"http://127.0.0.1:{app_port}"

        audit_js = r"""() => {
          const rect=e=>{const x=e.getBoundingClientRect();return{x:x.x,y:x.y,docY:x.y+scrollY,w:x.width,h:x.height,right:x.right,bottom:x.bottom}};
          const bar=document.querySelector('.scene-bar');
          const chips=[...document.querySelectorAll('.scene-chip')].map(e=>({
            scene:e.dataset.scene,aria:e.getAttribute('aria-label')||'',vis:e.checkVisibility(),
            subVis:e.querySelector('i')?.checkVisibility()||false,...rect(e)}));
          const cards=[...document.querySelectorAll('#funcGrid > .func-card')].map(e=>({v:e.dataset.view,vis:e.checkVisibility(),...rect(e)}));
          const btn=document.getElementById('funcMoreBtn');
          const cs=getComputedStyle(btn);
          const kids=[...document.querySelector('#funcGrid').children].map(e=>e.id==='funcMoreBtn'?'BUTTON':(e.dataset.view||e.className));
          return {
            vw:innerWidth,overflow:document.documentElement.scrollWidth-document.documentElement.clientWidth,
            bar:{scrollW:bar.scrollWidth,clientW:bar.clientWidth,overflowX:getComputedStyle(bar).overflowX,...rect(bar)},chips,
            visibleOrder:cards.filter(x=>x.vis).map(x=>x.v),allOrder:cards.map(x=>x.v),kids,
            btn:{text:btn.innerText,aria:btn.getAttribute('aria-label'),expanded:btn.getAttribute('aria-expanded'),
              bg:cs.backgroundColor,borderStyle:cs.borderStyle,borderColor:cs.borderColor,boxShadow:cs.boxShadow,
              icon:btn.querySelector('.fmb-icon use')?.getAttribute('href')||'',chev:btn.querySelector('.fmb-chev use')?.getAttribute('href')||'',...rect(btn)}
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
                data = page.evaluate(audit_js)
                if data["overflow"] > 0:
                    failures.append(f"{label} 横向溢出 {data['overflow']}")
                if data["bar"]["scrollW"] > data["bar"]["clientW"] + 1:
                    failures.append(f"{label} 场景条仍横向藏入口：{data['bar']}")
                if len(data["chips"]) != 5 or any((not c["vis"]) or c["right"] > data["vw"] + 1 or not c["aria"] for c in data["chips"]):
                    failures.append(f"{label} 场景 chip 未全部直出：{data['chips']}")
                if vp["width"] >= 840 and any(not c["subVis"] for c in data["chips"]):
                    failures.append(f"{label} 桌面场景副标题被误藏：{data['chips']}")
                if vp["width"] < 840 and any(c["subVis"] for c in data["chips"]):
                    failures.append(f"{label} 移动场景副标题未紧凑收纳：{data['chips']}")
                if data["visibleOrder"] != EXPECTED_VISIBLE:
                    failures.append(f"{label} 收合态主入口顺序回归：{data['visibleOrder']}")
                # 用完整 DOM 序判开关位置；func-card 顺序由 home.ia 静态闸继续钉。
                pos_btn = data["kids"].index("BUTTON") if "BUTTON" in data["kids"] else -1
                pos_chat = data["kids"].index("chat") if "chat" in data["kids"] else -1
                pos_taohua = data["kids"].index("taohua") if "taohua" in data["kids"] else -1
                if not (pos_chat < pos_btn < pos_taohua):
                    failures.append(f"{label} 开关 DOM 位置不在常用入口与次级入口之间：{data['kids']}")
                btn0 = data["btn"]
                if btn0["icon"] != "#i-grid" or btn0["chev"] != "#i-chevron-right":
                    failures.append(f"{label} 更多玩法本地图标缺失：{btn0}")
                if btn0["borderStyle"] != "solid" or btn0["bg"] in ("rgba(0, 0, 0, 0)", "transparent"):
                    failures.append(f"{label} 更多玩法仍像透明说明文字：{btn0}")
                y0 = btn0["docY"]

                # 键盘打开：原生 button 应有 Enter  activation。
                page.focus("#funcMoreBtn")
                page.keyboard.press("Enter")
                page.wait_for_timeout(250)
                opened = page.evaluate(r"""() => {
                  const rect=e=>{const x=e.getBoundingClientRect();return{x:x.x,y:x.y,docY:x.y+scrollY,w:x.width,h:x.height}};
                  const btn=document.getElementById('funcMoreBtn');
                  const visible=[...document.querySelectorAll('#funcGrid > .func-card')].filter(e=>e.checkVisibility()).map(e=>e.dataset.view);
                  const firstHidden=document.querySelector('.func-card.func-more');
                  return {open:document.getElementById('funcGrid').classList.contains('more-open'),
                    aria:btn.getAttribute('aria-expanded'),label:btn.getAttribute('aria-label'),text:btn.innerText,
                    visible,btn:rect(btn),firstHidden:firstHidden?rect(firstHidden):null,
                    active:document.activeElement&&document.activeElement.id,
                    overflow:document.documentElement.scrollWidth-document.documentElement.clientWidth};
                }""")
                if not opened["open"] or opened["aria"] != "true" or "收起玩法" not in opened["text"]:
                    failures.append(f"{label} 键盘展开状态/文案回归：{opened}")
                if opened["visible"] != EXPECTED_VISIBLE + EXPECTED_HIDDEN:
                    failures.append(f"{label} 展开后 19 入口顺序/完整性回归：{opened['visible']}")
                if abs(opened["btn"]["docY"] - y0) > 2:
                    failures.append(f"{label} 展开后开关被挤移位：{y0}->{opened['btn']['docY']}")
                fh = opened["firstHidden"]
                if fh and not (opened["btn"]["docY"] < fh["docY"] - 1 or
                               (abs(opened["btn"]["docY"] - fh["docY"]) <= 40 and opened["btn"]["x"] < fh["x"])):
                    failures.append(f"{label} 展开内容没有跟在开关后面：{opened}")
                if opened["active"] != "funcMoreBtn":
                    failures.append(f"{label} 键盘展开后焦点丢失：{opened['active']}")
                if opened["overflow"] > 0:
                    failures.append(f"{label} 展开态横向溢出 {opened['overflow']}")

                page.keyboard.press("Enter")
                page.wait_for_timeout(200)
                closed = page.evaluate(r"""() => ({
                  open:document.getElementById('funcGrid').classList.contains('more-open'),
                  aria:document.getElementById('funcMoreBtn').getAttribute('aria-expanded'),
                  text:document.getElementById('funcMoreBtn').innerText,
                  visible:[...document.querySelectorAll('#funcGrid > .func-card')].filter(e=>e.checkVisibility()).map(e=>e.dataset.view),
                  active:document.activeElement&&document.activeElement.id
                })""")
                if closed["open"] or closed["aria"] != "false" or "更多玩法" not in closed["text"] or \
                        closed["visible"] != EXPECTED_VISIBLE or closed["active"] != "funcMoreBtn":
                    failures.append(f"{label} 键盘收起回归：{closed}")
                if errors:
                    failures.append(label + " 页面 JS 错误：" + " | ".join(errors[:3]))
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
        print("probe_round59_home_entry_discoverability FAIL")
        for f in failures:
            print(" -", f)
        return 1
    print("probe_round59_home_entry_discoverability PASS desktop/mobile/narrow/dark")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
