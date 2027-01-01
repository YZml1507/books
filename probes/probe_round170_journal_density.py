#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""probe_round170_journal_density.py — 第一百七十轮手账信息架构闸。

用户可见口径：
  1. 「目标、签册与分享」默认展开压回约一屏：目标只露状态，分享只露当下
     相关动作；未解锁月报/年报不再是禁用死按钮。R171 继续把寒暄/拉新
     社交钮从主界面撤掉，只留明确提醒。
  2. 「今日手账小卡」首层只留心情/贵人/宜忌；卦签、值宫和情绪接应收进
     明确命名的「今日线索」。
  3. 所有原功能仍可到达：目标编辑、解签、签册懒渲染、分享二级、心情周记、
     铺子动态与开运小物不得因重排而失踪。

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

PORT_CANDIDATES = list(range(8960, 8990))
SEED = (
    "localStorage.setItem('xmguest','1');"
    "localStorage.setItem('welcomed','1');"
    "localStorage.setItem('me',JSON.stringify({y:1998,m:7,d:20,h:9,g:'女',lunar:null}));"
    "localStorage.setItem('checkin:goal','5');"
    "(function(){"
    "function iso(d){return d.getFullYear()+'-'+String(d.getMonth()+1).padStart(2,'0')+'-'+String(d.getDate()).padStart(2,'0')}"
    "var t=new Date(),ti=iso(t);"
    "localStorage.setItem('dailyRevealed:'+ti,'1');"
    "localStorage.setItem('mood:'+ti,'1');"
    "for(var i=0;i<8;i++){var d=new Date(t);d.setDate(t.getDate()-i);"
    "localStorage.setItem('checkin:'+iso(d),'攒好运');}"
    "})();"
)


def free_port(p: int) -> bool:
    with socket.socket() as s:
        return s.connect_ex(("127.0.0.1", p)) != 0


def static_checks() -> list[str]:
    failures: list[str] = []
    css = open(os.path.join(ROOT, "web/static/styles.css"), encoding="utf-8").read()
    idx = open(os.path.join(ROOT, "web/static/index.html"), encoding="utf-8").read()
    app = open(os.path.join(ROOT, "web/static/app.js"), encoding="utf-8").read()
    for needle in (
        'id="djTodayMore"', "卦签、值宫和聊聊", 'id="djPersonalMain"',
        'id="djShopBody"', "铺子动态与收集",
    ):
        if needle not in idx:
            failures.append(f"HTML 钉扎缺失：{needle}")
    for needle in (
        "_clueHost170", "_clueHost171", "_ckSharePrimaryHtml",
        "_ckReportNoteHtml", "weeklyLuckyRow", "while (_det)",
        "<span class=\"mood-tools\">", "ck-goal-edit",
    ):
        if needle not in app:
            failures.append(f"app 钉扎缺失：{needle}")
    if 'checkin-share" disabled' in app:
        failures.append("未解锁报告仍渲染禁用分享按钮")
    for needle in (
        ".ck-goal-opts[hidden]{display:none;}", ".ck-dday{order:11;}",
        ".ck-share-more{order:22;}", ".ck-report-note{",
        ".dj-today-more{", ".dj-shop-fold{", ".mood-tools{",
    ):
        if needle not in css:
            failures.append(f"CSS 钉扎缺失：{needle}")
    return failures


