#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""probe_round207_mochi_finish_progressive.py — 第207轮默契挑战完成层渐进披露闸。

判据：
1. 标准出题/受邀答题未满 5/5 时，昵称/生成/看分完成层在 DOM 但不进视觉与焦点序。
2. 5/5 后完成层原地出现，生成挑战链和受邀看分链路不回退。
3. 换题使答案回到 4/5 时完成层重新隐藏；补答后恢复。
4. 自写题编辑器仍直接显示昵称/生成，不受答题完成层影响。
5. 320/390 初始答题卡明显变矮，第一题选项完整落在底部导航前，无横向溢出。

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


def answer_five(page) -> None:
    for _ in range(5):
        page.evaluate("document.querySelector('.mc-q:not([hidden]) .mc-opt').click()")
        page.wait_for_timeout(280)


def main() -> int:
    try:
        from playwright.sync_api import sync_playwright
    except ImportError:
        print("probe_round207_mochi_finish_progressive SKIP-ENV: playwright 未安装")
        return 2
    app_port = next((p for p in range(9430, 9460) if free_port(p)), None)
    if app_port is None:
        print("probe_round207_mochi_finish_progressive SKIP-ENV: 无空闲端口")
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
            print("probe_round207_mochi_finish_progressive SKIP-ENV: 服务未就绪")
            return 2
        base = f"http://127.0.0.1:{app_port}"

        with sync_playwright() as pw:
            browser = pw.chromium.launch()
            for label, vp, dark, max_h in (
                ("mobile390", {"width": 390, "height": 844}, False, 490),
                ("narrow320", {"width": 320, "height": 700}, False, 475),
                ("mobile390-dark", {"width": 390, "height": 844}, True, 490),
            ):
                ctx = browser.new_context(viewport=vp)
                seed = expanded_seed()
                if dark:
                    seed += "\nlocalStorage.setItem('uiTheme','dark');"
                ctx.add_init_script(seed)
                page = ctx.new_page()
                errors: list[str] = []
                page.on("pageerror", lambda e: errors.append(str(e)))
                page.goto(base + "/?view=mochi", wait_until="domcontentloaded")
                page.wait_for_selector("#mochiQ0 .mc-opt", timeout=10000)
                page.wait_for_timeout(420)
                state = page.evaluate(r"""() => {
                  const q=s=>document.querySelector(s), qa=s=>Array.from(document.querySelectorAll(s));
                  const R=e=>{if(!e)return null;const r=e.getBoundingClientRect();
                    return {y:r.y,b:r.bottom,h:r.height,vis:e.checkVisibility()}};
                  return {
                    ox:document.documentElement.scrollWidth-document.documentElement.clientWidth,
                    finish:!!q('#mochiFinish'),finishHidden:q('#mochiFinish')?.hidden,
                    finishVis:q('#mochiFinish')?.checkVisibility(),
                    nickInDom:!!q('#mochiNick'),nickVis:q('#mochiNick')?.checkVisibility(),
                    makeInDom:!!q('#mochiMake'),makeVis:q('#mochiMake')?.checkVisibility(),
                    box:R(q('#mochiBox')),shell:R(q('#mochiStepShell')),
                    navY:q('.bottom-nav')?.getBoundingClientRect().top||innerHeight,
                    opts:qa('#mochiQ0 .mc-opt').map(R),
                    controls:qa('button,input,select,textarea,summary,a').filter(e=>e.checkVisibility()).length
                  };
                }""")
                if errors:
                    failures.append(f"{label} 页面 JS 错误：{' | '.join(errors[:3])}")
                if not state["finish"] or not state["finishHidden"] or state["finishVis"]:
                    failures.append(f"{label} 初始完成层未隐藏：{state}")
                if not state["nickInDom"] or not state["makeInDom"] or state["nickVis"] or state["makeVis"]:
                    failures.append(f"{label} 昵称/生成未保留在 DOM 或提前可见：{state}")
                if state["box"]["h"] > max_h or abs(state["box"]["b"] - state["shell"]["b"]) > 2:
                    failures.append(f"{label} 初始答题卡仍被完成层撑高：{state}")
                if len(state["opts"]) != 4 or any((not x["vis"]) or x["b"] >= state["navY"] for x in state["opts"]):
                    failures.append(f"{label} 第一题选项未完整落在导航前：{state}")
                if state["ox"] > 0:
                    failures.append(f"{label} 横向溢出：{state}")
                ctx.close()

            # host：5/5 后出现；换题回到 4/5 再隐藏；补答后生成链不变。
            ctx = browser.new_context(viewport={"width": 390, "height": 844})
            ctx.add_init_script(expanded_seed())
            page = ctx.new_page()
            page.goto(base + "/?view=mochi", wait_until="domcontentloaded")
            page.wait_for_selector("#mochiQ0 .mc-opt", timeout=10000)
            answer_five(page)
            done = page.evaluate(r"""() => ({
              hidden:document.getElementById('mochiFinish').hidden,
              vis:document.getElementById('mochiFinish').checkVisibility(),
              nickVis:document.getElementById('mochiNick').checkVisibility(),
              makeVis:document.getElementById('mochiMake').checkVisibility(),
              disabled:document.getElementById('mochiMake').disabled,
              dock:document.getElementById('mochiCompleteDock').checkVisibility(),
              hans:document.getElementById('mochiBox').dataset.hans||''
            })""")
            if done["hidden"] or not done["vis"] or not done["nickVis"] or not done["makeVis"] or \
                    done["disabled"] or not done["dock"] or done["hans"] != "00000":
                failures.append(f"host 5/5 完成层未出现：{done}")

            page.locator(".mc-q:not([hidden]) .mc-reroll").click()
            page.wait_for_timeout(260)
            rerolled = page.evaluate(r"""() => ({
              hidden:document.getElementById('mochiFinish').hidden,
              vis:document.getElementById('mochiFinish').checkVisibility(),
              dock:document.getElementById('mochiCompleteDock').checkVisibility(),
              hans:document.getElementById('mochiBox').dataset.hans||''
            })""")
            if not rerolled["hidden"] or rerolled["vis"] or rerolled["dock"] or " " not in rerolled["hans"]:
                failures.append(f"换题后完成层未随 4/5 隐藏：{rerolled}")
            page.evaluate("document.querySelector('.mc-q:not([hidden]) .mc-opt').click()")
            page.wait_for_timeout(280)
            restored = page.evaluate(r"""() => ({
              hidden:document.getElementById('mochiFinish').hidden,
              disabled:document.getElementById('mochiMake').disabled,
              hans:document.getElementById('mochiBox').dataset.hans||''
            })""")
            if restored["hidden"] or restored["disabled"] or " " in restored["hans"]:
                failures.append(f"补答后完成层未恢复：{restored}")
            page.fill("#mochiNick", "小满")
            page.evaluate("document.getElementById('mochiMake').click()")
            page.wait_for_timeout(300)
            link = page.evaluate("document.getElementById('mochiLink')?.value||''")
            if "#mc=" not in link:
                failures.append("host 生成挑战书链路回归")
            ctx.close()

            # guest：受邀侧初始也隐藏；答完后看分按钮出现并可出结果。
            if "#mc=" in link:
                gctx = browser.new_context(viewport={"width": 320, "height": 700})
                gctx.add_init_script(expanded_seed())
                gp = gctx.new_page()
                gp.goto(link, wait_until="domcontentloaded")
                gp.wait_for_selector("#mochiQ0 .mc-opt", timeout=10000)
                gp.wait_for_timeout(260)
                g0 = gp.evaluate(r"""() => ({
                  hidden:document.getElementById('mochiFinish')?.hidden,
                  vis:document.getElementById('mochiFinish')?.checkVisibility(),
                  doneInDom:!!document.getElementById('mochiDone'),
                  doneVis:document.getElementById('mochiDone')?.checkVisibility()
                })""")
                if not g0["hidden"] or g0["vis"] or not g0["doneInDom"] or g0["doneVis"]:
                    failures.append(f"受邀初始完成层未隐藏：{g0}")
                answer_five(gp)
                gd = gp.evaluate(r"""() => ({
                  hidden:document.getElementById('mochiFinish').hidden,
                  vis:document.getElementById('mochiFinish').checkVisibility(),
                  doneVis:document.getElementById('mochiDone').checkVisibility(),
                  disabled:document.getElementById('mochiDone').disabled
                })""")
                if gd["hidden"] or not gd["vis"] or not gd["doneVis"] or gd["disabled"]:
                    failures.append(f"受邀 5/5 看分层未出现：{gd}")
                gp.evaluate("document.getElementById('mochiDone').click()")
                gp.wait_for_timeout(300)
                result = gp.evaluate("document.getElementById('mochiBox')?.innerText||''")
                if "默契" not in result or "再看一题" in result:
                    failures.append(f"受邀看分链路回归：{result[:100]}")
                gctx.close()

            # custom：编辑器不是答题完成层，昵称/生成仍直接可见。
            cctx = browser.new_context(viewport={"width": 390, "height": 844})
            cctx.add_init_script(expanded_seed())
            cp = cctx.new_page()
            cp.goto(base + "/?view=mochi", wait_until="domcontentloaded")
            cp.wait_for_selector("#mochiQ0 .mc-opt", timeout=10000)
            cp.locator('.mc-pack[data-pack="custom"]').click()
            cp.wait_for_selector("#mochiE0", timeout=10000)
            custom = cp.evaluate(r"""() => ({
              finish:!!document.getElementById('mochiFinish'),
              nickVis:document.getElementById('mochiNick')?.checkVisibility(),
              makeVis:document.getElementById('mochiMakeC')?.checkVisibility(),
              editorVis:document.getElementById('mochiE0')?.checkVisibility()
            })""")
            if custom["finish"] or not custom["nickVis"] or not custom["makeVis"] or not custom["editorVis"]:
                failures.append(f"自写题编辑器被误收进完成层：{custom}")
            cctx.close()
            browser.close()
    finally:
        try:
            srv.terminate()
            srv.wait(timeout=5)
        except Exception:
            try:
                srv.kill()
            except Exception:
                pass
    if failures:
        print("probe_round207_mochi_finish_progressive FAIL")
        for f in failures:
            print(" -", f)
        return 1
    print("probe_round207_mochi_finish_progressive PASS")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
