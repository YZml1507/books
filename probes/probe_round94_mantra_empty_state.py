#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""R94 咒语册空态降噪回归。

判据：
1. 待收空格只保留装饰位置感：无重复教学文字、`aria-hidden=true`、本地 SVG 心形。
2. 集中教学只有一句，且在 DOM/视觉上位于空格前；320×568 首屏完整可见。
3. ≤360px 空格仍两列三行，实句仍整行；1 句/6 句状态不回流旧版重复文案。
4. 「今日念一遍」仍收藏今日句并减少空格；复制/删除/存储键、40 上限不动。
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

VPS = (
    ("narrow320", {"width": 320, "height": 568}, "", "no-preference"),
    ("mobile390", {"width": 390, "height": 844}, "", "no-preference"),
    ("desktop1280", {"width": 1280, "height": 800}, "", "no-preference"),
    ("dark390", {"width": 390, "height": 844}, "dark", "no-preference"),
    ("reduced390", {"width": 390, "height": 844}, "", "reduce"),
)
SEEDED1 = ("localStorage.setItem('mantraFav',JSON.stringify(["
           "{t:'心乱的时候，先把手边这件小事做完',d:'2026-12-28',ts:1}]))")
SEEDED6 = ("localStorage.setItem('mantraFav',JSON.stringify(["
           "{t:'第一句',d:'2026-12-23',ts:1},{t:'第二句',d:'2026-12-24',ts:2},"
           "{t:'第三句',d:'2026-12-25',ts:3},{t:'第四句',d:'2026-12-26',ts:4},"
           "{t:'第五句',d:'2026-12-27',ts:5},{t:'第六句',d:'2026-12-28',ts:6}]))")


def seed(theme="", extra=""):
    js = "localStorage.setItem('xmguest','1');localStorage.setItem('welcomed','1');" + extra
    if theme:
        js += "localStorage.setItem('uiTheme','%s');" % theme
    return js


