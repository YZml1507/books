"""probe_round47_renge_actions.py — 第四十七轮五行人格结果层级闸。

用户可见口径：
  1. 结果先看见「我是谁」，一句判词后立即出现唯一「聊聊这型」+ 次级「分享图」，
     不再是 4+1 行按钮墙。
  2. 三段解释保持完整可读；「看完整命盘」保留为显眼三级入口；
     小红书文案/帮 TA 收进默认关闭、键盘可开的更多玩法。
  3. 标题/提交/动作/折叠/品牌结构图标全部本地 SVG，不押系统 emoji；
     分享图、复制、帮 TA、完整命盘链路不被重排破坏。
"""
from __future__ import annotations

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
from probes.probe_round29_daily_card import expanded_seed  # noqa: E402

VPS = (("desktop", {"width": 1280, "height": 800}),
       ("mobile844", {"width": 390, "height": 844}),
       ("mobile667", {"width": 390, "height": 667}),
       ("narrow568", {"width": 320, "height": 568}))


def main() -> int:
    try:
        from playwright.sync_api import sync_playwright
    except ImportError:
        print("probe_round47_renge_actions SKIP-ENV: playwright 未安装")
        return 2
    app_port = next((p for p in range(8876, 8906) if free_port(p)), None)
    if app_port is None:
        print("probe_round47_renge_actions SKIP-ENV: 无空闲端口")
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
            print("probe_round47_renge_actions SKIP-ENV: 服务未就绪")
            return 2
        base = f"http://127.0.0.1:{app_port}"
        with sync_playwright() as pw:
            browser = pw.chromium.launch()
            for label, vp in VPS:
                ctx = browser.new_context(viewport=vp, service_workers="block")
                ctx.add_init_script(expanded_seed())
                page = ctx.new_page()
                errors: list[str] = []
                page.on("pageerror", lambda e: errors.append(str(e)))
                page.goto(base, wait_until="domcontentloaded")
                page.wait_for_timeout(500)
                page.evaluate("() => showView('renge')")
                page.wait_for_selector(".renge-card", timeout=10000)
                page.wait_for_timeout(400)

                form = page.evaluate(r"""() => {
                  const q=s=>document.querySelector(s);
                  const structural=[q('#view-renge h2')?.innerText,q('#rgSubmit')?.innerText].join('\n');
                  return {
                    ox:document.documentElement.scrollWidth-document.documentElement.clientWidth,
                    h2Use:q('#view-renge h2 use')?.getAttribute('href')||'',
                    submitUse:q('#rgSubmit use')?.getAttribute('href')||'',
                    submitH:q('#rgSubmit')?.getBoundingClientRect().height||0,
                    structural,
                    badStructural:/[\u{1F300}-\u{1FAFF}✨📸📕]/u.test(structural)
                  };
                }""")
                print(label, "renge form", json.dumps(form, ensure_ascii=False))
                if form["ox"] > 0 or form["badStructural"] or \
                        form["h2Use"] != "#i-sparkle" or form["submitUse"] != "#i-sparkle" or \
                        form["submitH"] < 42:
                    failures.append(f"{label} 五行人格表单/本地图标回归：{form}")

                res = page.evaluate(r"""() => {
                  const q=s=>document.querySelector('.renge-card '+s),qa=s=>Array.from(document.querySelectorAll('.renge-card '+s));
                  const card=document.querySelector('.renge-card'),cr=card.getBoundingClientRect();
                  const ry=e=>e?Math.round(e.getBoundingClientRect().top-cr.top):null;
                  const actionBtns=qa('.rg-result-actions button');
                  const structural=[card.querySelector('h2')?.innerText,q('.rg-result-actions')?.innerText,
                    q('#rgFull')?.innerText,q('.rg-more>summary')?.innerText,q('.card-brand')?.innerText].join('\n');
                  return {
                    ox:document.documentElement.scrollWidth-document.documentElement.clientWidth,
                    cardH:Math.round(cr.height),topH:Math.round(q('.rg-top').getBoundingClientRect().height),
                    heroY:ry(q('.rg-hero')),nickY:ry(q('.renge-nick')),barsY:ry(q('.rg-fes')),
                    l0Y:ry(q('.renge-l0')),actionsY:ry(q('.rg-result-actions')),lineY:ry(q('.renge-line')),
                    fullY:ry(q('#rgFull')),moreY:ry(q('.rg-more')),brandY:ry(q('.card-brand')),
                    order:['.rg-hero','.renge-nick','.rg-fes','.renge-l0','.rg-result-actions','.renge-line','#rgFull','.rg-more','.card-brand'].map(s=>ry(q(s))),
                    chatCount:qa('[data-chat-entry]').length,
                    shareCount:document.querySelectorAll('#rgPoster').length,
                    brandCount:qa('.card-brand').length,
                    actionIds:actionBtns.map(b=>b.id||b.innerText.trim()),
                    actionRows:actionBtns.map(b=>Math.round(b.getBoundingClientRect().top)),
                    actionHs:actionBtns.map(b=>Math.round(b.getBoundingClientRect().height)),
                    chatBg:getComputedStyle(actionBtns[0]).backgroundImage,
                    shareBg:getComputedStyle(document.querySelector('#rgPoster')).backgroundImage,
                    sharePos:getComputedStyle(document.querySelector('#rgPoster')).position,
                    uses:{chat:q('.rg-result-actions [data-chat-entry] use')?.getAttribute('href'),
                          share:q('#rgPoster use')?.getAttribute('href'),
                          full:q('#rgFull use')?.getAttribute('href'),
                          more:q('.rg-more>summary use')?.getAttribute('href'),
                          brand:q('.card-brand use')?.getAttribute('href')},
                    lines:qa('.renge-line').map(p=>p.innerText),
                    lineAlign:getComputedStyle(q('.renge-line')).textAlign,
                    moreOpen:q('.rg-more').open,
                    moreText:q('.rg-more').textContent,
                    moreInner:q('.rg-more').innerText,
                    structural,
                    badStructural:/[\u{1F300}-\u{1FAFF}✨📸📕]/u.test(structural)
                  };
                }""")
                print(label, "renge result", json.dumps(res, ensure_ascii=False))
                if errors:
                    failures.append(f"{label} 五行人格结果 JS 错误：{errors}")
                if res["ox"] > 0 or res["badStructural"]:
                    failures.append(f"{label} 结果横溢/结构 emoji 回归：{res}")
                if res["actionIds"][:2] != ["聊聊这型", "rgPoster"] or \
                        res["chatCount"] != 1 or res["shareCount"] != 1 or res["brandCount"] != 1:
                    failures.append(f"{label} 读后动作/品牌唯一性回归：{res}")
                if res["sharePos"] == "absolute" or \
                        "linear-gradient" not in res["chatBg"] or \
                        "linear-gradient" in res["shareBg"]:
                    failures.append(f"{label} 读后动作主次/静态流回归：{res}")
                if res["uses"] != {"chat": "#i-chat", "share": "#i-download", "full": "#i-search", "more": "#i-sparkle", "brand": "#i-bear"}:
                    failures.append(f"{label} 结果本地 SVG 回归：{res['uses']}")
                order = res["order"]
                # 桌面是「形象在左、身份/判词/动作在右」的双列头：小熊与昵称横向同层，
                # 不要求 hero top 先于 nick；只需都在解释前，右侧身份链保持顺序。
                if label == "desktop":
                    order_ok = order[0] < order[5] and order[1] < order[2] < order[3] < order[4] < order[5] < order[6] < order[7] < order[8]
                else:
                    order_ok = 0 <= order[0] < order[1] < order[2] < order[3] < order[4] < order[5] < order[6] < order[7] < order[8]
                if not order_ok:
                    failures.append(f"{label} 人格结果层级顺序回归：{order}")
                if res["actionsY"] > 380:
                    failures.append(f"{label} 聊/分享未前移：{res['actionsY']}")
                if len(set(res["actionRows"])) > 2 or min(res["actionHs"]) < 42:
                    failures.append(f"{label} 聊/分享行数或触控回归：{res}")
                if len(res["lines"]) != 3 or any(len(x) < 10 for x in res["lines"]):
                    failures.append(f"{label} 三段解释缺失：{res['lines']}")
                if res["lineAlign"] != "left":
                    failures.append(f"{label} 长解释仍居中对齐：{res['lineAlign']}")
                if res["moreOpen"] or "复制小红书文案" not in res["moreText"] or \
                        "帮 TA 也测一型" not in res["moreText"] or \
                        res["moreInner"] != "复制文案 · 帮 TA 测":
                    failures.append(f"{label} 更多玩法默认折叠回归：{res}")
                if label == "desktop" and res["cardH"] > 520:
                    failures.append(f"{label} 桌面结果未显著降高：{res['cardH']}")
                if label in ("mobile844", "mobile667") and res["cardH"] > 720:
                    failures.append(f"{label} 移动结果未降到目标：{res['cardH']}")
                if label == "narrow568" and res["cardH"] > 790:
                    failures.append(f"{label} 320 结果未显著降高：{res['cardH']}")

                # 聊天入口真实打开侧栏；关闭后继续测结果动作。
                page.evaluate("document.querySelector('.renge-card [data-chat-entry]').click()")
                page.wait_for_timeout(250)
                chat_open = page.evaluate("document.querySelector('#recentSidebar')?.classList.contains('open')")
                print(label, "chat entry open", chat_open)
                if not chat_open:
                    failures.append(f"{label} 聊聊这型未打开聊天侧栏")
                page.evaluate("document.querySelector('#recentClose')?.click()")
                page.wait_for_timeout(150)

                # 更多玩法键盘可开；复制仍走原 clipboard 链路。
                page.evaluate("document.querySelector('.rg-more>summary').focus()")
                page.keyboard.press("Enter")
                page.wait_for_timeout(100)
                fold = page.evaluate(r"""() => {
                  const d=document.querySelector('.rg-more');
                  const x=document.querySelector('#rgXhs'),a=document.querySelector('#rgAgain');
                  return {open:d.open,txt:d.innerText,
                          xh:x.getBoundingClientRect().height,ah:a.getBoundingClientRect().height,
                          xuse:x.querySelector('use')?.getAttribute('href'),
                          ause:a.querySelector('use')?.getAttribute('href')};
                }""")
                print(label, "more fold", json.dumps(fold, ensure_ascii=False))
                if not fold["open"] or "复制小红书文案" not in fold["txt"] or \
                        "帮 TA 也测一型" not in fold["txt"] or fold["xh"] < 42 or fold["ah"] < 42 or \
                        fold["xuse"] != "#i-scroll" or fold["ause"] != "#i-user":
                    failures.append(f"{label} 更多玩法键盘展开回归：{fold}")
                page.evaluate(r"""() => {
                  Object.defineProperty(navigator, 'clipboard', {
                    configurable:true,
                    value:{writeText:(t)=>{window.__rgCopied=t;return Promise.resolve();}}
                  });
                }""")
                page.evaluate("document.querySelector('#rgXhs').click()")
                page.wait_for_timeout(250)
                copied = page.evaluate("window.__rgCopied || ''")
                print(label, "xhs copied", copied[:80])
                if "我的五行人格" not in copied or "/?view=renge" not in copied:
                    failures.append(f"{label} 小红书文案复制链路回归：{copied[:100]}")

                # 帮 TA 仍重置表单/结果；再测一次保证重算路径不受折叠影响。
                page.evaluate("document.querySelector('#rgAgain').click()")
                page.wait_for_timeout(200)
                again = page.evaluate(r"""() => ({
                  year:document.querySelector('#rg_year').value,
                  month:document.querySelector('#rg_month').value,
                  day:document.querySelector('#rg_day').value,
                  empty:document.querySelector('#rgResult').innerText
                })""")
                print(label, "again reset", json.dumps(again, ensure_ascii=False))
                if (again["year"], again["month"], again["day"]) != ("", "", "") or \
                        "换 TA 的生日" not in again["empty"]:
                    failures.append(f"{label} 帮 TA 重测链路回归：{again}")
                page.fill('#rg_year', '2001')
                page.fill('#rg_month', '9')
                page.fill('#rg_day', '18')
                page.evaluate("document.querySelector('#rgSubmit').click()")
                page.wait_for_selector(".renge-card", timeout=10000)
                page.wait_for_timeout(250)

                # 分享图真实生成 modal。
                page.evaluate("document.querySelector('#rgPoster').click()")
                page.wait_for_selector(".poster-modal-backdrop.open .poster-modal-img", timeout=10000)
                poster = page.evaluate(r"""() => ({
                  open:!!document.querySelector('.poster-modal-backdrop.open'),
                  img:!!document.querySelector('.poster-modal-backdrop.open .poster-modal-img')
                })""")
                print(label, "renge poster", poster)
                if not poster["open"] or not poster["img"]:
                    failures.append(f"{label} 人格分享图打开回归：{poster}")
                page.evaluate("document.querySelector('.poster-modal-close')?.click()")
                page.wait_for_timeout(100)

                # 完整命盘仍回填生日并触发排盘结果。
                page.evaluate("document.querySelector('#rgFull').click()")
                page.wait_for_selector(".bazi-result-card", timeout=12000)
                full = page.evaluate(r"""() => ({
                  active:document.querySelector('#view-bazi')?.classList.contains('active'),
                  year:document.querySelector('#year')?.value,
                  month:document.querySelector('#month')?.value,
                  day:document.querySelector('#day')?.value,
                  result:!!document.querySelector('.bazi-result-card')
                })""")
                print(label, "full bazi", json.dumps(full, ensure_ascii=False))
                if not full["active"] or not full["result"] or \
                        (full["year"], full["month"], full["day"]) != ("2001", "9", "18"):
                    failures.append(f"{label} 完整命盘回填/触发链路回归：{full}")
                if errors:
                    failures.append(f"{label} 五行人格交互后 JS 错误：{errors}")
                ctx.close()
            browser.close()
    finally:
        srv.terminate()
        try:
            srv.wait(timeout=6)
        except Exception:
            srv.kill()
    if failures:
        print("probe_round47_renge_actions FAIL:")
        for f in failures:
            print(" -", f)
        return 1
    print("probe_round47_renge_actions PASS")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
