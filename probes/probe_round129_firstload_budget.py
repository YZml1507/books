#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""R129 首载减负回归。

判据：
1. 首访登录墙阶段不拉海报 chunk、地名库、礼物内塔罗/场景/开运预览。
2. 拆开礼物后这些图片仍统一补水；跨标签页拆开也补水。
3. 出生地地名库在用户碰出生地输入/高级抽屉时才拉，候选功能不死。
4. 海报 chunk 没有首载抢带，但 load 后空闲预热仍保留。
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


def resources(page):
    return page.evaluate(
        "() => performance.getEntriesByType('resource').map(r => r.name)")


def enter_guest(page):
    try:
        page.wait_for_selector('#authWall', timeout=1800)
        page.click('#acctGuest')
    except Exception:
        pass
    page.wait_for_function(
        "() => { const w = document.getElementById('authWall');"
        " return !w || !w.checkVisibility(); }", timeout=8000)


def seed_profile():
    return ("localStorage.clear();"
            "localStorage.setItem('xmguest','1');"
            "localStorage.setItem('me',JSON.stringify({y:1990,m:5,d:15,g:'女'}));"
            "localStorage.setItem('visits','3');")


def main():
    from playwright.sync_api import sync_playwright
    srv, port = start_server()
    failures = []
    try:
        with sync_playwright() as p:
            browser = p.chromium.launch(headless=True)

            # 1) 冷首访预算：登录墙阶段不为低频路径付图片/chunk/地名库成本。
            ctx = browser.new_context(viewport={"width": 390, "height": 844},
                                      is_mobile=True, has_touch=True)
            page = ctx.new_page()
            page.goto(f"http://127.0.0.1:{port}/", wait_until="load", timeout=20000)
            page.wait_for_timeout(700)
            rs = resources(page)
            st = {
                "poster": any("app_poster.js" in x for x in rs),
                "places": any("china_places.json" in x for x in rs),
                "wap": any("/static/wallpapers/wap-" in x for x in rs),
                "tarotImg": any("/static/tarot/" in x and ".jpg" in x for x in rs),
                "bearScene": any("/static/cream/bear-scene-" in x for x in rs),
                "critical": all(any(k in x for x in rs)
                               for k in ("app.js", "styles.css", "daily-gift-bear.png")),
            }
            print("cold-budget", json.dumps(st, ensure_ascii=False))
            if st["poster"] or st["places"] or st["wap"] or st["tarotImg"] or st["bearScene"] or not st["critical"]:
                failures.append(f"冷首访低频资源仍抢带或关键资源缺失：{st}")

            # 海报 chunk：首载不抢带，但 load 后空闲预热仍应发生。
            # requestIdleCallback 在负载高时可以晚些才给帧，轮询而不是
            # 钉死单个时间点，避免把机器慢误报成产品不预热。
            poster_warmed = False
            for _ in range(28):
                if any("app_poster.js" in x for x in resources(page)):
                    poster_warmed = True
                    break
                page.wait_for_timeout(500)
            print("poster-idle-warm", poster_warmed)
            if not poster_warmed:
                failures.append("海报 chunk 空闲预热消失")
            ctx.close()

            # 2) 未拆礼物前图片只存 data 地址；点击拆开后统一补水。
            ctx = browser.new_context(viewport={"width": 390, "height": 844},
                                      is_mobile=True, has_touch=True)
            ctx.add_init_script(seed_profile())
            page = ctx.new_page()
            page.goto(f"http://127.0.0.1:{port}/", wait_until="domcontentloaded", timeout=20000)
            enter_guest(page)
            page.wait_for_selector('#dailyCover', timeout=10000)
            page.wait_for_function(
                "() => document.querySelector('#dailyCard img[data-daily-lazy-src]') ||"
                " document.querySelector('#dailyCard img[src*=\"/static/tarot/\"]')",
                timeout=12000)
            pre = page.evaluate("""() => ({
              lazy: [...document.querySelectorAll('#dailyCard img[data-daily-lazy-src]')].map(i => i.getAttribute('data-daily-lazy-src')),
              real: [...document.querySelectorAll('#dailyCard img[src*="/static/tarot/"],#dailyCard img[src*="/static/cream/bear-scene-"]')].map(i => i.src),
              wap: (document.getElementById('wapBannerImg')||{getAttribute:()=>null}).getAttribute('src') || ''
            })""")
            print("unopened-media", json.dumps(pre, ensure_ascii=False))
            if not pre["lazy"] or pre["real"] or pre["wap"]:
                failures.append(f"未拆礼物图片仍提前加载：{pre}")
            page.click('#dailyCover')
            page.wait_for_function(
                "() => !document.getElementById('dailyCover') &&"
                " document.querySelector('#dailyCard img[src*=\"/static/tarot/\"]') &&"
                " ((document.getElementById('wapBannerImg')||{getAttribute:()=>null}).getAttribute('src'))",
                timeout=10000)
            post = page.evaluate("""() => ({
              tarot: [...document.querySelectorAll('#dailyCard img[src*="/static/tarot/"]')].length,
              scene: [...document.querySelectorAll('#dailyCard img[src*="/static/cream/bear-scene-"]')].length,
              lazyLeft: document.querySelectorAll('#dailyCard img[data-daily-lazy-src]').length,
              wap: (document.getElementById('wapBannerImg')||{getAttribute:()=>null}).getAttribute('src') || ''
            })""")
            print("revealed-media", json.dumps(post, ensure_ascii=False))
            if post["tarot"] < 1 or post["scene"] < 1 or post["lazyLeft"] or "/static/wallpapers/wap-" not in post["wap"]:
                failures.append(f"拆开后礼物图片未补水：{post}")

            # 3) 另一标签页收到 dailyRevealed storage 事件后，也走同一补水路径。
            page2 = ctx.new_page()
            page2.goto(f"http://127.0.0.1:{port}/", wait_until="domcontentloaded", timeout=20000)
            enter_guest(page2)
            page2.wait_for_function(
                "() => document.querySelector('#dailyCard img[data-daily-lazy-src]')",
                timeout=12000)
            iso = page2.evaluate("(() => { const d=new Date(); return d.getFullYear()+'-'+String(d.getMonth()+1).padStart(2,'0')+'-'+String(d.getDate()).padStart(2,'0'); })()")
            page.evaluate("(k) => localStorage.setItem('dailyRevealed:'+k, '1')", iso)
            page2.wait_for_function(
                "() => document.querySelector('#dailyCard img[src*=\"/static/tarot/\"]') &&"
                " !document.querySelector('#dailyCard img[data-daily-lazy-src]')",
                timeout=8000)
            print("cross-tab-hydrate PASS")
            ctx.close()

            # 4) 地名库按需：进八字页前不拉；打开高级抽屉/聚焦出生地后拉回并填候选。
            ctx = browser.new_context(viewport={"width": 390, "height": 844},
                                      is_mobile=True, has_touch=True)
            ctx.add_init_script("localStorage.clear();localStorage.setItem('xmguest','1');")
            page = ctx.new_page()
            page.goto(f"http://127.0.0.1:{port}/?view=bazi", wait_until="load", timeout=20000)
            try:
                enter_guest(page)
            except Exception:
                pass
            page.wait_for_timeout(700)
            before_places = any("china_places.json" in x for x in resources(page))
            page.click('#baziAdvanced > summary')
            loc = page.locator('#location')
            loc.click()
            page.wait_for_function(
                "() => performance.getEntriesByType('resource').some(r => r.name.includes('china_places.json'))",
                timeout=6000)
            page.wait_for_function(
                "() => document.getElementById('placeOptions') && document.getElementById('placeOptions').childElementCount > 10",
                timeout=8000)
            opt_count = page.evaluate("document.getElementById('placeOptions').childElementCount")
            print("places-on-demand", json.dumps({"before": before_places, "options": opt_count}, ensure_ascii=False))
            if before_places or opt_count <= 10:
                failures.append(f"地名库未按需或候选缺失：before={before_places} options={opt_count}")
            ctx.close()
            browser.close()
    finally:
        srv.terminate()
        try:
            srv.wait(timeout=3)
        except Exception:
            srv.kill()
    if failures:
        print("probe_round129_firstload_budget FAIL")
        for f in failures:
            print(" -", f)
        return 1
    print("probe_round129_firstload_budget PASS")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
