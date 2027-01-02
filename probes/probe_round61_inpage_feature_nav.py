#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""probe_round61_inpage_feature_nav.py — 第六十一轮复合页页内功能导航回归。

判据：
1. oracle/xingzuo 首屏都有明确「本页玩法」目录，文字说出隐藏功能，不用系统 emoji。
2. 目录按钮 44px 级触达、深浅色可见、320px 不横向溢出；xingzuo 三个短标签同排可见。
3. 点击 oracle「灵魂原型小测」能直达独立卡并移动焦点；点击 xingzuo「本命盘/速配」先展开 details 再直达 summary。
4. 内容仍在同一页，不改 tabs/算法；页面无 JS 错误。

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
        print("probe_round61_inpage_feature_nav SKIP-ENV: playwright 未安装")
        return 2
    app_port = next((p for p in range(8876, 8905) if free_port(p)), None)
    if app_port is None:
        print("probe_round61_inpage_feature_nav SKIP-ENV: 无空闲端口")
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
            print("probe_round61_inpage_feature_nav SKIP-ENV: 服务未就绪")
            return 2
        base = f"http://127.0.0.1:{app_port}"

        audit_js = r"""(view) => {
          const root=document.getElementById('view-'+view);
          const nav=root.querySelector('.page-toc');
          const R=e=>{const x=e.getBoundingClientRect();return{x:x.x,y:x.y,w:x.width,h:x.height,bottom:x.bottom}};
          return {
            overflow:document.documentElement.scrollWidth-document.documentElement.clientWidth,
            vh:innerHeight,
            label:nav.querySelector('.page-toc-label')?.textContent.trim(),
            nav:{...R(nav),bg:getComputedStyle(nav).backgroundColor,border:getComputedStyle(nav).borderTopWidth},
            chips:[...nav.querySelectorAll('.page-toc-chip')].map(e=>({...R(e),text:e.innerText.trim(),vis:e.checkVisibility(),icons:e.querySelectorAll('svg').length,minH:getComputedStyle(e).minHeight}))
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

                page.goto(base + "/?view=oracle", wait_until="domcontentloaded")
                page.wait_for_timeout(1300)
                d = page.evaluate(audit_js, "oracle")
                if d["overflow"] > 0:
                    failures.append(f"{label} oracle 横向溢出 {d['overflow']}")
                if d["label"] != "这页有两种玩法":
                    failures.append(f"{label} oracle 目录标签缺失：{d['label']}")
                texts = [c["text"] for c in d["chips"] if c["vis"]]
                if texts != ["掷筊问事", "灵魂原型小测"]:
                    failures.append(f"{label} oracle 目录项回归：{texts}")
                if len(d["chips"]) != 2 or any((not c["vis"]) or c["h"] < 44 or c["icons"] < 1 for c in d["chips"]):
                    failures.append(f"{label} oracle 目录触达/可见性回归：{d['chips']}")
                if d["chips"] and d["chips"][-1]["bottom"] > d["vh"]:
                    failures.append(f"{label} oracle 目录不在首屏：{d['chips']}")
                page.evaluate("document.querySelector('#view-oracle [data-toc-target=sqCard]').click()")
                page.wait_for_timeout(700)
                jump = page.evaluate("({y:scrollY,sqY:document.getElementById('sqCard').getBoundingClientRect().y,active:document.activeElement.id||document.activeElement.tagName,vis:document.getElementById('sqCard').checkVisibility()})")
                if not jump["vis"] or jump["active"] != "sqCard" or jump["sqY"] > 260:
                    failures.append(f"{label} oracle 灵魂原型直达失败：{jump}")

                page.goto(base + "/?view=xingzuo", wait_until="domcontentloaded")
                page.wait_for_timeout(1300)
                d = page.evaluate(audit_js, "xingzuo")
                if d["overflow"] > 0:
                    failures.append(f"{label} xingzuo 横向溢出 {d['overflow']}")
                if d["label"] != "这页有三种玩法":
                    failures.append(f"{label} xingzuo 目录标签缺失：{d['label']}")
                texts = [c["text"] for c in d["chips"] if c["vis"]]
                if texts != ["今日运势", "本命盘", "星座速配"]:
                    failures.append(f"{label} xingzuo 目录项回归：{texts}")
                if len(d["chips"]) != 3 or any((not c["vis"]) or c["h"] < 44 or c["icons"] < 1 for c in d["chips"]):
                    failures.append(f"{label} xingzuo 目录触达/可见性回归：{d['chips']}")
                ys = {round(c["y"]) for c in d["chips"]}
                if len(ys) != 1:
                    failures.append(f"{label} xingzuo 三个短标签未同排：{d['chips']}")
                page.evaluate("document.querySelector('#view-xingzuo [data-toc-target=birthDrawer]').click()")
                page.wait_for_timeout(700)
                jump = page.evaluate("({y:scrollY,max:document.documentElement.scrollHeight-innerHeight,bdY:document.getElementById('birthDrawer').getBoundingClientRect().y,open:document.getElementById('birthDrawer').open,active:document.activeElement.tagName,vis:document.getElementById('birthDrawer').checkVisibility()})")
                # 目标靠近文档末尾时浏览器无法把它顶到 y≈0（滚动量受页面
                # 总高限制）；已到最大滚动且目标完整在首屏上部也算直达成功。
                _bdOK = jump["bdY"] <= 20 or (jump["y"] >= jump["max"] - 2 and jump["bdY"] < 140)
                if not jump["open"] or not jump["vis"] or jump["active"] != "SUMMARY" or not _bdOK:
                    failures.append(f"{label} xingzuo 本命盘直达失败：{jump}")
                page.goto(base + "/?view=xingzuo", wait_until="domcontentloaded")
                page.wait_for_timeout(900)
                page.focus("#view-xingzuo [data-toc-target=xzMatchDrawer]")
                page.keyboard.press("Enter")
                page.wait_for_timeout(700)
                jump = page.evaluate("({open:document.getElementById('xzMatchDrawer').open,active:document.activeElement.tagName,vis:document.getElementById('xzMatchDrawer').checkVisibility()})")
                if not jump["open"] or not jump["vis"] or jump["active"] != "SUMMARY":
                    failures.append(f"{label} xingzuo 速配键盘直达失败：{jump}")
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
        print("probe_round61_inpage_feature_nav FAIL")
        for f in failures:
            print(" -", f)
        return 1
    print("probe_round61_inpage_feature_nav PASS desktop/mobile/narrow/dark")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