def main() -> int:
    try:
        from playwright.sync_api import sync_playwright
    except ImportError:
        print("probe_round94_mantra_empty_state SKIP-ENV: playwright 未安装")
        return 2
    app_port = next((p for p in range(9596, 9630) if free_port(p)), None)
    if app_port is None:
        print("probe_round94_mantra_empty_state SKIP-ENV: 无空闲端口")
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
            print("probe_round94_mantra_empty_state SKIP-ENV: 服务未就绪")
            return 2
        base = f"http://127.0.0.1:{app_port}"

        audit_js = r"""() => {
          const q=s=>document.querySelector(s),qa=s=>[...document.querySelectorAll(s)];
          const R=e=>{const r=e.getBoundingClientRect();return{x:+r.x.toFixed(1),y:+r.y.toFixed(1),b:+r.bottom.toFixed(1),h:+r.height.toFixed(1),w:+r.width.toFixed(1)}};
          const nav=q('.bottom-nav'),navTop=nav?nav.getBoundingClientRect().top:innerHeight;
          const blanks=qa('.mb-blank');
          const hint=q('.mb-hint'),grid=q('.mb-grid');
          const body=q('#mantraBookBody');
          return {
            ox:document.documentElement.scrollWidth-document.documentElement.clientWidth,
            navTop:+navTop.toFixed(1),bodyH:document.body.scrollHeight,
            text:(body?.innerText||'').replace(/\s+/g,' '),
            teachCount:((body?.innerText||'').match(/咒语旁/g)||[]).length,
            blankCount:blanks.length,
            blanks:blanks.map(e=>({...R(e),text:e.innerText,aria:e.getAttribute('aria-hidden'),
              href:e.querySelector('use')?.getAttribute('href')||'',clickable:!!e.closest('button,a,[role="button"]')})),
            rows:[...new Set(blanks.map(e=>Math.round(e.getBoundingClientRect().y)))],
            xs:[...new Set(blanks.map(e=>Math.round(e.getBoundingClientRect().x)))],
            hint:hint?{...R(hint),text:hint.innerText,domBeforeGrid:!!(grid&&hint.compareDocumentPosition(grid)&Node.DOCUMENT_POSITION_FOLLOWING)}:null,
            realCount:qa('.mb-cell:not(.mb-blank)').length,
            realWidths:qa('.mb-cell:not(.mb-blank)').map(e=>e.getBoundingClientRect().width),
            gridW:grid?grid.getBoundingClientRect().width:0,
            today:q('[data-mb="today"]')?.checkVisibility()||false
          };
        }"""

        with sync_playwright() as pw:
            browser = pw.chromium.launch()
            for label, vp, theme, motion in VPS:
                ctx = browser.new_context(
                    viewport=vp, service_workers="block", reduced_motion=motion)
                ctx.add_init_script(seed(theme))
                page = ctx.new_page()
                errors: list[str] = []
                page.on("pageerror", lambda e: errors.append(str(e)))
                page.goto(base + "/?view=mantra", wait_until="domcontentloaded")
                page.wait_for_selector("#mantraBookBody .mb-blank", timeout=8000)
                d = page.evaluate(audit_js)
                print(label, json.dumps(d, ensure_ascii=False))
                if d["ox"] > 0:
                    failures.append(f"{label} 横向溢出 {d['ox']}")
                if not d["today"] or d["blankCount"] != 6:
                    failures.append(f"{label} 空册基础结构缺失：{d}")
                if d["teachCount"] != 1 or "待 收" in d["text"] or "待　收" in d["text"]:
                    failures.append(f"{label} 重复教学/待收文案回流：{d['text']}")
                if any(x["text"] or x["aria"] != "true" or x["href"] != "#i-heart" or x["clickable"]
                       for x in d["blanks"]):
                    failures.append(f"{label} 空格不是安静本地装饰：{d['blanks']}")
                if not d["hint"] or not d["hint"]["domBeforeGrid"] or \
                        not d["blanks"] or d["hint"]["b"] > d["blanks"][0]["y"] + 1:
                    failures.append(f"{label} 集中教学未在空格前：{d['hint']} {d['blanks'][:1]}")
                if vp["width"] == 320:
                    if len(d["rows"]) != 3 or len(d["xs"]) != 2:
                        failures.append(f"320 空格未保持两列三行：rows={d['rows']} xs={d['xs']}")
                    if d["hint"]["b"] >= d["navTop"]:
                        failures.append(f"320 首屏教学仍被底部导航切断：{d['hint']} nav={d['navTop']}")
                    if d["blanks"][0]["h"] < 44 or d["blanks"][0]["h"] > 64:
                        failures.append(f"320 空格高度异常：{d['blanks'][0]}")
                if errors:
                    failures.append(f"{label} 页面 JS 错误：" + " | ".join(errors[:3]))
                ctx.close()

            # 1 句：实句仍整行，空格只剩 5 个且无重复教学。
            ctx = browser.new_context(viewport={"width": 320, "height": 568}, service_workers="block")
            ctx.add_init_script(seed(extra=SEEDED1))
            page = ctx.new_page()
            page.goto(base + "/?view=mantra", wait_until="domcontentloaded")
            page.wait_for_selector("#mantraBookBody .mb-cell:not(.mb-blank)", timeout=8000)
            d = page.evaluate(audit_js)
            print("seeded1", json.dumps(d, ensure_ascii=False))
            if d["realCount"] != 1 or d["blankCount"] != 5 or d["teachCount"] != 1:
                failures.append(f"1 句状态结构回归：{d}")
            if not d["realWidths"] or abs(d["realWidths"][0] - d["gridW"]) > 2:
                failures.append(f"1 句实句未保持整行：{d}")
            if any(x["text"] or x["aria"] != "true" for x in d["blanks"]):
                failures.append(f"1 句空格装饰化回流：{d['blanks']}")
            ctx.close()

            # 6 句：空格退场，full hint 留在格后；不得出现旧待收文案。
            ctx = browser.new_context(viewport={"width": 390, "height": 844}, service_workers="block")
            ctx.add_init_script(seed(extra=SEEDED6))
            page = ctx.new_page()
            page.goto(base + "/?view=mantra", wait_until="domcontentloaded")
            page.wait_for_selector("#mantraBookBody .mb-cell:not(.mb-blank)", timeout=8000)
            d = page.evaluate(audit_js)
            print("seeded6", json.dumps(d, ensure_ascii=False))
            if d["realCount"] != 6 or d["blankCount"] != 0 or "前 6 格都收满了" not in d["text"]:
                failures.append(f"6 句满格状态回归：{d}")
            if d["hint"] and d["hint"]["domBeforeGrid"]:
                failures.append(f"满格 meta 不应抢到内容前：{d['hint']}")
            ctx.close()

            # 功能链：今日念一遍仍写入收藏并让空格减少，不受视觉降噪影响。
            ctx = browser.new_context(viewport={"width": 390, "height": 844}, service_workers="block")
            ctx.add_init_script(seed())
            page = ctx.new_page()
            errors = []
            page.on("pageerror", lambda e: errors.append(str(e)))
            page.goto(base + "/?view=mantra", wait_until="domcontentloaded")
            page.wait_for_selector('[data-mb="today"]', timeout=8000)
            page.click('[data-mb="today"]')
            page.wait_for_timeout(800)
            d = page.evaluate(audit_js)
            fav = page.evaluate("localStorage.getItem('mantraFav') || '[]'")
            print("after-today", json.dumps(d, ensure_ascii=False), fav[:160])
            if len(json.loads(fav)) != 1 or d["realCount"] != 1 or d["blankCount"] != 5:
                failures.append(f"今日念一遍收藏/减格功能回归：{d} fav={fav}")
            if errors:
                failures.append("today 功能 JS 错误：" + " | ".join(errors[:3]))
            ctx.close()
            browser.close()
    finally:
        srv.terminate()
        try:
            srv.wait(timeout=5)
        except subprocess.TimeoutExpired:
            srv.kill()

    if failures:
        print("probe_round94_mantra_empty_state FAIL")
        for f in failures:
            print(" -", f)
        return 1
    print("probe_round94_mantra_empty_state PASS empty/seeded/full/today/mobile/desktop/dark/reduced")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
