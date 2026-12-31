#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""probe_round76_account_layout.py — 第七十六轮账号页首屏行动/嵌套层次回归。

判据：
1. 「我的」账号页不再套第二圈卡片，也不重复首登迎宾熊。
2. 320×568 默认登录模式的「登录」主按钮与口令提示完整落在底部导航前。
3. 注册模式字段顺序、生辰/性别展示和键盘 tab 行为不变，且密度不回退。
4. 首登登录墙仍保留迎宾门面、游客入口和完整主按钮，不被账号页规则误伤。

退出码：0 全绿；1 有回归；2 环境不可用。
"""
from __future__ import annotations

import http.client
import os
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

from probes.probe_round27_chat_hierarchy import free_port  # noqa: E402


def main() -> int:
    try:
        from playwright.sync_api import sync_playwright
    except ImportError:
        print("probe_round76_account_layout SKIP-ENV: playwright 未安装")
        return 2
    app_port = next((p for p in range(9240, 9275) if free_port(p)), None)
    if app_port is None:
        print("probe_round76_account_layout SKIP-ENV: 无空闲端口")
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
            print("probe_round76_account_layout SKIP-ENV: 服务未就绪")
            return 2
        base = f"http://127.0.0.1:{app_port}"

        measure_js = r"""() => {
          const q=s=>document.querySelector(s);
          const rr=e=>{if(!e)return null;const r=e.getBoundingClientRect();
            return {x:Math.round(r.x),y:Math.round(r.y),b:Math.round(r.bottom),
              h:Math.round(r.height),w:Math.round(r.width),vis:e.checkVisibility()}};
          const card=q('#accountCard');
          const cs=card?getComputedStyle(card):null;
          return {ox:document.documentElement.scrollWidth-document.documentElement.clientWidth,
            navY:q('.bottom-nav')?Math.round(q('.bottom-nav').getBoundingClientRect().top):0,
            card:rr(card),pad:cs&&cs.paddingLeft,border:cs&&cs.borderTopWidth,bg:cs&&cs.backgroundColor,
            hello:rr(q('.auth-hello')),entry:rr(q('#acctEntry summary')),entryOpen:!!(q('#acctEntry')&&q('#acctEntry').open),
            tabs:rr(q('.acct-tabs')),nick:rr(q('#acctNick')),
            pass:rr(q('#acctPass')),birth:rr(q('#acctBirthBox')),gender:rr(q('#acctGenderBox')),
            go:rr(q('#acctGo')),guest:rr(q('#acctGuest')),tip:rr(q('#acctTip')),
            birthInputs:[...document.querySelectorAll('.acct-birth-row input')].map(e=>({
              ph:e.placeholder,sw:e.scrollWidth,cw:e.clientWidth})),
            theme:document.documentElement.dataset.theme||'aa'};
        }"""

        with sync_playwright() as pw:
            browser = pw.chromium.launch()
            for label, vp, dark in (
                ("desktop", {"width": 1280, "height": 800}, False),
                ("mobile390", {"width": 390, "height": 667}, False),
                ("narrow320", {"width": 320, "height": 568}, False),
                ("narrow320-dark", {"width": 320, "height": 568}, True),
            ):
                seed = ("localStorage.setItem('xmguest','1');"
                        "localStorage.setItem('welcomed','1');")
                if dark:
                    seed += "localStorage.setItem('uiTheme','dark');"
                ctx = browser.new_context(viewport=vp)
                ctx.add_init_script(seed)
                page = ctx.new_page()
                errors: list[str] = []
                page.on("pageerror", lambda e: errors.append(str(e)))
                page.goto(base + "/?view=account", wait_until="domcontentloaded")
                page.wait_for_timeout(1500)
                st = page.evaluate(measure_js)
                if st["hello"] and st["hello"]["vis"]:
                    failures.append(f"{label} 账号页仍重复迎宾门面：{st['hello']}")
                if st["pad"] != "0px" or st["border"] != "0px" or st["bg"] in ("rgb(255, 253, 250)", "rgb(255,255,250)"):
                    failures.append(f"{label} 账号页嵌套卡边界未收掉：{st}")
                if st["ox"] > 0:
                    failures.append(f"{label} 横向溢出：{st['ox']}")
                if dark and st["theme"] != "dark":
                    failures.append(f"{label} 深色主题未应用：{st['theme']}")
                if label.startswith("narrow320"):
                    if not st["go"] or st["go"]["b"] >= st["navY"] or not st["tip"] or st["tip"]["b"] >= st["navY"]:
                        failures.append(f"{label} 登录主行动/口令提示仍被底部导航压住：{st}")
                if not st["go"] or st["go"]["h"] < 44 or not st["nick"] or st["nick"]["h"] < 44 or not st["pass"] or st["pass"]["h"] < 44:
                    failures.append(f"{label} 登录输入/主按钮触控高度回退：{st}")

                # 注册 tab：字段仍按 昵称→口令→生辰→性别→主按钮 出现；窄屏密度不回退。
                page.focus("#acctTabReg")
                page.keyboard.press("Enter")
                page.wait_for_timeout(180)
                rg = page.evaluate(measure_js)
                aria = page.evaluate("() => document.getElementById('acctTabReg').getAttribute('aria-selected')")
                if aria != "true" or not rg["birth"] or not rg["birth"]["vis"] or not rg["gender"] or not rg["gender"]["vis"]:
                    failures.append(f"{label} 注册 tab/字段展示回归：aria={aria} {rg}")
                if rg["birth"] and rg["gender"] and rg["go"]:
                    ordered = rg["nick"]["y"] < rg["pass"]["y"] < rg["birth"]["y"] < rg["gender"]["y"] < rg["go"]["y"]
                    if not ordered:
                        failures.append(f"{label} 注册字段顺序改变：{rg}")
                    if label.startswith("narrow320") and (rg["birth"]["b"] >= rg["navY"] or rg["go"]["b"] > 675):
                        failures.append(f"{label} 注册密度/生辰首屏可读性回退：{rg}")
                    if label == "mobile390" and rg["go"]["b"] >= rg["navY"]:
                        failures.append(f"{label} 注册主按钮仍被底部导航压住：{rg}")
                    clipped = [x for x in rg.get("birthInputs", []) if x["sw"] > x["cw"] + 1]
                    if clipped:
                        failures.append(f"{label} 注册生辰输入占位符裁切：{clipped}")
                if rg["ox"] > 0:
                    failures.append(f"{label} 注册模式横向溢出：{rg['ox']}")
                if errors:
                    failures.append(label + " JS 错误：" + " | ".join(errors[:2]))
                ctx.close()

            # 首登登录墙：迎宾门面、游客入口、主按钮和提示都必须仍在 320×568 内。
            ctx = browser.new_context(viewport={"width": 320, "height": 568})
            ctx.add_init_script("localStorage.removeItem('xmguest');localStorage.removeItem('welcomed');")
            page = ctx.new_page()
            errors = []
            page.on("pageerror", lambda e: errors.append(str(e)))
            page.goto(base + "/", wait_until="domcontentloaded")
            page.wait_for_timeout(1500)
            st = page.evaluate(measure_js)
            wall = page.evaluate("() => ({vis:document.getElementById('authWall').checkVisibility(),hidden:document.getElementById('authWall').hidden})")
            if not wall["vis"] or wall["hidden"]:
                failures.append(f"首登登录墙未展示：{wall}")
            if not st["hello"] or not st["hello"]["vis"]:
                failures.append(f"首登登录墙迎宾门面被误伤：{st['hello']}")
            # R142：首登墙默认只露游客主行动 + 账号 details 入口；
            # 表单在用户主动展开后仍完整落在 320×568 墙内。
            if not st["entry"] or not st["entry"]["vis"] or st["entryOpen"]:
                failures.append(f"首登登录墙账号入口未按渐进披露收起：{st}")
            if not st["guest"] or not st["guest"]["vis"] or st["guest"]["b"] > 350 or not st["entry"] or st["entry"]["b"] > 430:
                failures.append(f"首登登录墙首层行动区回归：{st}")
            if st["go"] and st["go"]["vis"]:
                failures.append(f"首登登录墙默认误露账号提交钮：{st['go']}")
            if st["tip"] and st["tip"]["vis"]:
                failures.append(f"首登登录墙默认误露口令提示：{st['tip']}")
            page.click('#acctEntry summary')
            page.wait_for_timeout(180)
            open_st = page.evaluate(measure_js)
            if not open_st["entryOpen"] or not open_st["go"] or not open_st["go"]["vis"] or not open_st["tip"] or not open_st["tip"]["vis"]:
                failures.append(f"首登登录墙展开后表单不完整：{open_st}")
            elif open_st["tip"]["b"] > 560:
                failures.append(f"首登登录墙展开表单超出 320×568 可视区：{open_st}")
            if st["pad"] == "0px" or st["border"] == "0px":
                failures.append(f"首登登录墙卡片边界被误伤：pad={st['pad']} border={st['border']}")
            if errors:
                failures.append("首登登录墙 JS 错误：" + " | ".join(errors[:2]))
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
        print("probe_round76_account_layout FAIL")
        for f in failures:
            print(" -", f)
        return 1
    print("probe_round76_account_layout PASS account/login/register/authwall desktop mobile narrow dark")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
