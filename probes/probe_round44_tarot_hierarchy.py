"""probe_round44_tarot_hierarchy.py — 第四十四轮塔罗结果层级闸。

用户可见口径：
  1. warm.reply 稳定结构拆成「这组牌的答案 → 读后动作 → 逐牌指引」，
     答案不改写，逐牌行保留位置/位置说明/指引原文。
  2. 「聊聊这件事」是唯一聊天入口且为一级动作；「分享图」为次级静态流动作，
     不再沉到逐牌依据/cross-ref/tail-hook 之后。
  3. 逐牌象征、统计、问题复述收进默认关闭的「细看逐牌依据」，DOM 事实完整，
     键盘可展开。
  4. 三牌、单牌、二选一均不丢行；标题/串牌/echo/cross-ref/分享/依据折叠
     使用本地 SVG，不押系统 emoji。
"""
from __future__ import annotations

import datetime as dt
import http.client
import json
import os
import subprocess
import sys
import time
import urllib.request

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


def post_tarot(port: int, body: dict) -> dict:
    data = json.dumps(body).encode()
    req = urllib.request.Request(
        f"http://127.0.0.1:{port}/api/tarot", data=data,
        headers={"Content-Type": "application/json"})
    return json.load(urllib.request.urlopen(req, timeout=8))


