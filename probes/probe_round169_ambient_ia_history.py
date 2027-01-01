#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""probe_round169_ambient_ia_history.py — 第一百六十九轮氛围/入口/历史回看闸。

用户可见口径：
  1. 功能入口保留分色识别，但顶部色条与柔影降噪；慢速 page-glow 仍在。
  2. 「更多玩法」收起时只露 5 个常用入口；展开后 13 个次级入口按
     感情人际/看懂自己/问事求签/解压工具分组，重复的「我的」不占玩法位。
  3. 排盘历史里回看塔罗时，跨天冷启也能拿到真牌面并直接亮正面，
     不再只留牌背。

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

PORT_CANDIDATES = list(range(8930, 8960))
SEED = (
    "localStorage.setItem('xmguest','1');"
    "localStorage.setItem('welcomed','1');"
    "(function(){var d=new Date(),iso=d.getFullYear()+'-'+String(d.getMonth()+1).padStart(2,'0')+'-'+String(d.getDate()).padStart(2,'0');"
    "localStorage.setItem('dailyRevealed:'+iso,'1');})();"
)
EXPECTED_ORDER = [
    "taohua", "hehun", "mochi",
    "xingzuo", "dream", "moodweek", "mantra",
    "qian", "ansb", "oracle", "liuyao",
    "muyu", "qiming",
]


def free_port(p: int) -> bool:
    with socket.socket() as s:
        return s.connect_ex(("127.0.0.1", p)) != 0


def static_checks() -> list[str]:
    failures: list[str] = []
    css = open(os.path.join(ROOT, "web/static/styles.css"), encoding="utf-8").read()
    idx = open(os.path.join(ROOT, "web/static/index.html"), encoding="utf-8").read()
    app = open(os.path.join(ROOT, "web/static/app.js"), encoding="utf-8").read()
    for needle in (
        "animation:pageGlowDriftA 38s ease-in-out infinite alternate;",
        "animation:pageGlowDriftB 48s ease-in-out infinite alternate;",
        "color-mix(in srgb,var(--card-accent,var(--primary)) 9%,var(--card))",
        "color-mix(in srgb,var(--card-accent,var(--primary)) 6%,transparent)",
        ".func-grid > .func-more-btn::after{height:3px; opacity:.42;}",
        ".func-grid.more-open > .func-group-label{",
    ):
        if needle not in css:
            failures.append(f"样式钉扎缺失：{needle}")
    for needle in (
        ">感情与人际</div>", ">看懂自己</div>", ">问事求签</div>", ">解压与工具</div>",
        "还有13个玩法",
    ):
        if needle not in idx:
            failures.append(f"首页分组/数量钉扎缺失：{needle}")
    home = idx.split('id="view-bazi"', 1)[0]
    if 'class="func-card func-entry func-more" data-view="account"' in home:
        failures.append("更多玩法仍含重复的「我的」入口")
    for needle in (
        "'还有13个玩法'",
        "更多玩法，还有 13 个，点开看看",
        "await _ensureTarotManifest();",
        "detailEl.querySelectorAll('.tarot-card-inner')",
    ):
        if needle not in app:
            failures.append(f"app 钉扎缺失：{needle}")
    return failures


