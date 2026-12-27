"""probe_round21_home_nav.py — 第二十一轮首页信息架构与移动导航回归闸。

用户可见口径：
  1. 手机端有「首页 / 小满 / 我的」底部导航；桌面端不出现，桌面叶页仍保留聊天 FAB。
  2. 未建档生日礼物组明显减高，性别/历法/主按钮同排且触控达标。
  3. 拆开礼物后先看到今日结论与抽卡仪式；手账、心情、明日、开运图和分享件默认收口。
  4. toast 从底部出现、最多两枚，不压底部导航。
  5. 登录墙使用小熊暖文案，不再有冷冰冰的纯账号面板感。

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

APP_PORT_CANDIDATES = list(range(8620, 8640))


def free_port(p: int) -> bool:
    with socket.socket() as s:
        return s.connect_ex(("127.0.0.1", p)) != 0


def main() -> int:
    try:
        from playwright.sync_api import sync_playwright
    except ImportError:
        print("probe_round21_home_nav SKIP-ENV: playwright 未安装")
        return 2
    app_port = next((p for p in APP_PORT_CANDIDATES if free_port(p)), None)
    if app_port is None:
        print("probe_round21_home_nav SKIP-ENV: 无空闲端口")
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
            print("probe_round21_home_nav SKIP-ENV: 服务未就绪")
            return 2

        base = f"http://127.0.0.1:{app_port}"
        with sync_playwright() as pw:
            browser = pw.chromium.launch()

            # 1) 未建档手机首页：导航、礼物组高度、合并表单行。
            ctx = browser.new_context(viewport={"width": 390, "height": 667})
            ctx.add_init_script(
                "localStorage.setItem('xmguest','1');"
                "localStorage.setItem('uiTheme','light');")
            page = ctx.new_page()
            errors: list[str] = []
            page.on("pageerror", lambda e: errors.append(str(e)))
            page.goto(base + "/", wait_until="networkidle")
            page.wait_for_timeout(700)
            first = page.evaluate("""() => {
              const q = s => document.querySelector(s);
              const r = s => q(s)?.getBoundingClientRect().toJSON();
              return {
                navShown: getComputedStyle(q('#bottomNav')).display,
                navText: [...document.querySelectorAll('.bottom-nav-btn')].map(b => b.textContent.trim()),
                navCount: document.querySelectorAll('.bottom-nav-btn').length,
                active: q('[data-bnav="home"]')?.classList.contains('is-active'),
                aria: q('[data-bnav="home"]')?.getAttribute('aria-current'),
                fab: getComputedStyle(q('#recentToggle')).display,
                gift: r('.home-gift'), grid: r('#funcGrid'),
                gender: r('.da-gender'), cal: r('.da-cal'), btn: r('.da-btn'),
                errors: 0
              };
            }""")
            print("手机首页：", first)
            if first["navShown"] != "flex" or first["navCount"] != 3:
                failures.append(f"移动底部导航缺失或数量不对：{first}")
            if first["navText"] != ["首页", "小满", "我的"]:
                failures.append(f"底部导航文案不对：{first['navText']}")
            if not first["active"] or first["aria"] != "page":
                failures.append(f"首页导航初始激活态不对：{first}")
            if first["fab"] != "none":
                failures.append(f"移动首页聊天 FAB 未退役：{first['fab']}")
            if first["gift"]["height"] > 350:
                failures.append(f"礼物组仍未明显减高：{first['gift']['height']}")
            if first["grid"]["top"] > 610:
                failures.append(f"功能入口仍未进入矮屏首屏：{first['grid']['top']}")
            same_row = (abs(first["gender"]["top"] - first["cal"]["top"]) < 2 and
                        abs(first["gender"]["top"] - first["btn"]["top"]) < 2)
            if not same_row or min(first["gender"]["height"], first["cal"]["height"], first["btn"]["height"]) < 44:
                failures.append(f"性别/历法/主按钮未同排或触控不足：{first}")

            # 2) 导航点击路径与聊天打开后的 inert。
            page.locator('[data-bnav="account"]').click()
            page.wait_for_timeout(250)
            acct = page.evaluate("""() => ({
              view: document.body.dataset.view,
              active: document.querySelector('[data-bnav="account"]')?.classList.contains('is-active')
            })""")
            if acct != {"view": "account", "active": True}:
                failures.append(f"底部导航未进入我的：{acct}")
            page.locator('[data-bnav="home"]').click()
            page.wait_for_timeout(250)
            page.locator('[data-bnav="chat"]').click()
            page.wait_for_timeout(300)
            chat = page.evaluate("""() => ({
              open: document.querySelector('#recentSidebar')?.classList.contains('open'),
              active: document.querySelector('[data-bnav="chat"]')?.classList.contains('is-active'),
              inert: document.querySelector('#bottomNav')?.inert
            })""")
            print("导航点击：", acct, chat)
            if not chat["open"] or not chat["active"] or not chat["inert"]:
                failures.append(f"小满导航未正确打开聊天/锁背景：{chat}")
            page.locator('#recentClose').click()
            page.wait_for_timeout(250)

            # 3) toast：底部、最多两枚、不压导航。
            page.evaluate("showToast('第一条','error');showToast('第二条','warn');showToast('第三条','info')")
            page.wait_for_timeout(150)
            toast = page.evaluate("""() => {
              const st = document.querySelector('.toast-stack');
              return {
                n: document.querySelectorAll('.toast-item').length,
                txt: [...document.querySelectorAll('.toast-msg')].map(e => e.dataset.base),
                bottom: st?.getBoundingClientRect().bottom,
                navTop: document.querySelector('#bottomNav')?.getBoundingClientRect().top,
                role: document.querySelector('.toast-item')?.getAttribute('role')
              };
            }""")
            print("toast：", toast)
            if toast["n"] != 2 or toast["txt"] != ["第二条", "第三条"]:
                failures.append(f"toast 未限两枚/未摘最旧：{toast}")
            if toast["bottom"] >= toast["navTop"]:
                failures.append(f"toast 压到底部导航：{toast}")
            if toast["role"] not in ("alert", "status"):
                failures.append(f"toast 读屏角色缺失：{toast}")

            # 4) 建档后拆礼物：结论/四签在前，两层手账默认收口。
            page.evaluate("""() => localStorage.setItem('me', JSON.stringify({
              y:1998,m:5,d:21,h:10,g:'女',n:'阿雪'
            }))""")
            page.reload(wait_until="networkidle")
            page.wait_for_timeout(900)
            if page.locator('.daily-cover').count():
                page.locator('.daily-cover').click()
                page.wait_for_timeout(1300)
            unwrapped = page.evaluate("""() => {
              const q = s => document.querySelector(s);
              const r = s => q(s)?.getBoundingClientRect().toJSON();
              return {
                bodyH: document.documentElement.scrollHeight,
                q: !!q('#checkinQ'), opts: document.querySelectorAll('.checkin-opt').length,
                inner: !!q('.ck-journal'), innerOpen: q('.ck-journal')?.open,
                innerH: r('.ck-journal')?.height,
                outer: !!q('#dailyJournal'), outerOpen: q('#dailyJournal')?.open,
                outerH: r('#dailyJournal')?.height,
                moreY: r('#dailyMore')?.top, gridY: r('#funcGrid')?.top
              };
            }""")
            print("拆开后收口：", unwrapped)
            if unwrapped["bodyH"] > 3250:
                failures.append(f"拆开后总高未达到 35% 降幅：{unwrapped['bodyH']}")
            if not unwrapped["q"] or unwrapped["opts"] != 4:
                failures.append(f"抽卡问句/四签不再首层：{unwrapped}")
            if not unwrapped["inner"] or unwrapped["innerOpen"] or unwrapped["innerH"] > 70:
                failures.append(f"打卡手账未默认收口：{unwrapped}")
            if not unwrapped["outer"] or unwrapped["outerOpen"] or unwrapped["outerH"] > 70:
                failures.append(f"今日更多小卡片未默认收口：{unwrapped}")

            page.locator('#dailyJournal > summary').click()
            page.wait_for_timeout(180)
            outer_open = page.evaluate("""() => ({
              open: document.querySelector('#dailyJournal')?.open,
              h: document.querySelector('#dailyJournal')?.getBoundingClientRect().height,
              mood: !!document.querySelector('#moodRow'),
              moreY: document.querySelector('#dailyMore')?.getBoundingClientRect().top
            })""")
            page.locator('.ck-journal > summary').click()
            page.wait_for_timeout(180)
            inner_open = page.evaluate("""() => ({
              open: document.querySelector('.ck-journal')?.open,
              h: document.querySelector('.ck-journal')?.getBoundingClientRect().height,
              share: !!document.querySelector('.ck-share-row')
            })""")
            print("手账展开：", outer_open, inner_open)
            if not outer_open["open"] or outer_open["h"] < 500 or not outer_open["mood"]:
                failures.append(f"外层手账展开失败：{outer_open}")
            if not inner_open["open"] or inner_open["h"] < 300 or not inner_open["share"]:
                failures.append(f"打卡手账展开失败：{inner_open}")
            if errors:
                failures.append("页面 JS 错误：" + " | ".join(errors[:3]))
            ctx.close()

            # 5) 桌面端：无底部导航，叶页 FAB 保留。
            dctx = browser.new_context(viewport={"width": 1280, "height": 800})
            dctx.add_init_script("localStorage.setItem('xmguest','1');")
            dp = dctx.new_page()
            dp.goto(base + "/", wait_until="networkidle")
            dp.wait_for_timeout(700)
            dp.locator('.func-card[data-view="tarot"]').click()
            dp.wait_for_timeout(250)
            desktop = dp.evaluate("""() => ({
              nav: getComputedStyle(document.querySelector('#bottomNav')).display,
              fab: getComputedStyle(document.querySelector('#recentToggle')).display,
              view: document.body.dataset.view
            })""")
            print("桌面叶页：", desktop)
            if desktop != {"nav": "none", "fab": "block", "view": "tarot"}:
                failures.append(f"桌面导航/FAB 口径不对：{desktop}")
            dctx.close()

            # 6) 登录墙暖化。
            actx = browser.new_context(viewport={"width": 390, "height": 844})
            ap = actx.new_page()
            ap.goto(base + "/", wait_until="networkidle")
            ap.wait_for_timeout(700)
            auth = ap.evaluate("""() => ({
              wall: !document.querySelector('#authWall')?.hidden,
              bear: !!document.querySelector('.auth-hello-bear'),
              bearOk: (document.querySelector('.auth-hello-bear')?.naturalWidth || 0) > 0,
              copy: document.querySelector('.auth-hello-sub')?.textContent || '',
              value: document.querySelector('.auth-value')?.textContent || ''
            })""")
            print("登录墙：", auth)
            if not auth["wall"] or not auth["bear"] or not auth["bearOk"]:
                failures.append(f"登录墙小熊插画缺失：{auth}")
            if auth["copy"] != "不登录也能直接玩，登录只为换设备带走你的小档案":
                failures.append(f"登录墙暖文案不对：{auth['copy']}")
            if "先逛逛" not in auth["value"]:
                failures.append(f"登录墙未明确可先逛：{auth['value']}")
            actx.close()
            browser.close()
    finally:
        srv.terminate()
        try:
            srv.wait(timeout=5)
        except subprocess.TimeoutExpired:
            srv.kill()

    if failures:
        print("probe_round21_home_nav FAIL")
        for f in failures:
            print(" -", f)
        return 1
    print("probe_round21_home_nav PASS")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
