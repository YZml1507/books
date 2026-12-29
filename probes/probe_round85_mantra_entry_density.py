#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""R85 咒语册入口/窄屏空格密度回归。

判据：
1. 咒语册作为第 14 个次级入口登记在「更多玩法」里，收合态仍只露 5 个主入口。
2. 展开后 19 个入口完整，mantra 位于 moodweek 后、qiming 前，使用本地 i-feat-mantra。
3. 点击/键盘入口直达 `#view-mantra`；desktop/mobile/narrow/dark 无横向溢出、无 JS 错误。
4. ≤360px 实句整行、待收空格两列成 3 行；空册/已攒 2 句 body 不再竖排拖长。
"""
import http.client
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

EXPECTED = ["renge", "tarot", "bazi", "huangli", "chat",
            "taohua", "hehun", "xingzuo", "dream", "moodweek", "mantra", "qiming",
            "liuyao", "account", "oracle", "mochi", "qian", "ansb", "muyu"]
VPS = (
    ("desktop1280", {"width": 1280, "height": 800}, ""),
    ("mobile390", {"width": 390, "height": 844}, ""),
    ("narrow320", {"width": 320, "height": 568}, ""),
    ("mobile390-dark", {"width": 390, "height": 844}, "dark"),
)
SEEDED = ("localStorage.setItem('mantraFav',JSON.stringify(["
          "{t:'心乱的时候，先把手边这件小事做完',d:'2026-12-28',ts:1},"
          "{t:'慢一点，也是在往前走',d:'2026-12-29',ts:2}]));")


def main() -> int:
    try:
        from playwright.sync_api import sync_playwright
    except ImportError:
        print("probe_round85_mantra_entry_density SKIP-ENV: playwright 未安装")
        return 2
    app_port = next((p for p in range(9476, 9510) if free_port(p)), None)
    if app_port is None:
        print("probe_round85_mantra_entry_density SKIP-ENV: 无空闲端口")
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
            print("probe_round85_mantra_entry_density SKIP-ENV: 服务未就绪")
            return 2
        base = f"http://127.0.0.1:{app_port}"

        with sync_playwright() as pw:
            browser = pw.chromium.launch()
            for label, vp, theme in VPS:
                ctx = browser.new_context(viewport=vp, service_workers="block")
                seed = "localStorage.setItem('xmguest','1');"
                if theme:
                    seed += "localStorage.setItem('uiTheme','%s');" % theme
                ctx.add_init_script(seed)
                page = ctx.new_page()
                errors: list[str] = []
                page.on("pageerror", lambda e: errors.append(str(e)))
                page.goto(base + "/", wait_until="domcontentloaded")
                page.wait_for_timeout(1400)
                closed = page.evaluate(r"""() => ({
                  ox:document.documentElement.scrollWidth-document.documentElement.clientWidth,
                  visible:[...document.querySelectorAll('#funcGrid > .func-card')].filter(e=>e.checkVisibility()).map(e=>e.dataset.view),
                  mantra:document.querySelector('.func-card[data-view="mantra"]')?.checkVisibility()||false,
                  btnText:document.getElementById('funcMoreBtn').innerText,
                  btnAria:document.getElementById('funcMoreBtn').getAttribute('aria-label')
                })""")
                if closed["ox"] > 0:
                    failures.append(f"{label} 收合态横向溢出 {closed['ox']}")
                if closed["visible"] != EXPECTED[:5] or closed["mantra"]:
                    failures.append(f"{label} 收合态渐进披露回归：{closed}")
                if "还有14个玩法" not in closed["btnText"] or "还有 14 个" not in closed["btnAria"]:
                    failures.append(f"{label} 更多玩法数量文案未更新：{closed}")

                page.focus("#funcMoreBtn")
                page.keyboard.press("Enter")
                page.wait_for_timeout(240)
                opened = page.evaluate(r"""() => {
                  const c=document.querySelector('.func-card[data-view="mantra"]');
                  const r=c.getBoundingClientRect();
                  return {
                    ox:document.documentElement.scrollWidth-document.documentElement.clientWidth,
                    visible:[...document.querySelectorAll('#funcGrid > .func-card')].filter(e=>e.checkVisibility()).map(e=>e.dataset.view),
                    vis:c.checkVisibility(),text:c.innerText,href:c.querySelector('use')?.getAttribute('href'),
                    y:r.y,h:r.height,accent:getComputedStyle(c).getPropertyValue('--card-accent').trim(),
                    aria:c.getAttribute('aria-label'),tab:c.getAttribute('tabindex')
                  };
                }""")
                if opened["visible"] != EXPECTED:
                    failures.append(f"{label} 展开 19 入口顺序/完整性回归：{opened['visible']}")
                order = opened["visible"]
                if not (order.index("moodweek") + 1 == order.index("mantra") and
                        order.index("mantra") + 1 == order.index("qiming")):
                    failures.append(f"{label} moodweek/mantra/qiming 顺序回归：{order}")
                if not opened["vis"] or opened["href"] != "#i-feat-mantra" or \
                        "咒语册" not in opened["text"] or "收来的好句子" not in opened["text"]:
                    failures.append(f"{label} mantra 卡片/图标/文案不完整：{opened}")
                if opened["aria"] != "咒语册" or opened["tab"] != "0" or not opened["accent"]:
                    failures.append(f"{label} mantra 可访问性/分色缺失：{opened}")
                if vp["width"] <= 560 and not (49 <= opened["h"] <= 56):
                    failures.append(f"{label} mantra 移动紧凑行高异常：{opened}")
                if opened["ox"] > 0:
                    failures.append(f"{label} 展开态横向溢出 {opened['ox']}")

                # 桌面验鼠标，移动/深色验键盘：两种 activation 都必须到达同一独立页。
                card = page.locator('.func-card[data-view="mantra"]')
                if label.startswith("desktop"):
                    card.click()
                else:
                    card.focus()
                    page.keyboard.press("Enter")
                page.wait_for_timeout(700)
                dest = page.evaluate(r"""() => ({
                  active:document.getElementById('view-mantra').classList.contains('active'),
                  title:document.querySelector('#view-mantra h2')?.innerText||'',
                  body:document.getElementById('mantraBookBody')?.innerText.length||0,
                  today:document.querySelector('#mantraBookBody [data-mb="today"]')?.checkVisibility()||false,
                  ox:document.documentElement.scrollWidth-document.documentElement.clientWidth
                })""")
                if not dest["active"] or "我的咒语册" not in dest["title"] or dest["body"] < 20 or not dest["today"]:
                    failures.append(f"{label} mantra 入口未到达可用独立页：{dest}")
                if dest["ox"] > 0:
                    failures.append(f"{label} mantra 页横向溢出 {dest['ox']}")
                if errors:
                    failures.append(f"{label} 页面 JS 错误：" + " | ".join(errors[:3]))
                ctx.close()

            # 空册空格密度：320px 由 6 竖行收成两列 3 行。
            ctx = browser.new_context(viewport={"width": 320, "height": 568}, service_workers="block")
            ctx.add_init_script("localStorage.setItem('xmguest','1');")
            page = ctx.new_page()
            errors = []
            page.on("pageerror", lambda e: errors.append(str(e)))
            page.goto(base + "/?view=mantra", wait_until="domcontentloaded")
            page.wait_for_selector("#mantraBookBody .mb-blank", timeout=8000)
            empty = page.evaluate(r"""() => {
              const q=s=>document.querySelector(s),qa=s=>[...document.querySelectorAll(s)];
              const R=e=>{const r=e.getBoundingClientRect();return{x:r.x,y:r.y,b:r.bottom,h:r.height,w:r.width}};
              return {body:R(q('#mantraBookBody')),today:q('[data-mb="today"]')?.checkVisibility()||false,
                blanks:qa('.mb-blank').map(R),rows:[...new Set(qa('.mb-blank').map(e=>Math.round(e.getBoundingClientRect().y)))],
                xs:[...new Set(qa('.mb-blank').map(e=>Math.round(e.getBoundingClientRect().x)))],
                ox:document.documentElement.scrollWidth-document.documentElement.clientWidth};
            }""")
            print("narrow-empty", empty)
            if empty["ox"] > 0 or not empty["today"]:
                failures.append(f"空册基础可用性回归：{empty}")
            if len(empty["rows"]) != 3 or len(empty["xs"]) != 2 or empty["body"]["h"] > 500:
                failures.append(f"空册空格未收成两列三行：{empty}")

            # 已攒 2 句：实句仍整行，剩余 4 个空格两列两行，不再跟着实句竖排四行。
            ctx.close()
            ctx = browser.new_context(viewport={"width": 320, "height": 568}, service_workers="block")
            ctx.add_init_script("localStorage.setItem('xmguest','1');" + SEEDED)
            page = ctx.new_page()
            page.on("pageerror", lambda e: errors.append(str(e)))
            page.goto(base + "/?view=mantra", wait_until="domcontentloaded")
            page.wait_for_selector("#mantraBookBody .mb-cell:not(.mb-blank)", timeout=8000)
            seeded = page.evaluate(r"""() => {
              const q=s=>document.querySelector(s),qa=s=>[...document.querySelectorAll(s)];
              const R=e=>{const r=e.getBoundingClientRect();return{x:r.x,y:r.y,b:r.bottom,h:r.height,w:r.width}};
              const grid=q('.mb-grid');
              return {body:R(q('#mantraBookBody')),gridW:grid.getBoundingClientRect().width,
                real:qa('.mb-cell:not(.mb-blank)').map(R),blankRows:[...new Set(qa('.mb-blank').map(e=>Math.round(e.getBoundingClientRect().y)))],
                blankXs:[...new Set(qa('.mb-blank').map(e=>Math.round(e.getBoundingClientRect().x)))],
                ox:document.documentElement.scrollWidth-document.documentElement.clientWidth};
            }""")
            print("narrow-seeded", seeded)
            if seeded["ox"] > 0:
                failures.append(f"已攒句册页横向溢出：{seeded}")
            if len(seeded["real"]) != 2 or any(abs(x["w"] - seeded["gridW"]) > 2 for x in seeded["real"]):
                failures.append(f"≤360px 实句未保持整行：{seeded}")
            if len(seeded["blankRows"]) != 2 or len(seeded["blankXs"]) != 2 or seeded["body"]["h"] > 670:
                failures.append(f"已攒 2 句空格密度回归：{seeded}")
            if errors:
                failures.append("mantra 页 JS 错误：" + " | ".join(errors[:3]))
            ctx.close()
            browser.close()
    finally:
        srv.terminate()
        try:
            srv.wait(timeout=5)
        except subprocess.TimeoutExpired:
            srv.kill()

    if failures:
        print("probe_round85_mantra_entry_density FAIL")
        for f in failures:
            print(" -", f)
        return 1
    print("probe_round85_mantra_entry_density PASS desktop/mobile/narrow/dark/interactions/density")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
