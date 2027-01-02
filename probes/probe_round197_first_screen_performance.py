import os
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
for _p in (ROOT, os.path.join(ROOT, "src")):
    if _p not in sys.path:
        sys.path.insert(0, _p)
from probes.probe_round126_progressive_account import start_server
from playwright.sync_api import sync_playwright

srv, BASE = start_server()
failures = []

INDEX = os.path.join(ROOT, "web", "static", "index.html")
idx = open(INDEX, encoding="utf-8").read()
script_tag = '<script src="/static/app.js" defer></script>'
print("static", {
    "scriptCount": idx.count(script_tag),
    "inHead": idx.find(script_tag) != -1 and idx.find(script_tag) < idx.find("</head>"),
    "wallHidden": '<div class="auth-wall" id="authWall" hidden>' in idx,
    "toggleLazy": 'class="recent-toggle-bear" src="/static/cream/xiaoman-mascot-wave.webp" alt="" width="60" height="80" loading="lazy"' in idx,
})
if idx.count(script_tag) != 1:
    failures.append("app.js defer script 标签数量不是1")
if not (idx.find(script_tag) != -1 and idx.find(script_tag) < idx.find("</head>")):
    failures.append("app.js defer 未移到 head")
if '<script src="/static/app.js" defer fetchpriority="high"></script>' in idx:
    failures.append("app.js 仍带 high fetchpriority，实测会抢首屏像素")
if '<div class="auth-wall" id="authWall" hidden>' not in idx:
    failures.append("authWall 未初始 hidden")
if 'class="recent-toggle-bear" src="/static/cream/xiaoman-mascot-wave.webp" alt="" width="60" height="80" loading="lazy"' not in idx:
    failures.append("移动端隐藏聊天 mascot 未 lazy")