def main() -> int:
    failures = static_checks()
    try:
        from playwright.sync_api import sync_playwright
    except ImportError:
        print("probe_round170_journal_density SKIP-ENV: playwright 未安装")
        return 2
    port = next((p for p in PORT_CANDIDATES if free_port(p)), None)
    if port is None:
        print("probe_round170_journal_density SKIP-ENV: 无空闲端口")
        return 2

    env = dict(os.environ)
    env["PYTHONPATH"] = os.pathsep.join([ROOT, os.path.join(ROOT, "src")])
    env["PYTHONIOENCODING"] = "utf-8"
    env["BOOKS_LLM_DISABLE"] = "1"
    env["BOOKS_PAIPAN_HISTORY_DISABLE"] = "1"
    srv = subprocess.Popen(
        [sys.executable, "-m", "uvicorn", "web.app:app",
         "--host", "127.0.0.1", "--port", str(port), "--log-level", "warning"],
        cwd=ROOT, env=env, stdout=subprocess.DEVNULL, stderr=subprocess.STDOUT)
    try:
        deadline = time.time() + 90
        while time.time() < deadline:
            try:
                c = http.client.HTTPConnection("127.0.0.1", port, timeout=3)
                c.request("GET", "/api/health")
                if c.getresponse().status == 200:
                    break
            except Exception:
                time.sleep(0.5)
        else:
            print("probe_round170_journal_density SKIP-ENV: 服务未就绪")
            return 2

        with sync_playwright() as pw:
            browser = pw.chromium.launch()
            for width, height, theme in ((390, 844, None), (320, 568, "dark")):
                ctx = browser.new_context(
                    viewport={"width": width, "height": height},
                    service_workers="block", timezone_id="Asia/Shanghai")
                ctx.add_init_script(
                    ("localStorage.setItem('uiTheme','dark');" if theme else "") + SEED)
                page = ctx.new_page()
                errors: list[str] = []
                page.on("pageerror", lambda e: errors.append(str(e)))
                page.goto(f"http://127.0.0.1:{port}/", wait_until="load")
                page.wait_for_selector("#dailyCheckin .ck-journal", timeout=15000)
                page.wait_for_timeout(1400)
                page.evaluate(
                    "() => {document.querySelector('#dailyCheckin .ck-journal').open=true;"
                    "document.getElementById('dailyJournal').open=true}")
                page.wait_for_timeout(150)
                state = page.evaluate(
                    r"""() => {
                      const vis=e=>!!e&&e.checkVisibility();
                      const ck=document.querySelector('#dailyCheckin .ck-journal');
                      const dj=document.getElementById('dailyJournal');
                      const pos=sel=>{const n=document.querySelector(sel);return n?n.getBoundingClientRect().top+scrollY:null};
                      const ckbt=[...ck.querySelectorAll('button')].filter(vis);
                      const djbt=[...dj.querySelectorAll('button')].filter(vis);
                      return {
                        ckH:ck.scrollHeight,djH:dj.scrollHeight,
                        ckBt:ckbt.map(b=>b.innerText.replace(/\s+/g,' ').trim()),
                        djNonMood:djbt.filter(b=>!b.classList.contains('mood-b')).map(b=>b.id||b.innerText.trim()),
                        signIn:!!document.getElementById('signBlock')?.closest('#djTodayMoreBody'),
                        moodIn:!!document.getElementById('dailyMood')?.closest('#djTodayMoreBody'),
                        xzIn:!!document.getElementById('dailyXingzuo')?.closest('#djTodayMoreBody'),
                        personalMain:!!document.getElementById('dailyPersonal')?.closest('#djPersonalMain'),
                        shopHost:!!document.getElementById('dailyMoon')?.closest('#djShopBody'),
                        wlLucky:!!document.getElementById('weeklyLuckyRow')?.closest('#djLuckyBody'),
                        noDisabled:[...document.querySelectorAll('.ck-share-row button[disabled]')].length,
                        order:{
                          rhythm:pos('.ck-group-rhythm'),journal:pos('.ck-group-journal'),share:pos('.ck-group-share'),
                          dday:pos('.ck-dday'),album:pos('#checkinAlbum'),shareMore:pos('.ck-share-more')
                        },
                        sw:document.documentElement.scrollWidth,iw:innerWidth,
                        themeAttr:document.documentElement.getAttribute('data-theme')
                      };
                    }""")
                print(f"手账默认层 {width}/{theme or 'light'}：{state}")
                if state["ckH"] > 700 or len(state["ckBt"]) > 8:
                    failures.append(f"{width}/{theme} 打卡抽屉仍过密：{state['ckH']} {state['ckBt']}")
                if state["djH"] > 650 or len(state["djNonMood"]) > 3:
                    failures.append(f"{width}/{theme} 今日手账首层仍过密：{state['djH']} {state['djNonMood']}")
                for key in ("signIn", "moodIn", "xzIn", "personalMain", "shopHost", "wlLucky"):
                    if not state[key]:
                        failures.append(f"{width}/{theme} 信息归位失败 {key}：{state}")
                if state["noDisabled"] != 0:
                    failures.append(f"{width}/{theme} 分享区仍有禁用死按钮：{state['noDisabled']}")
                o = state["order"]
                if not (o["rhythm"] < o["journal"] < o["share"] < o["shareMore"]):
                    failures.append(f"{width}/{theme} 分组视觉顺序错误：{o}")
                if not (o["journal"] < o["dday"] < o["album"]):
                    failures.append(f"{width}/{theme} 要紧日子未归入手账件：{o}")
                if state["sw"] > state["iw"] + 1:
                    failures.append(f"{width}/{theme} 横向溢出：{state}")
                if (theme == "dark") != (state["themeAttr"] == "dark"):
                    failures.append(f"{width}/{theme} 主题夹具错误：{state['themeAttr']}")

                if width == 390:
                    # 目标编辑只展开，不替选；亲手选 3 天仍写真实偏好。
                    before = page.evaluate("() => localStorage.getItem('checkin:goal')")
                    page.click(".ck-goal-edit")
                    page.wait_for_selector(".ck-goal-opts:not([hidden])", timeout=3000)
                    goal_opts = page.locator(".ck-goal-opt").count()
                    page.click(".ck-goal-opt[data-g='3']")
                    page.wait_for_timeout(250)
                    after = page.evaluate("() => localStorage.getItem('checkin:goal')")
                    print(f"目标编辑：{before}→{after}，选项 {goal_opts}")
                    if before != "5" or after != "3" or goal_opts != 3:
                        failures.append(f"目标显式编辑链失败：{before}/{after}/{goal_opts}")

                    # 今日线索内卦签仍能原地把签卡亮在按钮旁。
                    page.evaluate("() => {document.getElementById('djTodayMore').open=true}")
                    page.click("#signPeekBtn")
                    page.wait_for_selector("#signCard:not([hidden])", timeout=3000)
                    sign_state = page.evaluate(
                        "() => ({btn:document.getElementById('signPeekBtn').textContent,"
                        "near:Math.abs(document.getElementById('signCard').getBoundingClientRect().top-"
                        "document.getElementById('signPeekBtn').getBoundingClientRect().bottom)<40})")
                    print(f"卦签展开：{sign_state}")
                    if sign_state["btn"] != "收起" or not sign_state["near"]:
                        failures.append(f"卦签展开/邻近关系失败：{sign_state}")

                    # 签册懒渲染与分享二级都要真实可达。
                    page.evaluate("() => {document.querySelector('#checkinAlbum').closest('.ck-album').open=true}")
                    page.wait_for_timeout(150)
                    cells = page.locator("#checkinAlbum .ck-album-cell").count()
                    page.evaluate("() => {document.querySelector('.ck-share-more').open=true}")
                    share = page.evaluate(
                        """() => ({ids:[...document.querySelectorAll('.ck-share-secondary button')].map(b=>b.id),
                          note:document.querySelector('.ck-report-note')?.textContent||''})""")
                    print(f"签册/分享二级：cells={cells} {share}")
                    if cells <= 0:
                        failures.append("签册展开后没有懒渲染签格")
                    # R171：寒暄/拉新式社交钮退出主界面；只保留有明确
                    # 回报的提醒，其余分享走当下签图/称号主按钮。
                    if "checkinRemind" not in share["ids"]:
                        failures.append(f"分享二级缺少 checkinRemind：{share}")
                    for gone in ("ckDuel", "ckHug", "shopShare"):
                        if gone in share["ids"]:
                            failures.append(f"分享二级仍放 noisy 社交钮 {gone}：{share}")
                if errors:
                    failures.append(f"{width}/{theme} 页面 JS 错误：" + " | ".join(errors[:3]))
                ctx.close()
            browser.close()
    finally:
        srv.terminate()
        try:
            srv.wait(timeout=5)
        except subprocess.TimeoutExpired:
            srv.kill()

    if failures:
        print("probe_round170_journal_density FAIL")
        for x in failures:
            print(" -", x)
        return 1
    print("probe_round170_journal_density PASS")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