def main() -> int:
    try:
        from playwright.sync_api import sync_playwright
    except ImportError:
        print("probe_round44_tarot_hierarchy SKIP-ENV: playwright 未安装")
        return 2
    app_port = next((p for p in range(8815, 8845) if free_port(p)), None)
    if app_port is None:
        print("probe_round44_tarot_hierarchy SKIP-ENV: 无空闲端口")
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
            print("probe_round44_tarot_hierarchy SKIP-ENV: 服务未就绪")
            return 2
        base = f"http://127.0.0.1:{app_port}"
        question = "这段感情怎么走？"
        api = post_tarot(app_port, {
            "n": 3, "spread": "time", "question": question,
            "seed": 42, "client_date": dt.date.today().isoformat()})
        expected_answer = (api.get("warm", {}).get("reply") or [""])[-1]
        expected_details = len(api.get("warm", {}).get("details") or [])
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
                page.evaluate("() => showView('tarot')")
                page.wait_for_timeout(120)
                page.fill("#tr_question", question)
                page.evaluate("document.querySelector('#tr_seed').value='42'")
                page.click("#trQ3")
                page.wait_for_selector(".tarot-result-card .tr-answer-card", timeout=10000)
                page.wait_for_timeout(500)
                res = page.evaluate(r"""() => {
                  const q=s=>document.querySelector(s),qa=s=>Array.from(document.querySelectorAll(s));
                  const card=q('.tarot-result-card'),cr=card.getBoundingClientRect();
                  const y=e=>e?Math.round(e.getBoundingClientRect().top-cr.top):null;
                  const chat=q('.tr-result-actions [data-chat-entry]'),share=q('#shareTarot');
                  const structural=['#trResult h2','.tarot-deep summary','.tr-cross-ref','.tr-result-actions','.tr-details-fold>summary','.tr-echo']
                    .map(s=>q(s)?.innerText||'').join('\n');
                  return {
                    ox:document.documentElement.scrollWidth-document.documentElement.clientWidth,
                    cardH:Math.round(cr.height),
                    formUse:q('#view-tarot h2 use')?.getAttribute('href')||'',
                    h2use:q('#trResult h2 use')?.getAttribute('href')||'',
                    answerText:q('.tr-answer-card')?.innerText||'',
                    answerY:y(q('.tr-answer-card')),
                    actionsY:y(q('.tr-result-actions')),
                    guideY:y(q('.tr-guide-list')),
                    detailY:y(q('.tr-details-fold')),
                    crossY:y(q('.tr-cross-ref')),
                    tailY:y(q('.tail-hook')),
                    order:['.tr-answer-card','.tr-result-actions','.tr-guide-list','.tr-details-fold','.tr-cross-ref','.tail-hook'].map(sel=>y(q(sel))),
                    actionIds:qa('.tr-result-actions button').map(b=>b.id||b.innerText.trim()),
                    chatCount:qa('#trResult [data-chat-entry]').length,
                    shareCount:qa('#shareTarot').length,
                    sharePos:share?getComputedStyle(share).position:'',
                    chatBg:chat?getComputedStyle(chat).backgroundImage:'',
                    shareBg:share?getComputedStyle(share).backgroundImage:'',
                    chatUse:chat?.querySelector('use')?.getAttribute('href')||'',
                    shareUse:share?.querySelector('use')?.getAttribute('href')||'',
                    guideRows:qa('.tr-guide-row').map(r=>({pos:r.querySelector('.tr-guide-pos')?.innerText||'',txt:r.querySelector('p')?.innerText||'',h:r.getBoundingClientRect().height})),
                    lead:q('.tr-guide-lead')?.innerText||'',
                    detailOpen:q('.tr-details-fold')?.open,
                    detailCount:qa('.tr-details-fold .interp-sec').length,
                    detailText:q('.tr-details-fold')?.textContent||'',
                    detailUse:q('.tr-details-fold>summary use')?.getAttribute('href')||'',
                    deepUse:q('.tarot-deep summary use')?.getAttribute('href')||'',
                    crossUse:q('.tr-cross-ref use')?.getAttribute('href')||'',
                    structural,
                    badStructural:/[\u{1F300}-\u{1FAFF}🔮📸✨🃏]/u.test(structural),
                    synthesis:q('.tarot-synthesis')?.innerText||'',
                    meaningCount:qa('.tarot-meaning').length
                  };
                }""")
                print(label, "tarot hierarchy", json.dumps(res, ensure_ascii=False))
                if errors:
                    failures.append(f"{label} 塔罗结果 JS 错误：{errors}")
                if res["ox"] > 0 or res["badStructural"]:
                    failures.append(f"{label} 塔罗横溢/结构 emoji 回归：{res}")
                if res["formUse"] != "#i-sparkle" or res["h2use"] != "#i-sparkle":
                    failures.append(f"{label} 塔罗标题本地 SVG 回归：{res}")
                if expected_answer not in res["answerText"]:
                    failures.append(f"{label} 答案卡未保留后端收尾答案：{res['answerText']}")
                if res["actionIds"][:2] != ["聊聊这件事", "shareTarot"] or \
                        res["chatCount"] != 1 or res["shareCount"] != 1:
                    failures.append(f"{label} 读后动作顺序/唯一性回归：{res}")
                if res["sharePos"] != "static" or res["chatUse"] != "#i-chat" or \
                        res["shareUse"] != "#i-download" or \
                        "linear-gradient" not in res["chatBg"] or \
                        "linear-gradient" in res["shareBg"]:
                    failures.append(f"{label} 动作静态流/主次/图标回归：{res}")
                order = res["order"]
                if not (0 < order[0] < order[1] < order[2] < order[3] < order[4] < order[5]):
                    failures.append(f"{label} 塔罗层级顺序回归：{order}")
                if len(res["guideRows"]) != 3 or \
                        [r["pos"].splitlines()[0] for r in res["guideRows"]] != ["过去", "现在", "未来"]:
                    failures.append(f"{label} 三牌逐牌指引行回归：{res['guideRows']}")
                if not all(r["txt"] and "说「" in r["txt"] for r in res["guideRows"]):
                    failures.append(f"{label} 逐牌指引原文残缺的：{res['guideRows']}")
                if not any("留下的影响" in r["pos"] for r in res["guideRows"]):
                    failures.append(f"{label} 位置说明丢失：{res['guideRows']}")
                if question not in res["lead"] or "每张牌这样说" not in res["lead"]:
                    failures.append(f"{label} 引导语丢失：{res['lead']}")
                mobile_like = label in ("mobile844", "mobile667", "narrow568")
                if mobile_like and res["actionsY"] > (1180 if label == "narrow568" else 1120):
                    failures.append(f"{label} 移动读后动作未显著前移：{res['actionsY']}")
                # R100 桌面结果牌从 140×210 放成 180×270 后，动作合理
                # 随牌阵略下移；闸仍防它重新沉到逐牌依据/串台文案之后。
                if label == "desktop" and res["actionsY"] > 1020:
                    failures.append(f"{label} 桌面读后动作未显著前移：{res['actionsY']}")
                if res["detailOpen"] or res["detailCount"] != expected_details or \
                        "牌面统计" not in res["detailText"] or question not in res["detailText"]:
                    failures.append(f"{label} 逐牌依据折叠/事实完整回归：{res}")
                if res["detailUse"] != "#i-search" or res["deepUse"] != "#i-oracle" or \
                        res["crossUse"] != "#i-oracle":
                    failures.append(f"{label} 折叠/cross-ref 本地 SVG 回归：{res}")
                if not res["synthesis"] or res["meaningCount"] != 3:
                    failures.append(f"{label} 既有综合叙事/牌义折叠回归：{res}")

                # 依据键盘真实展开。
                page.evaluate("document.querySelector('.tr-details-fold>summary').focus()")
                page.keyboard.press("Enter")
                page.wait_for_timeout(90)
                det = page.evaluate(r"""() => {
                  const d=document.querySelector('.tr-details-fold');
                  const sec=d.querySelector('.interp-sec');
                  return {open:d.open,h:sec?sec.getBoundingClientRect().height:0,
                          txt:d.innerText};
                }""")
                print(label, "details fold open", json.dumps(det, ensure_ascii=False))
                if not det["open"] or det["h"] <= 0 or "牌面统计" not in det["txt"]:
                    failures.append(f"{label} 逐牌依据展开回归：{det}")

                # 分享图真实生成 modal。
                page.evaluate("document.querySelector('#shareTarot').click()")
                page.wait_for_selector(".poster-modal-backdrop.open .poster-modal-img", timeout=10000)
                poster = page.evaluate(r"""() => ({
                  open:!!document.querySelector('.poster-modal-backdrop.open'),
                  img:!!document.querySelector('.poster-modal-backdrop.open .poster-modal-img')
                })""")
                print(label, "tarot poster", poster)
                if not poster["open"] or not poster["img"]:
                    failures.append(f"{label} 分享图打开回归：{poster}")
                page.evaluate("document.querySelector('.poster-modal-close')?.click()")
                page.wait_for_timeout(120)

                if label == "mobile844":
                    # 单牌：同样拆答案/动作/一行指引，不出现复数串牌。
                    page.fill("#tr_question", "今天适合表白吗？")
                    page.evaluate("document.querySelector('#tr_seed').value='42'")
                    page.click("#trQ1")
                    page.wait_for_timeout(900)
                    one = page.evaluate(r"""() => ({
                      answers:document.querySelectorAll('.tr-answer-card p').length,
                      rows:document.querySelectorAll('.tr-guide-row').length,
                      deep:!!document.querySelector('.tarot-deep'),
                      chat:document.querySelectorAll('#trResult [data-chat-entry]').length,
                      share:document.querySelectorAll('#shareTarot').length,
                      details:document.querySelectorAll('.tr-details-fold .interp-sec').length
                    })""")
                    print(label, "tarot one", one)
                    if one["answers"] != 1 or one["rows"] != 1 or one["deep"] or \
                            one["chat"] != 1 or one["share"] != 1 or one["details"] < 1:
                        failures.append(f"{label} 单牌结构回归：{one}")

                    # 二选一：A/B 对比与综合答案都进答案卡，5 行指引不丢。
                    page.evaluate("""
                      document.querySelector('#tr_question').value='选A还是B';
                      document.querySelector('#tr_seed').value='42';
                      document.querySelector('#tr_spread').value='choose';
                      document.querySelector('#trSubmit').click();
                    """)
                    page.wait_for_timeout(1000)
                    five = page.evaluate(r"""() => ({
                      answers:[...document.querySelectorAll('.tr-answer-card p')].map(x=>x.innerText),
                      rows:document.querySelectorAll('.tr-guide-row').length,
                      details:document.querySelectorAll('.tr-details-fold .interp-sec').length,
                      labels:[...document.querySelectorAll('.tr-guide-pos')].map(x=>x.innerText.split('\n')[0])
                    })""")
                    print(label, "tarot choose", json.dumps(five, ensure_ascii=False))
                    if len(five["answers"]) < 2 or five["rows"] != 5 or \
                            not any("两边摆一块看" in x for x in five["answers"]) or \
                            not any("综合来看" in x for x in five["answers"]) or \
                            "选项A" not in five["labels"] or "选项B" not in five["labels"]:
                        failures.append(f"{label} 二选一结构回归：{five}")
                if errors:
                    failures.append(f"{label} 塔罗交互后 JS 错误：{errors}")
                ctx.close()
            browser.close()
    finally:
        srv.terminate()
        try:
            srv.wait(timeout=8)
        except Exception:
            srv.kill()
    if failures:
        print("probe_round44_tarot_hierarchy FAIL")
        for f in failures:
            print(" -", f)
        return 1
    print("probe_round44_tarot_hierarchy PASS")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
