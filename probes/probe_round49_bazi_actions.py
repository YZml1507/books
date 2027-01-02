#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""R49 八字结果行动层级/能量卡/结构图标回归。

判据：
1. 「聊聊这件事」是唯一聊天入口，位于细看折叠前，不再沉到 tailHook 后。
2. 聊+分享构成第一行动行；盘里小惊喜/年度/K线降权但 id、绑定与 8 件派生钮完整。
3. 能量卡五项事实与依据完整（R214 起默认收进本命小参考），展开后移动/窄屏双列。
4. 表单标题、结果标题、动作、折叠、串座等结构位使用本地 SVG，不押系统 emoji。
"""
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from probe_round29_daily_card import expanded_seed  # noqa: E402
from playwright.sync_api import sync_playwright  # noqa: E402

BASE = "http://127.0.0.1:8891/?view=bazi"
VIEWPORTS = [
    ("desktop", {"width": 1280, "height": 800}),
    ("mobile844", {"width": 390, "height": 844}),
    ("mobile667", {"width": 390, "height": 667}),
    ("narrow568", {"width": 320, "height": 568}),
]

failures = []

with sync_playwright() as pw:
    browser = pw.chromium.launch()
    for label, viewport in VIEWPORTS:
        ctx = browser.new_context(viewport=viewport, service_workers="block")
        ctx.add_init_script(expanded_seed())
        page = ctx.new_page()
        page.goto(BASE)
        page.wait_for_selector("#submit", timeout=10000)
        page.wait_for_timeout(350)

        form_icons = page.evaluate(r"""() => ({
          title: document.querySelector('#view-bazi h2 use')?.getAttribute('href') || '',
          advanced: document.querySelector('#baziAdvanced summary use')?.getAttribute('href') || ''
        })""")
        if form_icons["title"] != "#i-oracle" or form_icons["advanced"] != "#i-sliders":
            failures.append(f"{label} 八字表单结构图标回归：{form_icons}")

        page.select_option("#gender", "女")
        page.evaluate("document.getElementById('baziAdvanced').open = true")
        page.fill("#hour", "19")
        page.fill("#question", "最近感情怎么样？")
        page.evaluate("document.querySelector('#submit').click()")
        page.wait_for_selector(".bazi-result-card", timeout=10000)
        page.wait_for_timeout(350)

        res = page.evaluate(r"""() => {
          const card = document.querySelector('.bazi-result-card');
          const q = s => card.querySelector(s);
          const qa = s => [...card.querySelectorAll(s)];
          const R = e => e ? e.getBoundingClientRect() : null;
          const Y = e => e ? Math.round(e.getBoundingClientRect().top + scrollY) : null;
          const H = e => e ? Math.round(e.getBoundingClientRect().height) : null;
          const chat = q('[data-chat-entry]'), share = q('#shareBazi');
          const rc = R(chat), rs = R(share);
          return {
            ox: document.documentElement.scrollWidth - document.documentElement.clientWidth,
            resultH: H(card),
            energyH: H(q('.energy-card')),
            facts: qa('.energy-item').length,
            basisLen: q('.energy-card .warm-basis')?.textContent.length || 0,
            chatCount: qa('[data-chat-entry]').length,
            chatY: Y(chat), detailY: Y(q('.result-detail-zone')),
            tailY: Y(q('.tail-hook')), brandY: Y(q('.card-brand')),
            brand: q('.card-brand')?.innerText || '',
            rowDelta: rc && rs ? Math.abs(rc.top - rs.top) : 999,
            chatH: rc ? Math.round(rc.height) : 0,
            shareH: rs ? Math.round(rs.height) : 0,
            chatLines: chat ? chat.innerText.split(/\n/).length : 0,
            saCount: qa('#saZone button').length,
            saHidden: q('#saZone')?.hidden,
            saIds: qa('#saZone button').map(b => b.id),
            icons: {
              title: q('h2 use')?.getAttribute('href') || '',
              chat: chat?.querySelector('use')?.getAttribute('href') || '',
              share: share?.querySelector('use')?.getAttribute('href') || '',
              zone: q('#saZoneToggle use')?.getAttribute('href') || '',
              year: q('#shareBaziYear use')?.getAttribute('href') || '',
              kline: q('#shareBaziKline use')?.getAttribute('href') || '',
              plate: q('.plate-fold summary use')?.getAttribute('href') || '',
              kfold: q('.kline-fold summary use')?.getAttribute('href') || '',
              chenggu: q('.chenggu-fold summary use')?.getAttribute('href') || '',
              cross: q('.cross-ref-icon use')?.getAttribute('href') || ''
            },
            emoji: [...(card.innerText || '')].filter(ch => {
              const o = ch.codePointAt(0);
              return (o >= 0x1F000 && o <= 0x1FAFF) || (o >= 0x2600 && o <= 0x27BF);
            }),
            text: card.textContent || ''
          };
        }""")
        print(label, "metrics", json.dumps({
            "resultH": res["resultH"], "energyH": res["energyH"],
            "chatY": res["chatY"], "detailY": res["detailY"],
            "tailY": res["tailY"], "rowDelta": res["rowDelta"],
            "saCount": res["saCount"], "emoji": res["emoji"]
        }, ensure_ascii=False))

        if res["ox"] > 0:
            failures.append(f"{label} 八字结果横向溢出：{res['ox']}")
        if res["chatCount"] != 1 or not (res["chatY"] < res["detailY"] < res["tailY"]):
            failures.append(f"{label} 聊天入口唯一性/落点回归：{res}")
        if res["brand"] != "小满的解忧铺" or not (res["brandY"] > res["tailY"]):
            failures.append(f"{label} 品牌水印未手动保留：{res}")
        if res["rowDelta"] > 2 or res["chatH"] < 44 or res["shareH"] < 44 or res["chatLines"] != 1:
            failures.append(f"{label} 聊/分享第一行动行或触控回归：{res}")
        if res["saCount"] != 8 or not res["saHidden"]:
            failures.append(f"{label} 小惊喜派生件数量/默认折叠回归：{res}")
        for expected in ["shareFortuneDir", "shareGuardian", "shareCrystal", "shareSoulart",
                         "sharePrompt", "shareSoulicon", "shareEmblem", "shareNamecard"]:
            if expected not in res["saIds"]:
                failures.append(f"{label} 派生按钮 {expected} 缺失")
        want_icons = {"title": "#i-oracle", "chat": "#i-chat", "share": "#i-download",
                      "zone": "#i-sparkle", "year": "#i-calendar", "kline": "#i-chart",
                      "plate": "#i-oracle", "kfold": "#i-chart", "chenggu": "#i-scale",
                      "cross": "#i-star"}
        for key, want in want_icons.items():
            if res["icons"].get(key) != want:
                failures.append(f"{label} 结构图标 {key} 回归：{res['icons']}")
        if res["emoji"]:
            failures.append(f"{label} 结果结构/内容仍依赖 emoji：{res['emoji']}")
        if res["facts"] != 5 or res["basisLen"] < 40:
            failures.append(f"{label} 能量卡事实/依据缺失：{res}")
        # R214 起能量卡默认收进「本命小参考」；这里显式展开，仍钉住
        # 展开后的五项事实与窄屏双列高度，而不是把隐藏态零高度误当瘦身。
        page.evaluate("document.querySelector('.energy-fold summary')?.click()")
        page.wait_for_timeout(120)
        energy_open = page.evaluate(r"""() => {
          const card = document.querySelector('.bazi-result-card');
          const items = [...card.querySelectorAll('.energy-item')];
          return {
            fold: !!card.querySelector('.energy-fold'),
            open: !!card.querySelector('.energy-fold')?.open,
            visibleFacts: items.filter(x => x.checkVisibility()).length,
            h: Math.round(card.querySelector('.energy-card').getBoundingClientRect().height)
          };
        }""")
        if not energy_open["fold"] or not energy_open["open"] or energy_open["visibleFacts"] != 5:
            failures.append(f"{label} 本命小参考展开回归：{energy_open}")
        if label in ("mobile844", "mobile667", "narrow568") and energy_open["h"] > 460:
            failures.append(f"{label} 能量卡展开后未降到目标高度：{energy_open}")
        for needle in ["细看小满的逐条推演", "古籍原文依据", "看看你的生辰小卡",
                       "看看你的四柱盘", "排盘坐标与字段原表", "称称你的骨重"]:
            if needle not in res["text"]:
                failures.append(f"{label} 细看内容缺失：{needle}")

        # 主聊天入口真实打开侧栏。
        page.evaluate("document.querySelector('.bazi-result-card [data-chat-entry]').click()")
        page.wait_for_timeout(250)
        chat_open = page.evaluate("document.querySelector('#recentSidebar')?.classList.contains('open')")
        print(label, "chat entry open", chat_open)
        if not chat_open:
            failures.append(f"{label} 聊聊这件事未打开聊天侧栏")
        page.evaluate("document.querySelector('#recentClose')?.click()")
        page.wait_for_timeout(120)

        # 小惊喜仍可键盘展开，8 件派生钮出现；再展开一件验证原链路仍出卡。
        page.evaluate("document.querySelector('#saZoneToggle').focus()")
        page.keyboard.press("Enter")
        page.wait_for_timeout(160)
        zone = page.evaluate(r"""() => {
          const z = document.querySelector('#saZone');
          const t = document.querySelector('#saZoneToggle');
          return {
            hidden: z.hidden,
            expanded: t.getAttribute('aria-expanded'),
            visible: [...z.querySelectorAll('button')].filter(b => b.getBoundingClientRect().height >= 40).length
          };
        }""")
        print(label, "sa zone", json.dumps(zone, ensure_ascii=False))
        if zone["hidden"] or zone["expanded"] != "true" or zone["visible"] != 8:
            failures.append(f"{label} 小惊喜键盘展开回归：{zone}")
        page.evaluate("document.querySelector('#shareFortuneDir').click()")
        page.wait_for_timeout(450)
        fd_open = page.evaluate("!!document.querySelector('#fdCard .fd-card')")
        print(label, "fortune dir card", fd_open)
        if not fd_open:
            failures.append(f"{label} 旺你的方位链路回归")

        ctx.close()
    browser.close()

if failures:
    print("FAILURES:")
    for f in failures:
        print("-", f)
    sys.exit(1)
print("probe_round49_bazi_actions PASS")
