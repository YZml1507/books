"""probe_round37_mochi_stepper.py — 第三十七轮默契挑战分步闸。

用户可见口径：
  1. 标准/受邀 5 题仍完整在 DOM，但视觉上一次只显示当前题。
  2. 顶部有第 n/5 题与进度条；选项、题包、导航、回看/生成均约 44px。
  3. 首次作答短延迟自动前进；上一题/下一题/答案回看可回改，回改不被推走。
  4. 「换一题」只清当前题答案并停在原题号；自写题逐题收纳且模板/生成不变。
  5. 标题、题包、复制、证书、榜单等结构图标走本地 SVG；四视口无横溢。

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

GUEST_HASH = "#mc=djF85bCP5ruhfDAwMDAwfGJlc3RpZQ"
GUEST_LOVE_HASH = "#mc=djF85bCP5ruhfDAwMDAwfGxvdmU"


def main() -> int:
    try:
        from playwright.sync_api import sync_playwright
    except ImportError:
        print("probe_round37_mochi_stepper SKIP-ENV: playwright 未安装")
        return 2
    app_port = next((p for p in range(8785, 8815) if free_port(p)), None)
    if app_port is None:
        print("probe_round37_mochi_stepper SKIP-ENV: 无空闲端口")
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
            print("probe_round37_mochi_stepper SKIP-ENV: 服务未就绪")
            return 2
        base = f"http://127.0.0.1:{app_port}"
        with sync_playwright() as pw:
            browser = pw.chromium.launch()

            # 1) 四视口 host 初始结构：一题一屏、44px、无横溢、图标本地化。
            for label, vp in (("desktop", {"width": 1280, "height": 800}),
                              ("mobile844", {"width": 390, "height": 844}),
                              ("mobile667", {"width": 390, "height": 667}),
                              ("narrow568", {"width": 320, "height": 568})):
                ctx = browser.new_context(viewport=vp)
                ctx.add_init_script(expanded_seed())
                page = ctx.new_page()
                errors: list[str] = []
                page.on("pageerror", lambda e: errors.append(str(e)))
                page.goto(f"{base}/?view=mochi", wait_until="domcontentloaded")
                page.wait_for_selector("#mochiStepShell .mc-opt", timeout=10000)
                page.wait_for_timeout(220)
                data = page.evaluate(r"""() => {
                  const q=s=>document.querySelector(s), qa=s=>Array.from(document.querySelectorAll(s));
                  const opts=qa('#mochiQ0 .mc-opt');
                  return {
                    view:document.body.dataset.view,
                    overflowX:document.documentElement.scrollWidth>document.documentElement.clientWidth,
                    sh:document.documentElement.scrollHeight,
                    qs:qa('.mc-q').length,
                    hidden:qa('.mc-q').map(n=>n.hidden),
                    count:q('#mochiStepCount')?.textContent||'',
                    ariaNow:q('#mochiStepTrack')?.getAttribute('aria-valuenow')||'',
                    fill:q('#mochiStepFill')?.style.width||'',
                    reviewOpen:q('#mochiReview')?.open,
                    reviewCount:q('#mochiReviewCount')?.textContent||'',
                    rows:qa('.mc-review-row').length,
                    opt:opts.map(b=>({h:b.getBoundingClientRect().height,w:b.getBoundingClientRect().width,
                      mt:getComputedStyle(b).marginTop})),
                    packs:qa('.mc-pack').map(b=>({h:b.getBoundingClientRect().height,
                      mt:getComputedStyle(b).marginTop,use:b.querySelector('use')?.getAttribute('href')||''})),
                    nav:qa('.mc-nav').map(b=>({h:b.getBoundingClientRect().height,disabled:b.disabled,
                      mt:getComputedStyle(b).marginTop})),
                    rowH:qa('.mc-review-row').map(b=>b.getBoundingClientRect().height),
                    goH:q('#mochiMake')?.getBoundingClientRect().height||0,
                    finishHidden:q('#mochiFinish')?.hidden,
                    finishVis:q('#mochiFinish')?.checkVisibility(),
                    h2Use:q('#view-mochi h2 use')?.getAttribute('href')||'',
                    emoji:/[\u{1F300}-\u{1FAFF}\u{2600}-\u{27BF}]/u.test((q('#mochiBox')?.textContent||'')+(q('#view-mochi h2')?.textContent||''))
                  };
                }""")
                print(label, "initial", data)
                if errors:
                    failures.append(f"{label} 页面 JS 错误：{errors}")
                if data["view"] != "mochi" or data["overflowX"]:
                    failures.append(f"{label} 默契视图/横向溢出异常：{data}")
                if data["qs"] != 5 or data["hidden"] != [False, True, True, True, True]:
                    failures.append(f"{label} 五题 DOM 或首题唯一可见回归：{data}")
                if data["count"] != "第 1/5 题" or data["ariaNow"] != "1" or data["fill"] != "20%":
                    failures.append(f"{label} 初始进度异常：{data}")
                if data["reviewOpen"] or data["reviewCount"] != "已答 0/5" or data["rows"] != 5:
                    failures.append(f"{label} 答案回看初始态异常：{data}")
                if len(data["opt"]) < 2 or min(o["h"] for o in data["opt"]) < 39.5 or \
                        any(o["mt"] != "0px" for o in data["opt"]):
                    failures.append(f"{label} 选项 44px/继承 margin 回归：{data['opt']}")
                if len(data["packs"]) != 3 or min(p["h"] for p in data["packs"]) < 39.5 or \
                        any(p["mt"] != "0px" for p in data["packs"]) or \
                        [p["use"] for p in data["packs"]] != ["#i-cup", "#i-heart", "#i-pencil"]:
                    failures.append(f"{label} 题包触控/图标回归：{data['packs']}")
                if len(data["nav"]) != 2 or not all(n["disabled"] for n in data["nav"]) or \
                        min(n["h"] for n in data["nav"]) < 39.5 or any(n["mt"] != "0px" for n in data["nav"]):
                    failures.append(f"{label} 上一题/下一题初始态回归：{data['nav']}")
                if min(data["rowH"] or [0]) < 39.5:
                    failures.append(f"{label} 回看触控回归：{data}")
                # R207：生成钮未满 5/5 时保留在 DOM 但不进视觉；初始高度应为 0。
                if data["goH"] > 1 or not data["finishHidden"] or data["finishVis"]:
                    failures.append(f"{label} 未完成时生成层提前可见：{data}")
                if data["h2Use"] != "#i-cup" or data["emoji"]:
                    failures.append(f"{label} 标题/内容结构图标未本地化：{data}")
                if data["sh"] > 1005:
                    failures.append(f"{label} host 首屏仍超高一屏目标：{data['sh']}")
                ctx.close()

            # 2) host 答题流：自动前进、完成、回看跳题、回改不推走、生成 v1。
            ctx = browser.new_context(viewport={"width": 390, "height": 844})
            ctx.add_init_script(expanded_seed())
            page = ctx.new_page()
            page.goto(f"{base}/?view=mochi", wait_until="domcontentloaded")
            page.wait_for_selector("#mochiStepShell .mc-opt", timeout=10000)
            for i in range(5):
                before = page.evaluate("() => document.getElementById('mochiBox').dataset.step")
                if before != str(i):
                    failures.append(f"第 {i + 1} 题自动前进错位：step={before}")
                    break
                page.evaluate("() => document.querySelector('.mc-q:not([hidden]) .mc-opt').click()")
                page.wait_for_timeout(280)
            done = page.evaluate(r"""() => ({
              step:document.getElementById('mochiBox').dataset.step,
              count:document.getElementById('mochiStepCount')?.textContent||'',
              hans:document.getElementById('mochiBox').dataset.hans,
              review:document.getElementById('mochiReviewCount')?.textContent||'',
              bar:document.getElementById('mochiBar')?.textContent||'',
              makeDisabled:document.getElementById('mochiMake')?.disabled,
              next:document.getElementById('mochiNext')?.textContent||''
            })""")
            print("host_done", done)
            if done["step"] != "4" or done["count"] != "第 5/5 题" or done["hans"] != "00000" or \
                    done["review"] != "已答 5/5" or done["bar"] != "已答 5/5" or \
                    done["makeDisabled"] or done["next"] != "回看答案":
                failures.append(f"host 答完状态回归：{done}")
            page.evaluate("() => { document.getElementById('mochiReview').open = true; document.querySelector('.mc-review-row[data-q=\"0\"]').click(); }")
            page.wait_for_timeout(80)
            page.evaluate("() => document.querySelectorAll('#mochiQ0 .mc-opt')[1].click()")
            page.wait_for_timeout(320)
            edited = page.evaluate(r"""() => ({
              step:document.getElementById('mochiBox').dataset.step,
              hans:document.getElementById('mochiBox').dataset.hans,
              open:document.getElementById('mochiReview')?.open,
              row:document.querySelector('[data-review-a="0"]')?.textContent||''
            })""")
            print("host_edit", edited)
            if edited["step"] != "0" or edited["hans"] != "10000" or edited["open"] or not edited["row"]:
                failures.append(f"回看跳题/回改答案回归：{edited}")
            page.fill("#mochiNick", "小满")
            page.evaluate("() => document.getElementById('mochiMake').click()")
            page.wait_for_timeout(180)
            made = page.evaluate(r"""() => ({
              link:document.getElementById('mochiLink')?.value||'',
              copy:document.getElementById('mochiCopy')?.innerText||'',
              use:document.querySelector('#mochiCopy use')?.getAttribute('href')||''
            })""")
            print("host_made", {**made, "link": made["link"][:70]})
            if "#mc=djF8" not in made["link"] or "复制挑战书" not in made["copy"] or made["use"] != "#i-link":
                failures.append(f"host v1 挑战书生成/复制图标回归：{made}")
            ctx.close()

            # 3) 换一题：停在原题号，只清当前题答案，其他答案与 hqs 保留。
            ctx = browser.new_context(viewport={"width": 390, "height": 844})
            ctx.add_init_script(expanded_seed())
            page = ctx.new_page()
            page.goto(f"{base}/?view=mochi", wait_until="domcontentloaded")
            page.wait_for_selector("#mochiStepShell .mc-opt", timeout=10000)
            page.evaluate("() => document.querySelector('#mochiQ0 .mc-opt').click()")
            page.wait_for_timeout(280)
            page.evaluate("() => document.querySelector('#mochiQ1 .mc-opt').click()")
            page.wait_for_timeout(280)
            page.evaluate("() => document.getElementById('mochiPrev').click()")
            page.wait_for_timeout(60)
            page.evaluate("() => document.getElementById('mochiPrev').click()")
            page.wait_for_timeout(80)
            old_title = page.evaluate("() => document.querySelector('#mochiQ0 .mc-q-t').textContent")
            page.evaluate("() => document.querySelector('#mochiQ0 .mc-reroll').click()")
            page.wait_for_timeout(160)
            rr = page.evaluate(r"""() => ({
              step:document.getElementById('mochiBox').dataset.step,
              hans:document.getElementById('mochiBox').dataset.hans,
              hqs:!!document.getElementById('mochiBox').dataset.hqs,
              title:document.querySelector('#mochiQ0 .mc-q-t')?.textContent||'',
              visible:Array.from(document.querySelectorAll('.mc-q')).map(n=>!n.hidden),
              count:document.getElementById('mochiStepCount')?.textContent||''
            })""")
            print("reroll", rr, "old", old_title)
            if rr["step"] != "0" or rr["hans"] != " 0   " or not rr["hqs"] or \
                    rr["title"] == old_title or rr["visible"] != [True, False, False, False, False] or \
                    rr["count"] != "第 1/5 题":
                failures.append(f"换一题步号/答案保留回归：{rr} old={old_title}")
            # 切题库=整套重出：换题套卷、答案与步数全清，昵称单独护住。
            # R207 后昵称只有 5/5 完成层出现时才可输入；这里先补完真实用户
            # 能走到的那一层，再验证换题库不清昵称。
            page.evaluate("() => document.querySelector('#mochiQ0 .mc-opt').click()")
            page.wait_for_timeout(280)
            for qi in (2, 3, 4):
                page.evaluate(f"() => document.querySelector('#mochiQ{qi} .mc-opt').click()")
            page.wait_for_timeout(120)
            pre_pack = page.evaluate(r"""() => ({
              hans:document.getElementById('mochiBox').dataset.hans||'',
              finishVis:document.getElementById('mochiFinish')?.checkVisibility()
            })""")
            if pre_pack["hans"] != "00000" or not pre_pack["finishVis"]:
                failures.append(f"切题库前补完答案/完成层异常：{pre_pack}")
            page.fill("#mochiNick", "小满")
            page.evaluate("() => document.querySelector('.mc-pack[data-pack=\"love\"]').click()")
            page.wait_for_timeout(140)
            pack_reset = page.evaluate(r"""() => ({
              hans:document.getElementById('mochiBox').dataset.hans||'',
              step:document.getElementById('mochiBox').dataset.step||'',
              hqs:!!document.getElementById('mochiBox').dataset.hqs,
              nick:document.getElementById('mochiNick')?.value||'',
              finishHidden:document.getElementById('mochiFinish')?.hidden,
              on:document.querySelector('.mc-pack.on')?.getAttribute('data-pack')||'',
              selected:document.querySelectorAll('.mc-opt.on').length,
              count:document.getElementById('mochiStepCount')?.textContent||''
            })""")
            print("pack_reset", pack_reset)
            if pack_reset["hans"] or pack_reset["step"] != "0" or pack_reset["hqs"] or \
                    pack_reset["nick"] != "小满" or not pack_reset["finishHidden"] or \
                    pack_reset["on"] != "love" or \
                    pack_reset["selected"] or pack_reset["count"] != "第 1/5 题":
                failures.append(f"切题库重置/昵称保留回归：{pack_reset}")
            ctx.close()

            # 4) 自写题：逐题 disclosure、模板填充隐藏输入、v3 生成。
            ctx = browser.new_context(viewport={"width": 390, "height": 844})
            ctx.add_init_script(expanded_seed())
            page = ctx.new_page()
            page.goto(f"{base}/?view=mochi", wait_until="domcontentloaded")
            page.wait_for_selector(".mc-pack[data-pack='custom']", timeout=10000)
            page.evaluate("() => document.querySelector('.mc-pack[data-pack=\"custom\"]').click()")
            page.wait_for_timeout(120)
            custom0 = page.evaluate(r"""() => ({
              eqs:document.querySelectorAll('.mc-eq').length,
              open:Array.from(document.querySelectorAll('.mc-eq')).map(n=>n.open),
              summaryH:Array.from(document.querySelectorAll('.mc-eq>summary')).map(n=>n.getBoundingClientRect().height),
              sh:document.documentElement.scrollHeight
            })""")
            print("custom_initial", custom0)
            if custom0["eqs"] != 5 or custom0["open"] != [True, False, False, False, False] or \
                    min(custom0["summaryH"]) < 39.5 or custom0["sh"] > 1550:
                failures.append(f"自写题逐题收纳回归：{custom0}")
            page.evaluate("() => document.querySelector('[data-mc=\"tpl\"][data-pk=\"bestie\"]').click()")
            page.wait_for_timeout(80)
            filled = page.evaluate(r"""() => Array.from(document.querySelectorAll('.mc-eq')).map(n=>({
              q:n.querySelector('.mc-eq-t').value,
              os:Array.from(n.querySelectorAll('.mc-eo-t')).map(x=>x.value).filter(Boolean).length
            }))""")
            if len(filled) != 5 or not all(x["q"] and x["os"] >= 2 for x in filled):
                failures.append(f"自写题模板填充回归：{filled}")
            page.evaluate("""() => document.querySelectorAll('.mc-eq').forEach(n => {
              const r = n.querySelector('input[type="radio"][value="0"]');
              if (r) r.checked = true;
            })""")
            page.fill("#mochiNick", "小满")
            page.evaluate("() => document.getElementById('mochiMakeC').click()")
            page.wait_for_timeout(180)
            made_c = page.evaluate(r"""() => ({
              link:document.getElementById('mochiLink')?.value||'',
              use:document.querySelector('#mochiCopy use')?.getAttribute('href')||'',
              text:document.getElementById('mochiBox')?.innerText||''
            })""")
            print("custom_made", {"len": len(made_c["link"]), "use": made_c["use"], "head": made_c["text"][:40]})
            if "#mc=djN" not in made_c["link"] or made_c["use"] != "#i-link":
                failures.append(f"自写题 v3 生成/复制图标回归：{made_c}")
            ctx.close()

            # 5) 受邀 v1：首屏紧凑、一题一屏、答完出结果。
            ctx = browser.new_context(viewport={"width": 390, "height": 667})
            ctx.add_init_script(expanded_seed())
            page = ctx.new_page()
            page.goto(f"{base}/?view=mochi{GUEST_HASH}", wait_until="domcontentloaded")
            page.wait_for_selector("#mochiStepShell .mc-opt", timeout=10000)
            guest0 = page.evaluate(r"""() => ({
              sh:document.documentElement.scrollHeight,
              qs:document.querySelectorAll('.mc-q').length,
              hidden:Array.from(document.querySelectorAll('.mc-q')).map(n=>n.hidden),
              count:document.getElementById('mochiStepCount')?.textContent||'',
              doneDisabled:document.getElementById('mochiDone')?.disabled,
              rerolls:document.querySelectorAll('.mc-reroll').length
            })""")
            print("guest_initial", guest0)
            if guest0["sh"] > 830 or guest0["qs"] != 5 or \
                    guest0["hidden"] != [False, True, True, True, True] or \
                    guest0["count"] != "第 1/5 题" or not guest0["doneDisabled"] or guest0["rerolls"]:
                failures.append(f"受邀首屏/换题权限回归：{guest0}")
            # 同一受邀模式里换另一份挑战书，旧答案不得跨载荷粘贴。
            page.evaluate("() => document.querySelector('.mc-q:not([hidden]) .mc-opt').click()")
            page.wait_for_timeout(280)
            page.evaluate(f"() => {{ location.hash = '{GUEST_LOVE_HASH}'; }}")
            page.wait_for_timeout(180)
            switched = page.evaluate(r"""() => ({
              hans:document.getElementById('mochiBox').dataset.hans||'',
              step:document.getElementById('mochiBox').dataset.step||'',
              selected:document.querySelectorAll('.mc-opt.on').length,
              count:document.getElementById('mochiStepCount')?.textContent||''
            })""")
            print("guest_switch_payload", switched)
            if switched["hans"] or switched["step"] != "0" or switched["selected"] or switched["count"] != "第 1/5 题":
                failures.append(f"受邀换载荷后旧答案粘连：{switched}")
            # 回到 bestie 载荷完成结果链验证。
            page.evaluate(f"() => {{ location.hash = '{GUEST_HASH}'; }}")
            page.wait_for_timeout(180)
            for _ in range(5):
                page.evaluate("() => document.querySelector('.mc-q:not([hidden]) .mc-opt').click()")
                page.wait_for_timeout(280)
            guest_done = page.evaluate(r"""() => ({
              doneDisabled:document.getElementById('mochiDone')?.disabled,
              review:document.getElementById('mochiReviewCount')?.textContent||''
            })""")
            if guest_done["doneDisabled"] or guest_done["review"] != "已答 5/5":
                failures.append(f"受邀答完状态回归：{guest_done}")
            page.evaluate("() => document.getElementById('mochiDone').click()")
            page.wait_for_timeout(180)
            result = page.evaluate(r"""() => ({
              text:document.getElementById('mochiBox')?.innerText||'',
              shareUse:document.querySelector('#mochiShare use')?.getAttribute('href')||''
            })""")
            print("guest_result", result["text"][:90], result["shareUse"])
            if "默契结果" not in result["text"] or "100 分" not in result["text"] or result["shareUse"] != "#i-download":
                failures.append(f"受邀结果/证书图标回归：{result}")
            page.screenshot(path="/home/ubuntu/repos/r37-probe-guest.png", full_page=False)
            ctx.close()
            browser.close()
    finally:
        srv.terminate()
        try:
            srv.wait(timeout=5)
        except subprocess.TimeoutExpired:
            srv.kill()
    if failures:
        print("probe_round37_mochi_stepper FAIL")
        for f in failures:
            print(" -", f)
        return 1
    print("probe_round37_mochi_stepper PASS")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