def main() -> int:
    failures = static_checks()
    try:
        from playwright.sync_api import sync_playwright
    except ImportError:
        print("probe_round169_ambient_ia_history SKIP-ENV: playwright 未安装")
        return 2
    port = next((p for p in PORT_CANDIDATES if free_port(p)), None)
    if port is None:
        print("probe_round169_ambient_ia_history SKIP-ENV: 无空闲端口")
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
            print("probe_round169_ambient_ia_history SKIP-ENV: 服务未就绪")
            return 2

        with sync_playwright() as pw:
            browser = pw.chromium.launch()
            for width, height, theme in ((390, 844, None), (320, 568, "dark")):
                ctx = browser.new_context(
                    viewport={"width": width, "height": height},
                    service_workers="block", timezone_id="Asia/Shanghai")
                if theme:
                    ctx.add_init_script("localStorage.setItem('uiTheme','dark');" + SEED)
                else:
                    ctx.add_init_script(SEED)
                page = ctx.new_page()
                errors: list[str] = []
                page.on("pageerror", lambda e: errors.append(str(e)))
                page.goto(f"http://127.0.0.1:{port}/", wait_until="load")
                page.wait_for_function("() => typeof showView === 'function'", timeout=15000)
                page.wait_for_timeout(1000)
                state = page.evaluate(
                    """() => {
                      const grid=document.getElementById('funcGrid');
                      const card=grid.querySelector('.func-card:not(.func-more)');
                      const strip=getComputedStyle(card,'::after');
                      const glow=document.querySelector('.page-glow');
                      const before=getComputedStyle(glow,'::before');
                      const after=getComputedStyle(glow,'::after');
                      const btn=document.getElementById('funcMoreBtn');
                      return {
                        stripH:strip.height, stripOpacity:strip.opacity,
                        shadow:getComputedStyle(card).boxShadow,
                        glowA:before.animationName, glowAd:before.animationDuration,
                        glowB:after.animationName, glowBd:after.animationDuration,
                        closedLabels:Array.from(grid.querySelectorAll('.func-group-label')).map(x=>getComputedStyle(x).display),
                        closedCards:Array.from(grid.querySelectorAll('.func-card.func-more')).filter(x=>getComputedStyle(x).display!=='none').length,
                        btnText:btn.innerText.replace(/\\s+/g,' '), btnAria:btn.getAttribute('aria-label'),
                        bottomMine:!!document.querySelector('.bottom-nav-btn[data-bnav="account"]'), themeAttr:document.documentElement.getAttribute('data-theme')
                      };
                    }""")
                print(f"入口收合 {width}/{theme or 'light'}：{state}")
                if state["stripH"] != "3px" or state["stripOpacity"] != "0.42":
                    failures.append(f"{width}/{theme} 顶部色条未降噪：{state}")
                if "6px 16px" not in state["shadow"] or "7px 20px" in state["shadow"]:
                    failures.append(f"{width}/{theme} 功能卡柔影未降噪：{state['shadow']}")
                if (state["glowA"] != "pageGlowDriftA" or state["glowAd"] != "38s" or
                        state["glowB"] != "pageGlowDriftB" or state["glowBd"] != "48s"):
                    failures.append(f"{width}/{theme} 环境光慢漂移丢失：{state}")
                if any(x != "none" for x in state["closedLabels"]) or state["closedCards"] != 0:
                    failures.append(f"{width}/{theme} 收起态分组/次级卡泄漏：{state}")
                if "还有13个玩法" not in state["btnText"] or "还有 13 个" not in state["btnAria"]:
                    failures.append(f"{width}/{theme} 更多玩法数量错误：{state}")
                if not state["bottomMine"]:
                    failures.append(f"{width}/{theme} 底部导航「我的」缺失")
                if (theme == "dark") != (state["themeAttr"] == "dark"):
                    failures.append(f"{width}/{theme} 主题夹具错误：{state['themeAttr']}")

                page.click("#funcMoreBtn")
                page.wait_for_timeout(300)
                opened = page.evaluate(
                    """() => {
                      const grid=document.getElementById('funcGrid');
                      return {
                        order:Array.from(grid.querySelectorAll('.func-card.func-more')).map(x=>x.dataset.view),
                        labels:Array.from(grid.querySelectorAll('.func-group-label')).map(x=>({text:x.textContent.trim(),display:getComputedStyle(x).display})),
                        accountInGrid:!!grid.querySelector('[data-view="account"]'),
                        visible:Array.from(grid.querySelectorAll('.func-card.func-more')).filter(x=>getComputedStyle(x).display!=='none').length,
                        sw:document.documentElement.scrollWidth, iw:innerWidth
                      };
                    }""")
                print(f"入口展开 {width}/{theme or 'light'}：{opened}")
                if opened["order"] != EXPECTED_ORDER:
                    failures.append(f"{width}/{theme} 次级入口顺序错误：{opened['order']}")
                if [x["text"] for x in opened["labels"]] != ["感情与人际", "看懂自己", "问事求签", "解压与工具"] or \
                        any(x["display"] == "none" for x in opened["labels"]):
                    failures.append(f"{width}/{theme} 分组标签错误：{opened['labels']}")
                if opened["accountInGrid"] or opened["visible"] != 13:
                    failures.append(f"{width}/{theme} 我的重复入口/可见数错误：{opened}")
                if opened["sw"] > opened["iw"] + 1:
                    failures.append(f"{width}/{theme} 横向溢出：{opened}")
                if errors:
                    failures.append(f"{width}/{theme} 页面 JS 错误：" + " | ".join(errors[:3]))
                ctx.close()

            # 历史回看：先真实抽一张，reload 后直接进 history（不经过 tarot 视图），
            # 模拟用户跨天/冷启从历史里翻旧牌；manifest 必须由历史详情链路自己确保。
            ctx = browser.new_context(
                viewport={"width": 390, "height": 844}, service_workers="block",
                timezone_id="Asia/Shanghai")
            ctx.add_init_script(SEED)
            page = ctx.new_page()
            errors2: list[str] = []
            page.on("pageerror", lambda e: errors2.append(str(e)))
            page.goto(f"http://127.0.0.1:{port}/", wait_until="load")
            page.wait_for_function("() => typeof showView === 'function'", timeout=15000)
            page.evaluate("() => showView('tarot')")
            page.fill("#tr_question", "工作")
            page.evaluate("() => document.getElementById('trQ1').click()")
            page.wait_for_selector("#trResult .tarot-card-inner.flipped", timeout=15000)
            page.reload(wait_until="load")
            page.wait_for_function("() => typeof showView === 'function'", timeout=15000)
            page.evaluate("() => { TAROT_MANIFEST = null; _tarotMfP = null; }")
            manifest_before = page.evaluate("() => !!TAROT_MANIFEST")
            page.evaluate("() => showView('history')")
            page.wait_for_selector("#historyList .ph-item[data-type='tarot'] .ph-open", timeout=10000)
            page.click("#historyList .ph-item[data-type='tarot'] .ph-open")
            page.wait_for_selector("#historyDetail:not([hidden]) .tarot-card-inner.flipped", timeout=10000)
            hist = page.evaluate(
                """() => {
                  const d=document.getElementById('historyDetail');
                  const inners=Array.from(d.querySelectorAll('.tarot-card-inner'));
                  const imgs=Array.from(d.querySelectorAll('.tarot-card-front img')).map(x=>x.getAttribute('src')||'');
                  return {
                    manifestBefore:null,
                    flipped:inners.filter(x=>x.classList.contains('flipped')).length,
                    total:inners.length,
                    imgs:imgs,
                    text:d.innerText.slice(0,300)
                  };
                }""")
            hist["manifestBefore"] = manifest_before
            print(f"历史塔罗回看：{hist}")
            if hist["manifestBefore"] is not False:
                failures.append(f"历史回看冷启夹具未清空 manifest：{hist}")
            if hist["total"] < 1 or hist["flipped"] != hist["total"]:
                failures.append(f"历史详情塔罗未直接亮正面：{hist}")
            if not hist["imgs"] or any("/static/tarot/" not in x or "card-back" in x for x in hist["imgs"]):
                failures.append(f"历史详情塔罗未走真牌面：{hist['imgs']}")
            if errors2:
                failures.append("历史链路 JS 错误：" + " | ".join(errors2[:3]))
            ctx.close()
            browser.close()
    finally:
        srv.terminate()
        try:
            srv.wait(timeout=8)
        except Exception:
            srv.kill()

    if failures:
        print("probe_round169_ambient_ia_history FAIL:")
        for f in failures:
            print(" -", f)
        return 1
    print("probe_round169_ambient_ia_history PASS: 哑光入口/环境光/13入口分组/历史塔罗亮牌达标")
    return 0


if __name__ == "__main__":
    sys.exit(main())
