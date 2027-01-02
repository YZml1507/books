#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""R128 回访入口渐进披露回归。

判据：
1. 首访不再平铺装桌面+日历提醒两大块；只露一行「把铺子留在手边」。
2. 折叠区仍在功能组内，键盘/鼠标可开，真实控件保持 44px 触控。
3. 已有提醒偏好的人在一行摘要里看到状态和时间；点开后仍可关闭/修改。
4. 移动回访者功能组前置时，回访入口跟着前置，不被长日卡埋掉。
5. 游客进入首页不再弹结果冗余的「先进铺逛逛吧」toast。
"""
import http.client
import json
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

AUDIT = r"""() => {
  const q=s=>document.querySelector(s);
  const R=e=>{if(!e)return null;const r=e.getBoundingClientRect();return{x:+r.x.toFixed(1),y:+r.y.toFixed(1),b:+r.bottom.toFixed(1),h:+r.height.toFixed(1),w:+r.width.toFixed(1),vis:e.checkVisibility()}};
  const dr=q('#retentionDrawer'), grid=q('#funcGrid'), gift=q('.home-gift'), ia=q('.ia-group[data-group="ask"]');
  return {
    ox:document.documentElement.scrollWidth-document.documentElement.clientWidth,
    drawer:R(dr), open:!!(dr&&dr.open),
    summary:R(q('#retentionDrawer > summary')),
    summaryTextOverflow:(()=>{const s=q('#retentionDrawer > summary');return s?s.scrollWidth-s.clientWidth:0})(),
    title:(q('.retention-title')||{textContent:''}).textContent.trim(),
    sub:(q('.retention-sub')||{textContent:''}).textContent.trim(),
    install:R(q('#installPwaWrap')), notify:R(q('#notifySoftRow')),
    installHidden:!!(q('#installPwaWrap')&&q('#installPwaWrap').hidden),
    notifyHidden:!!(q('#notifySoftRow')&&q('#notifySoftRow').hidden),
    installBtn:R(q('#installPwa')), askBtn:R(q('#notifySoftAsk')), icsBtn:R(q('#dailyIcs')),
    timeBtns:[...document.querySelectorAll('.notify-time-opt')].map(b=>({t:b.dataset.t,h:+b.getBoundingClientRect().height.toFixed(1),pressed:b.getAttribute('aria-pressed')})),
    grid:R(grid), gift:R(gift), ia:R(ia),
    inIa:!!(ia&&dr&&ia.contains(dr)), afterGrid:!!(grid&&dr&&(grid.compareDocumentPosition(dr)&Node.DOCUMENT_POSITION_FOLLOWING)),
    drawerBeforeGift:!!(dr&&gift&&dr.getBoundingClientRect().bottom<=gift.getBoundingClientRect().top+2),
    toast:[...document.querySelectorAll('.toast-item')].map(x=>x.textContent).join('|'),
    sr:(q('#srLive')||{textContent:''}).textContent.trim(),
    remind:localStorage.getItem('remind:1'),time:localStorage.getItem('notify:time'),
    askTxt:(q('#notifySoftAsk')||{textContent:''}).textContent.trim(),
    icsTxt:(q('#dailyIcs')||{textContent:''}).textContent.trim(),
    focus:document.activeElement?.id||document.activeElement?.className||'',
  };
}"""


def start_server():
    app_port = next((p for p in range(9988, 10025) if free_port(p)), None)
    if app_port is None:
        raise RuntimeError("无空闲端口")
    env = dict(os.environ)
    env["PYTHONPATH"] = os.pathsep.join([ROOT, os.path.join(ROOT, "src")])
    env["PYTHONIOENCODING"] = "utf-8"
    env["BOOKS_LLM_DISABLE"] = "1"
    srv = subprocess.Popen(
        [sys.executable, "-m", "uvicorn", "web.app:app",
         "--host", "127.0.0.1", "--port", str(app_port),
         "--log-level", "warning"],
        stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, env=env)
    for _ in range(70):
        try:
            c = http.client.HTTPConnection("127.0.0.1", app_port, timeout=1)
            c.request("GET", "/api/health")
            if c.getresponse().status == 200:
                return srv, app_port
        except Exception:
            pass
        time.sleep(0.2)
    srv.terminate()
    raise RuntimeError("服务未就绪")


def enter_guest(page):
    # R172：首访默认已是游客态；老逻辑只在异常旧壳/慢脚本下兜底。
    try:
        if page.locator('#authWall').is_visible():
            page.click('#acctGuest')
    except Exception:
        pass
    page.wait_for_function(
        "() => { const w = document.getElementById('authWall');"
        " return !w || !w.checkVisibility(); }", timeout=8000)
    page.wait_for_selector('#retentionDrawer', timeout=8000)
    page.wait_for_timeout(600)


def snap(page):
    return page.evaluate(AUDIT)


def main():
    from playwright.sync_api import sync_playwright
    srv, port = start_server()
    fails = []
    out = {}
    base = f"http://127.0.0.1:{port}/"
    try:
        with sync_playwright() as pw:
            browser = pw.chromium.launch()
            ctx = browser.new_context(viewport={"width": 390, "height": 844}, is_mobile=True, has_touch=True)
            page = ctx.new_page()
            page.goto(base, wait_until="load")
            enter_guest(page)
            st = snap(page)
            out["fresh-closed"] = st
            if not (st["inIa"] and st["afterGrid"] and st["open"] is False and
                    st["title"] == "把铺子留在手边" and st["sub"] == "桌面 / 提醒"):
                fails.append("首访折叠区结构/默认态不对")
            if not (st["drawer"] and st["drawer"]["vis"] and st["drawer"]["h"] <= 54):
                fails.append("首访回访区仍占过大高度")
            if st["install"]["vis"] or st["notify"]["vis"]:
                fails.append("折叠态仍平铺安装/提醒内容")
            if "先进铺逛逛吧" in st["toast"]:
                fails.append("游客进入仍弹冗余 toast")
            if st["sr"] != "已进到铺子首页":
                fails.append("游客进入缺少读屏不可见播报")
            if st["ox"] > 0:
                fails.append("首访横向溢出")

            page.click('#retentionDrawer > summary')
            page.wait_for_function("() => document.getElementById('retentionDrawer').open", timeout=3000)
            st = snap(page)
            out["fresh-open"] = st
            if not (st["install"]["vis"] and st["notify"]["vis"] and
                    st["notifyHidden"] is False):
                fails.append("展开后安装/提醒不可见")
            if not (st["installBtn"]["h"] >= 43.5 and st["askBtn"]["h"] >= 43.5 and
                    st["icsBtn"]["h"] >= 43.5 and min(x["h"] for x in st["timeBtns"]) >= 43.5):
                fails.append("提醒/安装触控高度不足")
            if st["ox"] > 0:
                fails.append("展开态横向溢出")

            page.click('.notify-time-opt[data-t="08:30"]')
            page.wait_for_timeout(200)
            st = snap(page)
            out["time-selected"] = st
            if not (st["time"] == "08:30" and "08:30" in st["sub"]):
                fails.append("只改日历时间时折叠摘要未就地更新")
            page.click('#notifySoftAsk')
            page.wait_for_timeout(250)
            st = snap(page)
            out["ask-enabled"] = st
            if not (st["remind"] == "1" and st["open"] is True and
                    st["askTxt"] == "打开提醒已开" and
                    "已开" in st["sub"] and "08:30" in st["sub"]):
                fails.append("开张提醒开关或折叠状态摘要失效")
            ctx.close()

            # 已有提醒偏好：设置块仍保持一行收起，但摘要直接露出
            # 「已开 + 日历时间」；像用户一样点开后，关闭态和时间仍可管。
            ctx = browser.new_context(viewport={"width": 390, "height": 844}, is_mobile=True, has_touch=True)
            ctx.add_init_script("localStorage.setItem('xmguest','1');" +
                "localStorage.setItem('remind:1','1');" +
                "localStorage.setItem('notify:time','08:30');")
            page = ctx.new_page()
            page.goto(base, wait_until="load")
            page.wait_for_selector('#retentionDrawer', timeout=8000)
            page.wait_for_timeout(700)
            st = snap(page)
            out["preference-summary"] = st
            if not (st["open"] is False and st["drawer"]["h"] <= 54 and
                    st["remind"] == "1" and st["time"] == "08:30" and
                    "已开" in st["sub"] and "08:30" in st["sub"] and
                    not st["notify"]["vis"]):
                fails.append("已有提醒偏好未在一行摘要露出或仍整块展开")
            page.click('#retentionDrawer > summary')
            page.wait_for_function("() => document.getElementById('retentionDrawer').open", timeout=3000)
            st = snap(page)
            out["preference-open"] = st
            if not (st["open"] is True and st["askTxt"] == "打开提醒已开" and
                    st["icsTxt"] == "存进日历 · 08:30" and st["notify"]["vis"]):
                fails.append("已有提醒偏好点开后不可关闭或时间被重置")
            ctx.close()

            # 移动回访者：Round79 功能组前置时，折叠区跟着前置到长日卡前。
            ctx = browser.new_context(viewport={"width": 390, "height": 844}, is_mobile=True, has_touch=True)
            ctx.add_init_script("const d=new Date(), iso=d.getFullYear()+'-'+String(d.getMonth()+1).padStart(2,'0')+'-'+String(d.getDate()).padStart(2,'0');" +
                "localStorage.setItem('xmguest','1');" +
                "localStorage.setItem('me',JSON.stringify({y:1990,m:5,d:15,g:'女'}));" +
                "localStorage.setItem('dailyRevealed:'+iso,'1');" +
                "localStorage.setItem('visits',JSON.stringify([iso]));")
            page = ctx.new_page()
            page.goto(base, wait_until="load")
            page.wait_for_selector('#retentionDrawer', timeout=8000)
            page.wait_for_timeout(1400)
            st = snap(page)
            out["invested-mobile"] = st
            if not st["drawerBeforeGift"]:
                fails.append("移动回访者的折叠区仍被长日卡埋在后面")
            if st["ox"] > 0:
                fails.append("回访移动横向溢出")
            ctx.close()

            # 320px 深色：折叠摘要完整可读、无横向溢出。
            ctx = browser.new_context(viewport={"width": 320, "height": 568}, is_mobile=True, has_touch=True, color_scheme="dark")
            ctx.add_init_script("localStorage.setItem('xmguest','1');localStorage.setItem('uiTheme','dark');" +
                "localStorage.setItem('remind:1','1');localStorage.setItem('notify:time','08:30');")
            page = ctx.new_page()
            page.goto(base, wait_until="load")
            page.wait_for_selector('#retentionDrawer', timeout=8000)
            page.wait_for_timeout(700)
            st = snap(page)
            out["narrow-dark"] = st
            if not (st["drawer"]["vis"] and st["summary"]["h"] >= 43.5 and
                    st["ox"] <= 0 and st["summaryTextOverflow"] <= 1 and
                    "已开" in st["sub"] and "08:30" in st["sub"]):
                fails.append("320px 深色折叠区不可读或溢出")
            ctx.close()
            browser.close()
    finally:
        srv.terminate()
        try:
            srv.wait(timeout=3)
        except Exception:
            srv.kill()

    for k, v in out.items():
        print(k, json.dumps(v, ensure_ascii=False))
    if fails:
        print("probe_round128_retention_timing FAIL:", "；".join(fails))
        return 1
    print("probe_round128_retention_timing PASS")
    return 0


if __name__ == "__main__":
    sys.exit(main())