try:
    with sync_playwright() as p:
        browser = p.chromium.launch(headless=True)
        for label, width, height, dark in [
            ("320", 320, 568, False), ("390", 390, 700, False),
            ("320dark", 320, 568, True),
        ]:
            ctx = browser.new_context(
                viewport={"width": width, "height": height}, service_workers="block",
                locale="zh-CN", timezone_id="Asia/Shanghai",
                color_scheme="dark" if dark else "light")
            page = ctx.new_page()
            errors = []
            page.on("pageerror", lambda e: errors.append(str(e)))
            page.goto(f"{BASE}?r197={label}", wait_until="load", timeout=30000)
            page.wait_for_timeout(700)
            st = page.evaluate("""() => {
              const nav = performance.getEntriesByType('navigation')[0] || {};
              const rs = performance.getEntriesByType('resource');
              const app = rs.find(r => r.name.includes('/static/app.js')) || {};
              const wall = document.getElementById('authWall');
              const tag = document.querySelector('script[src*="/static/app.js"]');
              return {
                appCount: rs.filter(r => r.name.includes('/static/app.js')).length,
                appStart: app.startTime || 0,
                htmlEnd: nav.responseEnd || 0,
                authWallBg: rs.some(r => r.name.includes('auth-wall-bg.jpg')),
                gateBear: rs.some(r => r.name.includes('gate-bear.jpg')),
                mascot: rs.some(r => r.name.includes('xiaoman-mascot-wave.webp')),
                toggleVisible: !!document.querySelector('.recent-toggle')?.checkVisibility(),
                wallHidden: !!(wall && wall.hidden),
                wallVisible: !!(wall && wall.checkVisibility()),
                inHead: !!(tag && tag.parentElement === document.head),
                ox: document.documentElement.scrollWidth - innerWidth,
              };
            }""")
            print(label, st)
            if errors:
                failures.append(f"{label} JS错误：{errors[:2]}")
            if st["appCount"] != 1 or not st["inHead"]:
                failures.append(f"{label} app.js 请求/位置异常：{st}")
            if st["authWallBg"] or st["gateBear"]:
                failures.append(f"{label} 隐藏登录墙资源仍进首访网络：{st}")
            if st["mascot"] or st["toggleVisible"]:
                failures.append(f"{label} 移动端隐藏聊天 mascot 仍抢带/可见：{st}")
            if not st["wallHidden"] or st["wallVisible"]:
                failures.append(f"{label} 游客首访登录墙未保持隐藏：{st}")
            if st["ox"] != 0:
                failures.append(f"{label} 横向溢出：{st['ox']}")

            # 账号能力不能因为初始 hidden 死掉：点右上角账号后，卡片归位到
            # 「我的」视图，登录/注册 details 展开，墙本身仍不跳出来。
            if label == "390":
                page.click("#dailyAcct")
                page.wait_for_timeout(900)
                acct = page.evaluate("""() => {
                  const wall = document.getElementById('authWall');
                  const card = document.getElementById('accountCard');
                  const entry = document.getElementById('acctEntry');
                  const view = document.getElementById('view-account');
                  const r = card ? card.getBoundingClientRect() : {width:0,height:0};
                  return {
                    parent: card && card.parentElement ? card.parentElement.id : '',
                    cardVisible: r.width > 100 && r.height > 100,
                    entryOpen: !!(entry && entry.open),
                    wallHidden: !!(wall && wall.hidden),
                    wallVisible: !!(wall && wall.checkVisibility()),
                    accountActive: !!(view && view.classList.contains('active')),
                    bodyView: document.body.dataset.view || '',
                  };
                }""")
                print(label + "-account", acct)
                if errors:
                    failures.append(f"{label}/account JS错误：{errors[:2]}")
                if (acct["parent"] != "acctSlot" or not acct["cardVisible"] or
                        not acct["entryOpen"] or not acct["wallHidden"] or
                        acct["wallVisible"] or acct["bodyView"] != "account"):
                    failures.append(f"账号入口流程回退：{acct}")
            page.screenshot(path=f"/tmp/r197_{label}.png", full_page=False)
            ctx.close()

        # 桌面 FAB 仍是正式聊天入口。lazy 不能把首屏可见 mascot 藏掉：
        # 它应立即进入加载队列并渲染出来。
        ctx = browser.new_context(viewport={"width": 1280, "height": 900},
            service_workers="block", locale="zh-CN", timezone_id="Asia/Shanghai")
        page = ctx.new_page()
        errors = []
        page.on("pageerror", lambda e: errors.append(str(e)))
        page.goto(f"{BASE}?r197=desktop", wait_until="load", timeout=30000)
        page.wait_for_timeout(900)
        desk = page.evaluate("""() => {
          const t = document.querySelector('.recent-toggle');
          const im = document.querySelector('.recent-toggle-bear');
          const rs = performance.getEntriesByType('resource');
          const r = im ? im.getBoundingClientRect() : {width:0,height:0};
          return {
            toggleVisible: !!(t && t.checkVisibility()),
            imgBox: [Math.round(r.width), Math.round(r.height)],
            imgComplete: !!(im && im.complete && im.naturalWidth > 0),
            mascotReq: rs.some(x => x.name.includes('xiaoman-mascot-wave.webp')),
          };
        }""")
        print("desktop-fab", desk)
        if errors:
            failures.append(f"desktop JS错误：{errors[:2]}")
        if not desk["toggleVisible"] or not desk["imgComplete"] or not desk["mascotReq"] or desk["imgBox"][0] < 40:
            failures.append(f"桌面聊天 FAB mascot 未正常加载：{desk}")
        page.screenshot(path="/tmp/r197_desktop.png", full_page=False)
        ctx.close()
        browser.close()
finally:
    srv.kill()

if failures:
    print("probe_round197_first_screen_performance FAIL")
    for failure in failures:
        print(" -", failure)
    sys.exit(1)
print("probe_round197_first_screen_performance PASS: app.js head defer 单请求，隐藏登录墙不抢首访带宽，账号入口可用")
