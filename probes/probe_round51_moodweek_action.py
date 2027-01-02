#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""R51 心情周记行动化/回顾层/本地图标回归。

判据：
1. 空态不再渲染空月历壳；四档心情就地可记，320px 第一行动作完整落在底部导航前。
2. 记录写回同一个 mood:<today> 键，选中态/焦点/首页心情行同步，周判词即时更新。
3. 有记录时月历收进默认关闭的 details，DOM/翻页/点格数据不删，展开后回看可用。
4. 标题、罐子、心情脸、统计、旺运、往期与生成周记卡不再依赖系统 emoji。
"""
import json
import sys
from datetime import date
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from probe_round29_daily_card import expanded_seed  # noqa: E402
from playwright.sync_api import sync_playwright  # noqa: E402

BASE = "http://127.0.0.1:8891/?view=moodweek"
VIEWPORTS = [
    ("desktop", {"width": 1280, "height": 800}),
    ("mobile844", {"width": 390, "height": 844}),
    ("mobile667", {"width": 390, "height": 667}),
    ("narrow568", {"width": 320, "height": 568}),
]

failures = []


def seeded_moods():
    return expanded_seed() + r"""
(() => {
  const pad = n => String(n).padStart(2, '0');
  const now = new Date();
  for (const [off, m] of [[6,0],[5,1],[4,2],[3,2],[2,3],[1,0]]) {
    const d = new Date(now); d.setDate(d.getDate() - off);
    localStorage.setItem('mood:' + d.getFullYear() + '-' + pad(d.getMonth() + 1) + '-' + pad(d.getDate()), String(m));
  }
  localStorage.setItem('moodjar:total', '12');
})();
"""


def mood_state_js():
    return r"""() => {
      const q = s => document.querySelector(s);
      const qa = s => [...document.querySelectorAll(s)];
      const R = e => e ? e.getBoundingClientRect() : null;
      const first = q('.mw-mood-b');
      const nav = R(q('.bottom-nav'));
      return {
        ox: document.documentElement.scrollWidth - document.documentElement.clientWidth,
        cardH: Math.round(R(q('#view-moodweek .card'))?.height || 0),
        pickerCount: qa('.mw-mood-b').length,
        pickerSvgs: qa('.mw-mood-b svg').length,
        pickerHeights: qa('.mw-mood-b').map(b => Math.round(b.getBoundingClientRect().height)),
        firstPickerBottom: first ? Math.round(first.getBoundingClientRect().bottom) : null,
        navTop: nav && nav.height ? Math.round(nav.top) : null,
        monthExists: !!q('.mw-month-fold'),
        monthOpen: !!q('.mw-month-fold')?.open,
        monthSummary: q('.mw-month-fold > summary')?.innerText || '',
        calDomLen: q('.mw-cal')?.textContent.length || 0,
        calVisible: !!q('.mw-cal')?.checkVisibility(),
        main: q('.mw-main-line')?.textContent || '',
        mainBeforeMonth: !q('.mw-month-fold') || !!(q('.mw-main') && q('.mw-month-fold') &&
          (q('.mw-main').compareDocumentPosition(q('.mw-month-fold')) & Node.DOCUMENT_POSITION_FOLLOWING)),
        icons: {
          title: q('#view-moodweek h2 use')?.getAttribute('href') || '',
          share: q('#moodWeekShare use')?.getAttribute('href') || '',
          empty: q('.mw-main-empty use')?.getAttribute('href') || '',
          luck: q('.ck-wl use')?.getAttribute('href') || ''
        },
        emoji: [...(q('#view-moodweek').innerText || '')].filter(ch => {
          const o = ch.codePointAt(0);
          return (o >= 0x1F000 && o <= 0x1FAFF) || (o >= 0x2600 && o <= 0x27BF);
        })
      };
    }"""


with sync_playwright() as pw:
    browser = pw.chromium.launch()
    for label, viewport in VIEWPORTS:
        ctx = browser.new_context(viewport=viewport, service_workers="block")
        ctx.add_init_script(expanded_seed())
        page = ctx.new_page()
        js_errors = []
        page.on("pageerror", lambda e: js_errors.append(str(e)))
        page.goto(BASE, wait_until="domcontentloaded")
        page.wait_for_selector(".mw-mood-picker", timeout=10000)
        page.wait_for_timeout(300)
        initial = page.evaluate(mood_state_js())
        print(label, "empty", json.dumps(initial, ensure_ascii=False))
        if initial["ox"] > 0:
            failures.append(f"{label} moodweek 横向溢出：{initial['ox']}")
        if initial["pickerCount"] != 4 or initial["pickerSvgs"] != 4:
            failures.append(f"{label} 就地心情选择/本地脸图标缺失：{initial}")
        if min(initial["pickerHeights"]) < 44:
            failures.append(f"{label} 心情选择触控高度不足：{initial['pickerHeights']}")
        if initial["monthExists"]:
            failures.append(f"{label} 完全空态仍渲染空月历壳：{initial['monthSummary']}")
        if (initial["icons"]["title"], initial["icons"]["share"], initial["icons"]["empty"], initial["icons"]["luck"]) != \
                ("#i-book", "#i-download", "#i-jar", "#i-sparkle"):
            failures.append(f"{label} moodweek 结构图标回归：{initial['icons']}")
        if initial["emoji"]:
            failures.append(f"{label} moodweek 仍依赖系统 emoji：{initial['emoji']}")
        if label == "narrow568" and initial["navTop"] and \
                initial["firstPickerBottom"] > initial["navTop"] - 2:
            failures.append(f"{label} 第一行心情动作未完整落在底部导航前：{initial}")

        # 键盘 Enter 就地记录今天；写回同一个 mood:<date>，焦点回到同档。
        page.evaluate("document.querySelector('.mw-mood-b[data-m=\"2\"]').focus()")
        page.keyboard.press("Enter")
        page.wait_for_timeout(350)
        after = page.evaluate(r"""() => {
          const d = new Date();
          const dk = d.getFullYear() + '-' + String(d.getMonth() + 1).padStart(2, '0') + '-' + String(d.getDate()).padStart(2, '0');
          const b = document.querySelector('.mw-mood-b[data-m="2"]');
          return {
            stored: localStorage.getItem('mood:' + dk),
            on: !!b?.classList.contains('on'),
            pressed: b?.getAttribute('aria-pressed'),
            focus: document.activeElement?.getAttribute('data-m'),
            main: document.querySelector('.mw-main-line')?.textContent || '',
            monthExists: !!document.querySelector('.mw-month-fold'),
            monthOpen: !!document.querySelector('.mw-month-fold')?.open,
            homeSvgs: document.querySelectorAll('#moodRow .mood-b svg').length,
            ox: document.documentElement.scrollWidth - document.documentElement.clientWidth
          };
        }""")
        print(label, "after-record", json.dumps(after, ensure_ascii=False))
        if (after["stored"], after["on"], after["pressed"], after["focus"]) != ("2", True, "true", "2"):
            failures.append(f"{label} 就地记录写键/选中/焦点回归：{after}")
        if "这周多是" not in after["main"] or not after["monthExists"] or after["monthOpen"]:
            failures.append(f"{label} 记录后周判词或月历折叠状态回归：{after}")
        if after["homeSvgs"] != 4:
            failures.append(f"{label} 首页心情行未同步成本地 SVG：{after}")
        if after["ox"] > 0:
            failures.append(f"{label} 记录后横向溢出：{after['ox']}")
        if js_errors:
            failures.append(f"{label} moodweek JS 错误：{js_errors}")
        ctx.close()

    # 有记录种子：主判词先于月历回顾，月历默认折叠但 DOM 完整；展开/翻月不丢状态。
    ctx = browser.new_context(viewport={"width": 390, "height": 844}, service_workers="block")
    ctx.add_init_script(seeded_moods())
    page = ctx.new_page()
    js_errors = []
    page.on("pageerror", lambda e: js_errors.append(str(e)))
    page.goto(BASE, wait_until="domcontentloaded")
    page.wait_for_selector(".mw-month-fold", timeout=10000)
    page.wait_for_timeout(300)
    seeded = page.evaluate(mood_state_js())
    print("seeded", json.dumps(seeded, ensure_ascii=False))
    if not seeded["mainBeforeMonth"] or "这周多是" not in seeded["main"]:
        failures.append(f"seeded 主判词未先于月历回顾：{seeded}")
    if seeded["monthOpen"] or seeded["calVisible"] or seeded["calDomLen"] < 50:
        failures.append(f"seeded 月历默认折叠/DOM 完整回归：{seeded}")
    if "记下" not in seeded["monthSummary"] or "天" not in seeded["monthSummary"]:
        failures.append(f"seeded 月历摘要信息 scent 缺失：{seeded['monthSummary']}")
    if seeded["emoji"]:
        failures.append(f"seeded moodweek 仍依赖系统 emoji：{seeded['emoji']}")

    page.locator(".mw-month-fold > summary").click()
    page.wait_for_timeout(100)
    opened = page.evaluate(r"""() => ({
      open: document.querySelector('.mw-month-fold')?.open,
      visible: !!document.querySelector('.mw-cal')?.checkVisibility(),
      hits: document.querySelectorAll('.mw-cal-cell.hit').length
    })""")
    if not opened["open"] or not opened["visible"] or opened["hits"] < 1:
        failures.append(f"seeded 月历展开/记录格回归：{opened}")
    page.evaluate("document.querySelector('.mw-nav').click()")
    page.wait_for_timeout(200)
    prev = page.evaluate(r"""() => ({
      open: document.querySelector('.mw-month-fold')?.open,
      title: document.querySelector('.mw-month-t')?.textContent || '',
      navs: document.querySelectorAll('.mw-nav').length
    })""")
    print("seeded-prev", json.dumps(prev, ensure_ascii=False))
    today = date.today()
    prev_y, prev_m = (today.year - 1, 12) if today.month == 1 else (today.year, today.month - 1)
    if not prev["open"] or f"{prev_y} 年 {prev_m} 月" not in prev["title"] or prev["navs"] != 2:
        failures.append(f"seeded 月历翻月状态回归：{prev}")
    try:
        with page.expect_download(timeout=8000) as download_wait:
            page.locator("#moodWeekShare").click()
        download = download_wait.value
        if "心情周记" not in download.suggested_filename:
            failures.append(f"seeded 周记卡文件名回归：{download.suggested_filename}")
    except Exception as exc:
        failures.append(f"seeded 生成周记卡未触发下载：{exc}")
    if js_errors:
        failures.append(f"seeded moodweek JS 错误：{js_errors}")
    ctx.close()
    browser.close()

if failures:
    print("probe_round51_moodweek_action FAIL")
    for x in failures:
        print(" -", x)
    raise SystemExit(1)
print("probe_round51_moodweek_action PASS")
