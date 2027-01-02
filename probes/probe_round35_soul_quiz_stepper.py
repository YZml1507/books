"""probe_round35_soul_quiz_stepper.py — 第三十五轮灵魂原型分步 quiz 闸。

用户可见口径：
  1. 灵魂原型小测首次只露第 1 题，不再 8 题×3 选项铺成 2000px 长墙。
  2. 进度文本/进度条同步；选项 44px、无 20px 继承 margin；桌面收成阅读栏。
  3. 点选自动进下一题且不抢滚动；上一题/下一题/题目速览都能回改。
  4. 答完 8 题后题板收成完成态，结果紧凑跟上；改答重算、再测清空。
  5. 掷筊/小测标题、原型和动作图标走本地 SVG；键盘方向键后焦点不丢。

退出码：0 全绿；1 有回归；2 环境不可用。
"""
from __future__ import annotations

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
from probes.probe_round29_daily_card import expanded_seed  # noqa: E402


def main() -> int:
    try:
        from playwright.sync_api import sync_playwright
    except ImportError:
        print("probe_round35_soul_quiz_stepper SKIP-ENV: playwright 未安装")
        return 2
    app_port = next((p for p in range(8785, 8815) if free_port(p)), None)
    if app_port is None:
        print("probe_round35_soul_quiz_stepper SKIP-ENV: 无空闲端口")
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
            print("probe_round35_soul_quiz_stepper SKIP-ENV: 服务未就绪")
            return 2
        base = f"http://127.0.0.1:{app_port}"
        with sync_playwright() as pw:
            browser = pw.chromium.launch()
            # 1) 四视口首屏结构：一题一屏、进度、密度、图标、无横溢。
            for label, vp in (("desktop", {"width": 1280, "height": 800}),
                              ("mobile844", {"width": 390, "height": 844}),
                              ("mobile667", {"width": 390, "height": 667}),
                              ("narrow568", {"width": 320, "height": 568})):
                ctx = browser.new_context(viewport=vp)
                ctx.add_init_script(expanded_seed())
                page = ctx.new_page()
                errors: list[str] = []
                page.on("pageerror", lambda e: errors.append(str(e)))
                page.goto(f"{base}/?view=oracle", wait_until="domcontentloaded")
                page.evaluate("() => document.getElementById('sqToggle')?.click()")
                page.wait_for_selector("#sqStage .sq-opt", timeout=10000)
                page.wait_for_timeout(250)
                data = page.evaluate(r"""() => {
                  const q=s=>document.querySelector(s), qa=s=>Array.from(document.querySelectorAll(s));
                  const opts=qa('.sq-opt');
                  return {
                    view:document.body.dataset.view,
                    overflowX:document.documentElement.scrollWidth>document.documentElement.clientWidth,
                    sh:document.documentElement.scrollHeight,
                    sqH:document.getElementById('sqCard')?.getBoundingClientRect().height||0,
                    qs:qa('.sq-q').length,opts:opts.length,
                    prog:q('#sqProg')?.textContent||'',meta:q('.sq-step-meta')?.textContent||'',
                    barNow:q('.sq-bar')?.getAttribute('aria-valuenow')||'',
                    opt:opts.map(b=>({y:b.getBoundingClientRect().y,h:b.getBoundingClientRect().height,w:b.getBoundingClientRect().width,
                      mt:getComputedStyle(b).marginTop,role:b.getAttribute('role'),checked:b.getAttribute('aria-checked'),tab:b.tabIndex})),
                    nav:qa('.sq-nav-btn').map(b=>({text:b.textContent,disabled:b.disabled,h:b.getBoundingClientRect().height})),
                    h2Use:q('#view-oracle h2 use')?.getAttribute('href')||'',
                    sqUse:q('#sqCard h2 use')?.getAttribute('href')||'',
                    orUse:q('#orSubmit use')?.getAttribute('href')||'',
                    subLines:q('#view-oracle h2 .card-sub')?.getClientRects().length||0,
                    emoji:/[\u{1F300}-\u{1FAFF}\u{2600}-\u{27BF}]/u.test((q('#sqPanel')?.textContent||'')+(q('#view-oracle h2')?.textContent||''))
                  };
                }""")
                print(label, "initial", data)
                if errors:
                    failures.append(f"{label} 页面 JS 错误：{errors}")
                if data["view"] != "oracle" or data["overflowX"]:
                    failures.append(f"{label} 掷筊视图/横向溢出异常：{data}")
                if data["sqH"] > 560 or data["qs"] != 1 or data["opts"] != 3:
                    failures.append(f"{label} 仍铺多题/题板过高：{data}")
                if data["prog"] != "第 1/8 题" or "已答 0/8" not in data["meta"] or data["barNow"] != "0":
                    failures.append(f"{label} 初始进度异常：{data}")
                if len(data["opt"]) == 3:
                    gap = data["opt"][1]["y"] - data["opt"][0]["y"]
                    if min(o["h"] for o in data["opt"]) < 39.5 or any(o["mt"] != "0px" for o in data["opt"]) or abs(gap - 52) > 4:
                        failures.append(f"{label} 选项触控/间距回归：{data['opt']} gap={gap}")
                    if [o["tab"] for o in data["opt"]] != [0, -1, -1] or any(o["role"] != "radio" for o in data["opt"]):
                        failures.append(f"{label} radiogroup tabindex/role 回归：{data['opt']}")
                if len(data["nav"]) != 2 or not all(n["disabled"] for n in data["nav"]) or min(n["h"] for n in data["nav"]) < 39.5:
                    failures.append(f"{label} 初始上一题/下一题禁用或触控回归：{data['nav']}")
                if data["h2Use"] != "#i-oracle" or data["sqUse"] != "#i-compass" or data["orUse"] != "#i-oracle" or data["emoji"]:
                    failures.append(f"{label} 标题/提交结构图标未本地化：{data}")
                if label in ("desktop", "mobile844", "mobile667") and data["subLines"] != 1:
                    failures.append(f"{label} 副题仍孤儿换行：{data}")
                ctx.close()

            # 2) 答题流：点选自动前进不抢滚动，答完收完成态且结果紧凑。
            ctx = browser.new_context(viewport={"width": 390, "height": 844})
            ctx.add_init_script(expanded_seed())
            page = ctx.new_page()
            page.goto(f"{base}/?view=oracle", wait_until="domcontentloaded")
            page.evaluate("() => document.getElementById('sqToggle')?.click()")
            page.wait_for_selector("#sqStage .sq-opt", timeout=10000)
            page.evaluate("() => document.querySelector('.sq-opt').focus()")
            before_key_sy = page.evaluate("() => scrollY")
            page.keyboard.press("ArrowDown")
            page.wait_for_timeout(320)
            key_state = page.evaluate(r"""() => ({
              prog:document.getElementById('sqProg')?.textContent||'',sy:scrollY,
              activeRole:document.activeElement?.getAttribute('role')||'',
              activeText:document.activeElement?.textContent||'',
              activeTab:document.activeElement?.tabIndex
            })""")
            print("keyboard", key_state, "before_sy", before_key_sy)
            if key_state["prog"] != "第 2/8 题" or key_state["sy"] != before_key_sy or key_state["activeRole"] != "radio" or key_state["activeTab"] != 0:
                failures.append(f"键盘答题自动前进/焦点保持回归：{key_state} before={before_key_sy}")
            # 上一题/下一题回改：回 Q1 时必须保留已选态，下一题能返回 Q2。
            page.evaluate("() => document.querySelector('[data-sqback]')?.click()")
            page.wait_for_timeout(80)
            back_state = page.evaluate(r"""() => ({
              prog:document.getElementById('sqProg')?.textContent||'',
              selected:document.querySelector('.sq-opt.on')?.getAttribute('data-sqo')||'',
              checked:document.querySelector('.sq-opt[aria-checked="true"]')?.getAttribute('data-sqo')||'',
              nextDisabled:document.querySelector('[data-sqnext]')?.disabled
            })""")
            page.evaluate("() => document.querySelector('[data-sqnext]')?.click()")
            page.wait_for_timeout(80)
            next_prog = page.evaluate("() => document.getElementById('sqProg')?.textContent || ''")
            print("back_next", back_state, "next", next_prog)
            if back_state["prog"] != "第 1/8 题" or back_state["selected"] != "1" or \
                    back_state["checked"] != "1" or back_state["nextDisabled"] or next_prog != "第 2/8 题":
                failures.append(f"上一题/下一题回改或已选态回归：{back_state} next={next_prog}")
            # 已答第 1 题；继续用每题第一个选项补到 8/8。
            for _ in range(7):
                page.evaluate("() => document.querySelector('.sq-opt')?.click()")
                page.wait_for_timeout(250)
            done = page.evaluate(r"""() => {
              const q=s=>document.querySelector(s), qa=s=>Array.from(document.querySelectorAll(s));
              const emoji=/[\u{1F300}-\u{1FAFF}\u{2600}-\u{27BF}]/u;
              return {prog:q('#sqProg')?.textContent||'',bar:q('.sq-bar')?.getAttribute('aria-valuenow')||'',
                qs:qa('.sq-q').length,complete:!!q('.sq-complete'),review:!!q('.sq-review'),jumps:qa('.sq-jump').length,
                result:q('#sqResult')?.innerText||'',resultH:q('#sqResult')?.getBoundingClientRect().height||0,
                sqH:document.getElementById('sqCard')?.getBoundingClientRect().height||0,sh:document.documentElement.scrollHeight,
                archUse:q('#sqResult .sq-arch use')?.getAttribute('href')||'',
                tipUses:qa('#sqResult .sm-tip use').map(n=>n.getAttribute('href')),
                actionUses:qa('#sqResult button use').map(n=>n.getAttribute('href')),
                actionH:qa('#sqResult button').map(n=>n.getBoundingClientRect().height),
                emojiHit:emoji.test(q('#sqResult')?.textContent||'')};
            }""")
            print("complete", done)
            if done["bar"] != "8" or not done["complete"] or done["qs"] != 0 or "大山" not in done["result"]:
                failures.append(f"答题完成态/原型结果回归：{done}")
            if done["sqH"] > 950 or done["sh"] > 2200:
                failures.append(f"答完后仍是长墙：{done}")
            if done["archUse"] != "#i-mountain" or "#i-compass" not in done["tipUses"] or "#i-download" not in done["actionUses"] or done["emojiHit"]:
                failures.append(f"结果图标本地化回归：{done}")
            if min(done["actionH"] or [0]) < 39.5:
                failures.append(f"结果动作触控回归：{done}")
            page.screenshot(path="/home/ubuntu/repos/r35-probe-complete.png", full_page=False)

            # 3) 题目速览回改：跳 Q1/Q3 改火，结果应由大山重算为燃灯者。
            page.evaluate("() => { document.querySelector('.sq-review').open = true; document.querySelector('[data-sqjump=\"0\"]').click(); }")
            page.wait_for_timeout(80)
            review_state = page.evaluate(r"""() => ({
              prog:document.getElementById('sqProg')?.textContent||'',
              next:document.querySelector('[data-sqnext]')?.textContent||''
            })""")
            # 只是看看不想改时，「看结果」必须能直接回完成态，不该被迫连点到 Q8。
            page.evaluate("() => document.querySelector('[data-sqnext]')?.click()")
            page.wait_for_timeout(80)
            back_complete = page.evaluate("() => !!document.querySelector('.sq-complete')")
            print("review_return", review_state, "complete", back_complete)
            if review_state["prog"] != "第 1/8 题" or review_state["next"] != "看结果" or not back_complete:
                failures.append(f"题目速览只看后回结果回归：{review_state} complete={back_complete}")
            page.evaluate("() => { document.querySelector('.sq-review').open = true; document.querySelector('[data-sqjump=\"0\"]').click(); }")
            page.wait_for_timeout(80)
            page.evaluate("() => document.querySelectorAll('.sq-opt')[1].click()")
            page.wait_for_timeout(300)
            page.evaluate("() => { document.querySelector('.sq-review').open = true; document.querySelector('[data-sqjump=\"2\"]').click(); }")
            page.wait_for_timeout(80)
            page.evaluate("() => document.querySelectorAll('.sq-opt')[1].click()")
            page.wait_for_timeout(350)
            edited = page.evaluate(r"""() => ({
              complete:!!document.querySelector('.sq-complete'),
              result:document.getElementById('sqResult')?.innerText||'',
              archUse:document.querySelector('#sqResult .sq-arch use')?.getAttribute('href')||''
            })""")
            print("edited", edited)
            if not edited["complete"] or "燃灯者" not in edited["result"] or edited["archUse"] != "#i-flame":
                failures.append(f"回改后结果未重算：{edited}")

            # 4) 再测一次：清空结果回第 1 题。
            page.evaluate("() => document.getElementById('sqAgain')?.click()")
            page.wait_for_timeout(180)
            again = page.evaluate(r"""() => ({
              prog:document.getElementById('sqProg')?.textContent||'',bar:document.querySelector('.sq-bar')?.getAttribute('aria-valuenow')||'',
              qs:document.querySelectorAll('.sq-q').length,result:document.getElementById('sqResult')?.innerText||''
            })""")
            print("again", again)
            if again["prog"] != "第 1/8 题" or again["bar"] != "0" or again["qs"] != 1 or again["result"]:
                failures.append(f"再测一次重置回归：{again}")
            ctx.close()

            # 5) 对对碰链：pair 卡仍出现，图标和复制钮本地化。
            ctx = browser.new_context(viewport={"width": 390, "height": 844})
            ctx.add_init_script(expanded_seed())
            page = ctx.new_page()
            page.goto(f"{base}/?view=oracle&sqb=mf", wait_until="domcontentloaded")
            page.wait_for_selector("#sqStage .sq-opt", timeout=10000)
            pair = page.evaluate(r"""() => ({
              pair:!!document.querySelector('.sq-pair'),
              icons:Array.from(document.querySelectorAll('.sq-pair use')).map(n=>n.getAttribute('href')),
              copy:document.getElementById('sqbCopy')?.innerText||'',
              stage:document.querySelectorAll('.sq-opt').length
            })""")
            print("pair", pair)
            if not pair["pair"] or "#i-leaf" not in pair["icons"] or "#i-flame" not in pair["icons"] or \
                    "#i-save" not in pair["icons"] or pair["stage"] != 3:
                failures.append(f"对对碰链/图标回归：{pair}")
            ctx.close()
            browser.close()
    finally:
        srv.terminate()
        try:
            srv.wait(timeout=5)
        except subprocess.TimeoutExpired:
            srv.kill()
    if failures:
        print("probe_round35_soul_quiz_stepper FAIL")
        for f in failures:
            print(" -", f)
        return 1
    print("probe_round35_soul_quiz_stepper PASS")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
