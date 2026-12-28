#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""R50 古籍读书工作台首层/证据/书目回归。

判据：
1. 9 个一级页签和 3 个读书子页签契约仍在，tab 语义与方向键可用；
   移动/窄屏首层不占三行，320px 查询框与搜一下完整落在底部导航前。
2. 高级筛选默认折叠但字段/Enter 链不删；长证据默认视觉收低，
   textContent 一字不删，键盘可展开/收起。
3. 47 部书目按类目分组，默认展开命理，首张书卡仍回填 bswork 并跳入读书结构。
"""
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from probe_round29_daily_card import expanded_seed  # noqa: E402
from playwright.sync_api import sync_playwright  # noqa: E402

BASE = "http://127.0.0.1:8891/?view=read"
VIEWPORTS = [
    ("desktop", {"width": 1280, "height": 800}),
    ("mobile844", {"width": 390, "height": 844}),
    ("mobile667", {"width": 390, "height": 667}),
    ("narrow568", {"width": 320, "height": 568}),
]
TAB_LABELS = ["检索", "研究", "定位", "比对", "书目", "线程", "读书", "对照", "概念"]
TAB_IDS = ["rsec-search", "rsec-research", "rsec-addr", "rsec-compare", "rsec-works",
           "rsec-threads", "rsec-bookstudy", "rsec-cw", "rsec-concept"]

failures = []

with sync_playwright() as pw:
    browser = pw.chromium.launch()
    for label, viewport in VIEWPORTS:
        ctx = browser.new_context(viewport=viewport, service_workers="block")
        ctx.add_init_script(expanded_seed())
        page = ctx.new_page()
        js_errors = []
        page.on("pageerror", lambda e: js_errors.append(str(e)))
        page.goto(BASE, wait_until="domcontentloaded")
        page.wait_for_selector(".read-main-tabs", timeout=10000)
        page.wait_for_timeout(350)

        initial = page.evaluate(r"""() => {
          const q = s => document.querySelector(s);
          const qa = s => [...document.querySelectorAll(s)];
          const R = e => e ? e.getBoundingClientRect() : null;
          const tabs = qa('.read-main-tabs > .rtab');
          const btn = R(q('#searchBtn')), inp = R(q('#rq')), nav = R(q('.bottom-nav'));
          return {
            ox: document.documentElement.scrollWidth - document.documentElement.clientWidth,
            tabLabels: tabs.map(b => b.innerText.trim()),
            tabCount: tabs.length,
            tabsH: Math.round(R(q('.read-main-tabs')).height),
            tabRoles: tabs.every(b => b.getAttribute('role') === 'tab'),
            listRole: q('.read-main-tabs')?.getAttribute('role'),
            selectedCount: tabs.filter(b => b.getAttribute('aria-selected') === 'true').length,
            inactiveTabindex: tabs.filter(b => b.getAttribute('aria-selected') !== 'true')
              .every(b => b.getAttribute('tabindex') === '-1'),
            panels: qa('.rsec[role="tabpanel"]').length,
            subtabRoles: qa('.read-sub-tabs > .rtab').every(b => b.getAttribute('role') === 'tab'),
            inputW: inp ? Math.round(inp.width) : 0,
            tabsW: q('.read-main-tabs')?.clientWidth || 0,
            btnH: btn ? Math.round(btn.height) : 0,
            btnBottom: btn ? Math.round(btn.bottom) : null,
            navTop: nav && nav.height ? Math.round(nav.top) : null,
            advOpen: q('.read-advanced')?.open,
            advFilterVisible: !!q('#rlayer')?.checkVisibility(),
            titleIcon: q('#view-read h2 use')?.getAttribute('href') || '',
            searchIcon: q('#searchBtn use')?.getAttribute('href') || '',
            advIcon: q('.read-advanced summary use')?.getAttribute('href') || '',
            emoji: [...(q('#view-read').innerText || '')].filter(ch => {
              const o = ch.codePointAt(0);
              return (o >= 0x1F000 && o <= 0x1FAFF) || (o >= 0x2600 && o <= 0x27BF);
            })
          };
        }""")
        print(label, "initial", json.dumps(initial, ensure_ascii=False))
        if initial["ox"] > 0:
            failures.append(f"{label} 古籍首层横向溢出：{initial['ox']}")
        if initial["tabLabels"] != TAB_LABELS or initial["tabCount"] != 9:
            failures.append(f"{label} 一级页签短标签/数量回归：{initial}")
        if not initial["tabRoles"] or initial["listRole"] != "tablist" or \
                initial["selectedCount"] != 1 or not initial["inactiveTabindex"] or \
                initial["panels"] != 9 or not initial["subtabRoles"]:
            failures.append(f"{label} tabs ARIA 语义回归：{initial}")
        if label in ("mobile844", "mobile667", "narrow568") and initial["tabsH"] > 100:
            failures.append(f"{label} 一级页签未收成两行：{initial['tabsH']}")
        if initial["inputW"] < initial["tabsW"] - 2:
            failures.append(f"{label} 查询词未独占第一层：{initial}")
        if initial["btnH"] < 44 or initial["advOpen"] or initial["advFilterVisible"]:
            failures.append(f"{label} 搜索钮触控/高级筛选默认折叠回归：{initial}")
        if label == "narrow568" and initial["navTop"] and initial["btnBottom"] > initial["navTop"] - 2:
            failures.append(f"{label} 搜一下未完整落在底部导航前：{initial}")
        if (initial["titleIcon"], initial["searchIcon"], initial["advIcon"]) != ("#i-book", "#i-search", "#i-sliders"):
            failures.append(f"{label} 古籍结构图标回归：{initial}")
        if initial["emoji"]:
            failures.append(f"{label} 古籍首层仍依赖系统 emoji：{initial['emoji']}")

        # W3C 方向键：右移自动激活研究，左移回检索；roving tabindex 同步。
        page.evaluate("document.querySelector('#rtab-search').focus()")
        page.keyboard.press("ArrowRight")
        page.wait_for_timeout(120)
        key_nav = page.evaluate(r"""() => ({
          active: document.querySelector('.rsec.active')?.id,
          focus: document.activeElement?.id,
          selected: document.querySelector('#rtab-research')?.getAttribute('aria-selected'),
          tabindex: document.querySelector('#rtab-research')?.getAttribute('tabindex')
        })""")
        if key_nav != {"active": "rsec-research", "focus": "rtab-research", "selected": "true", "tabindex": "0"}:
            failures.append(f"{label} 主 tabs 方向键右移回归：{key_nav}")
        page.keyboard.press("ArrowLeft")
        page.wait_for_timeout(100)
        back_nav = page.evaluate(r"""() => ({
          active: document.querySelector('.rsec.active')?.id,
          focus: document.activeElement?.id
        })""")
        if back_nav != {"active": "rsec-search", "focus": "rtab-search"}:
            failures.append(f"{label} 主 tabs 方向键左移回归：{back_nav}")

        # 九个面板契约仍逐一点得开（data-rsec 不改）。
        tab_states = []
        for sec in TAB_IDS:
            page.evaluate("document.querySelector('.rtab[data-rsec=\"%s\"]').click()" % sec)
            page.wait_for_timeout(40)
            tab_states.append(page.evaluate("document.querySelector('.rsec.active')?.id"))
        if tab_states != TAB_IDS:
            failures.append(f"{label} 九个一级页签面板切换回归：{tab_states}")

        # 回到检索，跑同一查询。长证据视觉收低但 textContent 完整。
        page.evaluate("document.querySelector('.rtab[data-rsec=\"rsec-search\"]').click()")
        page.fill("#rq", "無爲")
        page.keyboard.press("Enter")
        page.wait_for_selector("#searchResult .ev-item", timeout=15000)
        page.wait_for_timeout(220)
        hits = page.evaluate(r"""() => {
          const items = [...document.querySelectorAll('#searchResult .ev-item')];
          const R = e => e ? e.getBoundingClientRect() : null;
          return {
            ox: document.documentElement.scrollWidth - document.documentElement.clientWidth,
            count: items.length,
            resultH: Math.round(R(document.querySelector('#searchResult')).height),
            toggles: [...document.querySelectorAll('#searchResult [data-ev-toggle]')].length,
            longHeights: items.filter(e => e.querySelector('[data-ev-toggle]'))
              .map(e => Math.round(R(e).height)),
            longLens: items.filter(e => e.querySelector('[data-ev-toggle]'))
              .map(e => e.querySelector('.ev-text')?.textContent.length || 0),
            fullLen: items.reduce((n, e) => n + (e.querySelector('.ev-text')?.textContent.length || 0), 0),
            disclosure: items.filter(e => e.querySelector('.ev-disc')).length,
            meta: items.length ? items[0].querySelector('.ev-meta')?.innerText || '' : ''
          };
        }""")
        print(label, "search", json.dumps(hits, ensure_ascii=False))
        if hits["ox"] > 0 or hits["count"] != 10 or hits["toggles"] < 3:
            failures.append(f"{label} 检索命中/长证据开关数量回归：{hits}")
        if hits["fullLen"] < 3900 or not any(n > 850 for n in hits["longLens"]):
            failures.append(f"{label} 长证据 textContent 被截断：{hits}")
        if max(hits["longHeights"] or [999]) > 285:
            failures.append(f"{label} 长证据默认未视觉收低：{hits}")
        if label in ("mobile844", "mobile667") and hits["resultH"] > 2500:
            failures.append(f"{label} 检索结果移动高度回归：{hits}")
        if label == "narrow568" and hits["resultH"] > 2700:
            failures.append(f"{label} 检索结果窄屏高度回归：{hits}")
        if "老子" not in hits["meta"] or hits["disclosure"] < 0:
            failures.append(f"{label} 检索出处行回归：{hits}")

        before_h = page.evaluate("document.querySelector('#searchResult .ev-item:has([data-ev-toggle])').getBoundingClientRect().height")
        before_len = page.evaluate("document.querySelector('#searchResult .ev-item:has([data-ev-toggle]) .ev-text').textContent.length")
        page.evaluate("document.querySelector('#searchResult [data-ev-toggle]').focus()")
        page.keyboard.press("Enter")
        page.wait_for_timeout(160)
        expanded = page.evaluate(r"""() => {
          const item = document.querySelector('#searchResult .ev-item:has([data-ev-toggle])');
          const btn = item.querySelector('[data-ev-toggle]');
          return {
            open: item.classList.contains('ev-open'), aria: btn.getAttribute('aria-expanded'),
            text: btn.innerText, h: Math.round(item.getBoundingClientRect().height),
            len: item.querySelector('.ev-text').textContent.length
          };
        }""")
        if not expanded["open"] or expanded["aria"] != "true" or "收起" not in expanded["text"] or \
                expanded["h"] <= before_h + 200 or expanded["len"] != before_len:
            failures.append(f"{label} 长证据键盘展开回归：before={before_h}/{before_len} after={expanded}")
        page.keyboard.press("Enter")
        page.wait_for_timeout(120)
        collapsed = page.evaluate(r"""() => {
          const item = document.querySelector('#searchResult .ev-item:has([data-ev-toggle])');
          const btn = item.querySelector('[data-ev-toggle]');
          return {open: item.classList.contains('ev-open'), text: btn.innerText,
                  len: item.querySelector('.ev-text').textContent.length};
        }""")
        if collapsed["open"] or "读全段" not in collapsed["text"] or collapsed["len"] != before_len:
            failures.append(f"{label} 长证据收起/原文保持回归：{collapsed}")

        # 高级筛选可键盘打开，字段原 id 仍在并可填。
        page.evaluate("document.querySelector('.read-advanced summary').focus()")
        page.keyboard.press("Enter")
        page.wait_for_timeout(100)
        adv = page.evaluate(r"""() => ({
          open: document.querySelector('.read-advanced')?.open,
          layerVisible: !!document.querySelector('#rlayer')?.checkVisibility(),
          workVisible: !!document.querySelector('#rwork')?.checkVisibility()
        })""")
        if not adv["open"] or not adv["layerVisible"] or not adv["workVisible"]:
            failures.append(f"{label} 高级筛选键盘展开回归：{adv}")

        # 书目：47 部全在 DOM，类目分组默认只开命理，第一张可见书卡链路保留。
        page.evaluate("document.querySelector('.rtab[data-rsec=\"rsec-works\"]').click()")
        page.evaluate("document.querySelector('#worksBtn').click()")
        page.wait_for_selector("#worksResult .work-card", timeout=15000)
        page.wait_for_timeout(220)
        works = page.evaluate(r"""() => {
          const q = s => document.querySelector(s), qa = s => [...document.querySelectorAll(s)];
          const R = e => e ? e.getBoundingClientRect() : null;
          const groups = qa('#worksResult .work-group');
          const first = q('#worksResult .work-card');
          return {
            ox: document.documentElement.scrollWidth - document.documentElement.clientWidth,
            cards: qa('#worksResult .work-card').length,
            groups: groups.length,
            openGroups: groups.filter(g => g.open).length,
            firstGroup: groups[0]?.querySelector('summary')?.innerText || '',
            openGroup: groups.find(g => g.open)?.querySelector('summary')?.innerText || '',
            resultH: Math.round(R(q('#worksResult')).height),
            firstVisible: first ? R(first).height > 40 && R(first).width > 100 : false,
            firstTitle: first?.querySelector('h3')?.innerText || '',
            firstText: first?.innerText || '',
            closedCards: groups.filter(g => !g.open)
              .reduce((n, g) => n + g.querySelectorAll('.work-card').length, 0),
            emoji: [...(q('#worksResult').innerText || '')].filter(ch => {
              const o = ch.codePointAt(0);
              return (o >= 0x1F000 && o <= 0x1FAFF) || (o >= 0x2600 && o <= 0x27BF);
            })
          };
        }""")
        print(label, "works", json.dumps(works, ensure_ascii=False))
        if works["ox"] > 0 or works["cards"] != 47 or works["groups"] < 10 or works["openGroups"] != 1:
            failures.append(f"{label} 书目数量/分组回归：{works}")
        if not works["openGroup"].startswith("命理") or not works["firstVisible"]:
            failures.append(f"{label} 默认展开命理/首张可见卡回归：{works}")
        if works["closedCards"] <= 0:
            failures.append(f"{label} 关闭类目中的书目被删除而非折叠：{works}")
        if "段" not in works["firstText"] or "可定位" not in works["firstText"]:
            failures.append(f"{label} 书卡段落/定位信息缺失：{works}")
        if label in ("mobile844", "mobile667", "narrow568") and works["resultH"] > 1900:
            failures.append(f"{label} 书目移动高度回归：{works}")
        if works["emoji"]:
            failures.append(f"{label} 书目仍依赖系统 emoji：{works['emoji']}")

        first_id = page.evaluate("document.querySelector('#worksResult .work-card')?.dataset.work || ''")
        page.evaluate("document.querySelector('#worksResult .work-card').click()")
        page.wait_for_timeout(500)
        jump = page.evaluate(r"""() => ({
          work: document.querySelector('#bswork')?.value || '',
          tab: document.querySelector('.rsec.active')?.id,
          structure: document.querySelector('#bsStructure')?.classList.contains('active'),
          hint: document.querySelector('#bswork_hint')?.innerText || ''
        })""")
        print(label, "jump", json.dumps(jump, ensure_ascii=False))
        if not first_id or jump["work"] != first_id or jump["tab"] != "rsec-bookstudy" or not jump["structure"]:
            failures.append(f"{label} 书卡回填/跳读结构回归：first={first_id} jump={jump}")

        # 读书子页同级方向键也走同一 W3C tabs 键盘链。
        page.evaluate("document.querySelector('#rtab-bs-structure').focus()")
        page.keyboard.press("ArrowRight")
        page.wait_for_timeout(100)
        sub_nav = page.evaluate(r"""() => ({
          focus: document.activeElement?.id,
          chapter: document.querySelector('#bsChapter')?.classList.contains('active'),
          selected: document.querySelector('#rtab-bs-chapter')?.getAttribute('aria-selected')
        })""")
        if sub_nav != {"focus": "rtab-bs-chapter", "chapter": True, "selected": "true"}:
            failures.append(f"{label} 读书子 tabs 方向键回归：{sub_nav}")

        if js_errors:
            failures.append(f"{label} 页面 JS 错误：{js_errors[:2]}")
        ctx.close()
    browser.close()

if failures:
    print("FAILURES:")
    for f in failures:
        print("-", f)
    sys.exit(1)
print("probe_round50_reading_workspace PASS")
