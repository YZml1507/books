"""probe_round20_visual_system.py — 第二十轮视觉系统统一与空态重构回归闸。

用户可见口径：
  1. 首屏关键功能图标走内联 SVG，不再依赖系统 emoji 字体。
  2. 未建档首页礼物封面与生日表单是一组连续任务；封面主路径先给通用签，生日旁路按需展开。
  3. 塔罗落地页明示「今日参考牌」并保留抽自己的牌的邀请，重复抽牌入口合并。
  4. 移动端八字主 CTA 全宽；三牌牌义全宽展开且不压总论。
  5. 移动端首页不由 FAB 遮功能卡；桌面首页/叶页 FAB 可达；登录墙深色模式可读。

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

APP_PORT_CANDIDATES = list(range(8580, 8600))


def free_port(p: int) -> bool:
    with socket.socket() as s:
        return s.connect_ex(("127.0.0.1", p)) != 0


def wait_true(page, js: str, timeout_ms: int = 12000) -> bool:
    deadline = time.time() + timeout_ms / 1000
    while time.time() < deadline:
        try:
            if page.evaluate(js):
                return True
        except Exception:
            pass
        page.wait_for_timeout(200)
    return False


def main() -> int:
    try:
        from playwright.sync_api import sync_playwright
    except ImportError:
        print("probe_round20_visual_system SKIP-ENV: playwright 未安装")
        return 2
    app_port = next((p for p in APP_PORT_CANDIDATES if free_port(p)), None)
    if app_port is None:
        print("probe_round20_visual_system SKIP-ENV: 无空闲端口")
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
            print("probe_round20_visual_system SKIP-ENV: 服务未就绪")
            return 2

        base = f"http://127.0.0.1:{app_port}"
        with sync_playwright() as pw:
            browser = pw.chromium.launch()
            ctx = browser.new_context(viewport={"width": 390, "height": 844})
            ctx.add_init_script(
                "localStorage.setItem('xmguest','1');"
                "localStorage.setItem('uiTheme','light');")
            page = ctx.new_page()
            errors: list[str] = []
            page.on("pageerror", lambda e: errors.append(str(e)))
            page.goto(base + "/", wait_until="networkidle")
            page.wait_for_timeout(700)

            # 1) SVG 功能图标层与首页礼物组。
            icons = page.evaluate("""() => ({
              sprite: ['i-user','i-gift','i-chat','i-sparkle','i-money','i-moon','i-heart','i-calendar']
                .every(id => !!document.getElementById(id)),
              acct: document.querySelector('#dailyAcct use')?.getAttribute('href'),
              cover: document.querySelector('.daily-cover-txt use')?.getAttribute('href'),
              scene: [...document.querySelectorAll('.scene-chip use')]
                .map(u => u.getAttribute('href')),
              submit: document.querySelector('#submit use')?.getAttribute('href')
            })""")
            print("SVG 图标：", icons)
            if not icons["sprite"]:
                failures.append("内联 SVG sprite 缺关键 symbol")
            if icons["acct"] != "#i-user" or icons["cover"] != "#i-gift":
                failures.append(f"账号/礼物图标引用异常：{icons}")
            if len(icons["scene"]) < 5 or icons["submit"] != "#i-sparkle":
                failures.append(f"场景条/主 CTA 图标引用异常：{icons}")

            initial_gift = page.evaluate("""() => ({
              hidden: document.getElementById('dailyAsk')?.hidden,
              coverText: document.querySelector('.daily-cover-label')?.textContent || '',
              sub: document.querySelector('.daily-cover-subtxt')?.textContent || ''
            })""")
            print("未建档礼物初始披露：", initial_gift)
            if not initial_gift["hidden"]:
                failures.append(f"R127 生辰表单未默认按需收起：{initial_gift}")
            if initial_gift["coverText"] != "先看今天的通用小签" or initial_gift["sub"] != "不用生日也能先看 ·":
                failures.append(f"R172 初始封面未透明说明通用签/生日旁路：{initial_gift}")
            page.click('#dailyBirthOpen')
            page.wait_for_selector('#dailyAsk:not([hidden])', timeout=5000)
            page.wait_for_timeout(250)
            gift = page.evaluate("""() => {
              const g = document.querySelector('.home-gift');
              const c = document.querySelector('.home-gift > .daily-card');
              const a = document.querySelector('#dailyAsk');
              const gr = g.getBoundingClientRect();
              const cr = c.getBoundingClientRect();
              const ar = a.getBoundingClientRect();
              const cs = getComputedStyle(g);
              return {
                gap: Math.abs(cr.bottom - ar.top),
                coverText: document.querySelector('.daily-cover-label')?.textContent || '',
                sub: document.querySelector('.daily-cover-subtxt')?.textContent || '',
                border: cs.borderTopWidth,
                fab: getComputedStyle(document.getElementById('recentToggle')).display,
                rect: {x: gr.x, y: gr.y, w: gr.width, h: gr.height},
                childX: Math.abs(cr.x - ar.x),
                childW: Math.abs(cr.width - ar.width),
                coverBg: getComputedStyle(document.querySelector('.daily-cover-txt')).backgroundImage,
                askBg: getComputedStyle(document.querySelector('.da-btn')).backgroundImage
              };
            }""")
            print("礼物组：", gift)
            if gift["coverText"] != "先看今天的通用小签":
                failures.append(f"未建档封面通用签主路径漂移：{gift['coverText']}")
            if gift["sub"] != "填生日只用于排盘，也可以先看通用签":
                failures.append(f"礼物副标题未说明生日用途/可跳过：{gift['sub']}")
            if gift["gap"] > 2 or gift["childX"] > 2 or gift["childW"] > 2:
                failures.append(f"礼物封面/表单未合成连续组：{gift}")
            if gift["fab"] != "none":
                failures.append(f"首页聊天 FAB 未隐藏：{gift['fab']}")
            if gift["coverBg"] != "none" or "linear-gradient" not in gift["askBg"]:
                failures.append(f"礼物区主次 CTA 未分层：{gift['coverBg']} / {gift['askBg']}")

            # 回访但没填生日仍处 onboarding：封面不能降成 mini 把组拆回两张卡。
            page.evaluate(
                "() => localStorage.setItem('visits', '2026-12-26')")
            page.reload(wait_until="networkidle")
            page.wait_for_timeout(500)
            revisit = page.evaluate("""() => ({
              mini: document.querySelector('#dailyCover')?.classList.contains('mini'),
              hidden: document.getElementById('dailyAsk')?.hidden,
              text: document.querySelector('.daily-cover-label')?.textContent || ''
            })""")
            print("未建档回访礼物初始态：", revisit)
            if revisit["mini"] or not revisit["hidden"]:
                failures.append(f"未建档回访礼物初始披露错误：{revisit}")
            if revisit["text"] != "先看今天的通用小签":
                failures.append(f"未建档回访封面被回访文案抢走：{revisit['text']}")
            page.click('#dailyBirthOpen')
            page.wait_for_selector('#dailyAsk:not([hidden])', timeout=5000)
            page.wait_for_timeout(200)
            revisit_open = page.evaluate("""() => ({
              mini: document.querySelector('#dailyCover')?.classList.contains('mini'),
              gap: Math.abs(
                document.querySelector('.home-gift > .daily-card').getBoundingClientRect().bottom -
                document.getElementById('dailyAsk').getBoundingClientRect().top),
              text: document.querySelector('.daily-cover-label')?.textContent || ''
            })""")
            print("未建档回访礼物展开组：", revisit_open)
            if revisit_open["mini"] or revisit_open["gap"] > 2:
                failures.append(f"未建档回访礼物组退回分裂态：{revisit_open}")
            if revisit_open["text"] != "先看今天的通用小签":
                failures.append(f"未建档回访展开封面主路径漂移：{revisit_open['text']}")

            # 2) 塔罗空态、入口合并、三牌牌义全宽面板。
            page.evaluate("() => showView('tarot')")
            wait_true(page, "() => !!document.querySelector('.tarot-preview')", 9000)
            landing = page.evaluate("""() => ({
              text: document.querySelector('#trResult')?.innerText || '',
              img: !!document.querySelector('.tarot-preview-img'),
              quick: document.querySelectorAll('.tr-quick button').length,
              pickBtn: !!document.querySelector('#trPickBtn'),
              submitInDrawer: !!document.querySelector('#trSubmit')?.closest('details'),
              drawerOpen: !!document.querySelector('#trSubmit')?.closest('details')?.open,
              fab: getComputedStyle(document.getElementById('recentToggle')).display
            })""")
            print("塔罗落地：", landing)
            # R203 首屏简化后，自抽邀请改成更短的「点上面抽一张」；
            # 两种文案都证明邀请存在，不要把文案演进误当功能缺失。
            if "今日参考牌" not in landing["text"] or (
                "抽属于你自己的那张" not in landing["text"] and
                "点上面「抽一张」" not in landing["text"]):
                failures.append("塔罗今日牌预览/自抽邀请缺失")
            if not landing["img"]:
                failures.append("塔罗预览缺牌背缩略图")
            if landing["quick"] < 3 or landing["pickBtn"]:
                failures.append(f"塔罗重复入口未合并：{landing}")
            if not landing["submitInDrawer"] or landing["drawerOpen"]:
                failures.append("自定义抽牌按钮未收进自定义牌阵折叠层")
            # R21：移动端正式由底部导航接管聊天入口，叶页也不再恢复 FAB；
            # 桌面 FAB 的留存由本文件后面的 1280px 段继续钉住。
            if landing["fab"] != "none":
                failures.append("移动叶页聊天 FAB 未随底部导航退役")

            page.click("#trQ3")
            page.wait_for_selector(".tarot-grid-three", timeout=10000)
            page.wait_for_timeout(2400)
            cards = page.evaluate("""() => [...document.querySelectorAll(
              '.tarot-grid-three .tarot-card-front .tart')]
              .map(x => { const r = x.getBoundingClientRect();
                return {y: r.y, h: r.height, bottom: r.bottom}; })""")
            print("三牌图区：", cards)
            if len(cards) == 3:
                if max(c["h"] for c in cards) - min(c["h"] for c in cards) > 2:
                    failures.append(f"三牌图区高度不一致：{cards}")
                if max(c["bottom"] for c in cards) - min(c["bottom"] for c in cards) > 12:
                    failures.append(f"三牌图区底边明显不齐：{cards}")
            else:
                failures.append(f"三牌图区数量异常：{cards}")

            page.click(".tarot-grid-three .tarot-meaning summary")
            page.wait_for_timeout(250)
            meaning = page.evaluate("""() => {
              const grid = document.querySelector('.tarot-grid-three');
              const p = document.querySelector('.tarot-meaning-panel');
              const syn = document.querySelector('.tarot-synthesis');
              if (!grid || !p || p.hidden) return {missing: true};
              const gr = grid.getBoundingClientRect(), pr = p.getBoundingClientRect();
              const sr = syn ? syn.getBoundingClientRect() : null;
              return {
                widthRatio: pr.width / gr.width,
                belowGrid: pr.top >= gr.bottom - 1,
                text: p.innerText,
                overlap: sr ? pr.bottom > sr.top : false,
                shareBg: getComputedStyle(document.getElementById('shareTarot')).backgroundImage,
                shareBorder: getComputedStyle(document.getElementById('shareTarot')).borderTopWidth
              };
            }""")
            print("牌义面板：", meaning)
            if meaning.get("missing"):
                failures.append("牌义展开后没有全宽面板")
            else:
                if meaning["widthRatio"] < 0.9 or not meaning["belowGrid"]:
                    failures.append(f"牌义仍不是 grid 后全宽面板：{meaning}")
                # R115 后牌义更凝练；这里只验“不是空壳”，长度阈值不再
                # 把一条完整但少于 30 字的释义误判为缺失。
                if "牌义" not in meaning["text"] or len(meaning["text"]) < 20:
                    failures.append(f"牌义面板正文缺失：{meaning['text']}")
                if meaning["overlap"]:
                    failures.append("牌义面板压住三牌总论")
                if meaning["shareBg"] != "none" or meaning["shareBorder"] != "1px":
                    failures.append(f"分享图仍未降级为次级按钮：{meaning}")

            # 移动端回首页后 FAB 必须继续退役，不能只靠首次 data-view。
            page.click("#viewBack")
            page.wait_for_timeout(180)
            home_fab = page.evaluate(
                "() => getComputedStyle(document.getElementById('recentToggle')).display")
            if home_fab != "none":
                failures.append(f"移动叶页返回首页后聊天 FAB 未继续退役：{home_fab}")

            # 3) 移动端八字主 CTA 全宽且保持触控高。
            page.evaluate("() => showView('bazi')")
            page.wait_for_timeout(180)
            cta = page.evaluate("""() => {
              const b = document.getElementById('submit');
              const f = document.getElementById('form');
              const br = b.getBoundingClientRect(), fr = f.getBoundingClientRect();
              return {bw: br.width, bh: br.height, fw: fr.width,
                      ratio: br.width / fr.width, bottom: br.bottom};
            }""")
            print("八字移动 CTA：", cta)
            if cta["ratio"] < 0.9 or cta["bh"] < 44:
                failures.append(f"八字移动主 CTA 未全宽/触控不足：{cta}")

            # 4) 桌面叶页 FAB 提示默认收起，hover 才展开。
            page.set_viewport_size({"width": 1280, "height": 800})
            page.wait_for_timeout(250)
            tip0 = page.evaluate(
                "() => getComputedStyle(document.querySelector('.recent-toggle-tip')).opacity")
            page.hover("#recentToggle")
            page.wait_for_timeout(220)
            tip1 = page.evaluate(
                "() => getComputedStyle(document.querySelector('.recent-toggle-tip')).opacity")
            print("桌面 FAB 提示：", tip0, "→", tip1)
            if tip0 != "0" or tip1 != "1":
                failures.append(f"桌面 FAB 常驻气泡未收起：{tip0}->{tip1}")
            ctx.close()

            # 5) 深色首访：R172 起不再出现全屏账号墙；游客态直接进店，
            # 深色 ink-hero 同时保持深色而不是白底贴片。
            dctx = browser.new_context(viewport={"width": 390, "height": 844})
            dctx.add_init_script(
                "localStorage.clear();localStorage.setItem('uiTheme','dark');")
            dp = dctx.new_page()
            dp.goto(base + "/", wait_until="networkidle")
            dp.wait_for_timeout(500)
            auth = dp.evaluate("""() => {
              const wall = document.getElementById('authWall');
              const cover = document.getElementById('dailyCover');
              return {
                wallDisplay: wall ? getComputedStyle(wall).display : 'missing',
                wallHidden: wall ? wall.hidden : true,
                guest: localStorage.getItem('xmguest'),
                inert: !!(document.querySelector('.wrap') || {}).inert,
                coverVisible: cover ? cover.getBoundingClientRect().height > 40 : false,
                acctVisible: (() => {
                  const a = document.getElementById('dailyAcct');
                  return a ? a.getBoundingClientRect().height > 20 : false;
                })(),
                inkBg: getComputedStyle(document.querySelector('.ink-hero')).backgroundColor,
                ox: document.documentElement.scrollWidth - document.documentElement.clientWidth
              };
            }""")
            print("深色首访零门槛：", auth)
            if (auth["wallDisplay"] != "none" or not auth["wallHidden"] or
                    auth["guest"] != "1" or auth["inert"] or
                    not auth["coverVisible"] or not auth["acctVisible"] or auth["ox"] != 0):
                failures.append(f"深色首访仍被账号墙/位移阻断：{auth}")
            if auth["inkBg"] != "rgb(53, 46, 51)":
                failures.append(f"深色 ink-hero 仍是白底贴片：{auth['inkBg']}")
            dctx.close()
            browser.close()

            if errors:
                failures.append("页面 JS 错误：" + " | ".join(errors[:3]))
    finally:
        srv.terminate()
        try:
            srv.wait(timeout=5)
        except subprocess.TimeoutExpired:
            srv.kill()

    if failures:
        print("probe_round20_visual_system FAIL")
        for item in failures:
            print(" -", item)
        return 1
    print("probe_round20_visual_system PASS")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
