"""probe_round46_dream_hierarchy.py — 第四十六轮解梦首填/结果层级闸。

用户可见口径：
  1. 首填先能写：textarea 紧凑起步、随输入增高；高频梦默认折叠，提交钮
     在 320×568 首屏不被底部导航盖住。
  2. 结果先被接住：回显/安抚后立即出现唯一「聊聊这个梦」+ 次级「梦卡图」，
     小动作明确先于象征细节。
  3. 每张象征卡保留名称/插画/先放心/现代回声；册子注、想想最近、细节分叉
     收进默认关闭 details，事实仍在 DOM，键盘可展开。
  4. 标题/提交/小动作/分享/折叠等结构图标使用本地 SVG，不押系统 emoji；
     AI 润色仍插在结果卡内、tail-hook 前。
"""
from __future__ import annotations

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

DREAM_TEXT = "梦见牙齿掉了还出血，被人追着跑看不清脸，最后掉进水里"


def post_dream(port: int, text: str) -> dict:
    data = json.dumps({"text": text}).encode()
    req = urllib.request.Request(
        f"http://127.0.0.1:{port}/api/dream", data=data,
        headers={"Content-Type": "application/json"})
    return json.load(urllib.request.urlopen(req, timeout=8))


def main() -> int:
    try:
        from playwright.sync_api import sync_playwright
    except ImportError:
        print("probe_round46_dream_hierarchy SKIP-ENV: playwright 未安装")
        return 2
    app_port = next((p for p in range(8845, 8875) if free_port(p)), None)
    if app_port is None:
        print("probe_round46_dream_hierarchy SKIP-ENV: 无空闲端口")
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
            print("probe_round46_dream_hierarchy SKIP-ENV: 服务未就绪")
            return 2
        base = f"http://127.0.0.1:{app_port}"
        api = post_dream(app_port, DREAM_TEXT)
        first = (api.get("symbols") or [{}])[0]
        if not first.get("varlines"):
            print("probe_round46_dream_hierarchy SKIP-ENV: 样例未命中细节分叉")
            return 2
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
                page.evaluate("() => showView('dream')")
                page.wait_for_timeout(120)

                initial = page.evaluate(r"""() => {
                  const q=s=>document.querySelector(s),qa=s=>Array.from(document.querySelectorAll(s));
                  const r=e=>e?e.getBoundingClientRect().toJSON():null;
                  const structural=['#view-dream h2','.dm-chip-fold>summary','#dmSubmit']
                    .map(s=>q(s)?.innerText||'').join('\n');
                  return {
                    ox:document.documentElement.scrollWidth-document.documentElement.clientWidth,
                    h2:r(q('#view-dream h2')),panel:r(q('.dm-panel')),head:r(q('.dm-panel-head')),
                    ta:r(q('#dm_text')),fold:r(q('.dm-chip-fold')),submit:r(q('#dmSubmit')),nav:r(q('.bottom-nav')),
                    foldOpen:q('.dm-chip-fold')?.open,
                    foldText:q('.dm-chip-fold')?.innerText||'',
                    chips:qa('.dm-chip').length,
                    chipH:q('.dm-chip')?.getBoundingClientRect().height||0,
                    titleUse:q('#view-dream h2 use')?.getAttribute('href')||'',
                    submitUse:q('#dmSubmit use')?.getAttribute('href')||'',
                    foldUse:q('.dm-chip-fold>summary use')?.getAttribute('href')||'',
                    structural,
                    badStructural:/[\u{1F300}-\u{1FAFF}🌙📖💭🌱📷]/u.test(structural)
                  };
                }""")
                print(label, "dream initial", json.dumps(initial, ensure_ascii=False))
                if errors:
                    failures.append(f"{label} 解梦首填 JS 错误：{errors}")
                if initial["ox"] > 0 or initial["badStructural"]:
                    failures.append(f"{label} 首填横溢/结构 emoji 回归：{initial}")
                if initial["titleUse"] != "#i-moon" or initial["submitUse"] != "#i-moon" or \
                        initial["foldUse"] != "#i-sparkle":
                    failures.append(f"{label} 首填本地 SVG 回归：{initial}")
                if initial["foldOpen"] or initial["chips"] != 8 or \
                        "被追" in initial["foldText"]:
                    failures.append(f"{label} 高频梦默认折叠回归：{initial}")
                if not (76 <= initial["ta"]["height"] <= 86):
                    failures.append(f"{label} textarea 未紧凑起步：{initial['ta']}")
                if initial["chipH"] < 42 or initial["submit"]["height"] < 42:
                    failures.append(f"{label} 首填触控高度回归：{initial}")
                mobile_like = label != "desktop"
                if mobile_like and initial["submit"]["bottom"] > initial["nav"]["top"] - 2:
                    failures.append(f"{label} 提交钮被底部导航盖住：{initial}")
                if label == "narrow568" and initial["panel"]["height"] > 330:
                    failures.append(f"{label} 320px 输入面板未显著收缩：{initial['panel']}")
                if label == "mobile844" and initial["panel"]["height"] > 330:
                    failures.append(f"{label} 390px 输入面板未显著收缩：{initial['panel']}")

                # 高频梦折叠键盘可开，chip 真实填入；随后覆盖为细节分叉样例。
                page.evaluate("document.querySelector('.dm-chip-fold>summary').focus()")
                page.keyboard.press("Enter")
                page.wait_for_timeout(80)
                page.evaluate("document.querySelector('.dm-chip').click()")
                page.wait_for_timeout(80)
                chip_state = page.evaluate(r"""() => ({
                  open:document.querySelector('.dm-chip-fold').open,
                  value:document.querySelector('#dm_text').value,
                  count:document.querySelector('#dmCount').textContent,
                  active:document.activeElement && document.activeElement.id
                })""")
                print(label, "chip fold", json.dumps(chip_state, ensure_ascii=False))
                if chip_state["open"] or chip_state["value"] != "梦见被人追着跑，跑不动" or \
                        not chip_state["count"].endswith("/400"):
                    failures.append(f"{label} 高频梦展开/填入/选后收回回归：{chip_state}")

                # 长文自动增高，随后恢复细节样例。
                page.fill("#dm_text", "梦见" + "很长很长的走廊" * 24)
                page.wait_for_timeout(80)
                grown = page.evaluate(
                    "document.querySelector('#dm_text').getBoundingClientRect().height")
                page.fill("#dm_text", DREAM_TEXT)
                page.wait_for_timeout(80)
                shrunk = page.evaluate(
                    "document.querySelector('#dm_text').getBoundingClientRect().height")
                print(label, "textarea autogrow", {"grown": grown, "shrunk": shrunk})
                if grown <= 90 or grown > 181 or shrunk < 76:
                    failures.append(f"{label} textarea 自动增高回归：{grown}/{shrunk}")

                page.evaluate("document.querySelector('#dmSubmit').click()")
                page.wait_for_selector(".dream-card", timeout=10000)
                page.wait_for_timeout(1100)
                res = page.evaluate(r"""() => {
                  const q=s=>document.querySelector(s),qa=s=>Array.from(document.querySelectorAll(s));
                  const card=q('.dream-card'),cr=card.getBoundingClientRect();
                  const ry=e=>e?Math.round(e.getBoundingClientRect().top-cr.top):null;
                  const ay=e=>e?Math.round(e.getBoundingClientRect().top):null;
                  const structural=['.dream-card h2','.dm-result-actions','.dm-act-tag','.dm-sym-fold>summary','.tail-hook']
                    .map(s=>q(s)?.innerText||'').join('\n');
                  return {
                    ox:document.documentElement.scrollWidth-document.documentElement.clientWidth,
                    scrollY:scrollY,cardTop:ay(card),actionsTop:ay(q('.dm-result-actions')),
                    actTop:ay(q('.dm-act')),navTop:ay(q('.bottom-nav')),
                    cardH:Math.round(cr.height),
                    quoteY:ry(q('.dm-quote')),introY:ry(q('.dm-intro')),actionsY:ry(q('.dm-result-actions')),
                    actY:ry(q('.dm-act')),firstSymY:ry(q('.dm-sym')),tailY:ry(q('.dm-tail')),
                    moodY:ry(q('.dm-mood')),tailHookY:ry(q('.tail-hook')),
                    order:['.dm-quote','.dm-intro','.dm-result-actions','.dm-act','.dm-sym','.dm-tail','.dm-mood','.tail-hook'].map(sel=>ry(q(sel))),
                    chatCount:qa('#dmResult [data-chat-entry]').length,
                    shareCount:qa('#shareDream').length,
                    actionIds:qa('.dm-result-actions button').map(b=>b.id||b.innerText.trim()),
                    h2use:q('.dream-card h2 use')?.getAttribute('href')||'',
                    chatUse:q('.dm-result-actions [data-chat-entry] use')?.getAttribute('href')||'',
                    shareUse:q('#shareDream use')?.getAttribute('href')||'',
                    actUse:q('.dm-act-tag use')?.getAttribute('href')||'',
                    foldUse:q('.dm-sym-fold>summary use')?.getAttribute('href')||'',
                    chatBg:getComputedStyle(q('.dm-result-actions [data-chat-entry]')).backgroundImage,
                    shareBg:getComputedStyle(q('#shareDream')).backgroundImage,
                    sharePos:getComputedStyle(q('#shareDream')).position,
                    symCount:qa('.dm-sym').length,
                    symOpen:qa('.dm-sym-fold').map(d=>d.open),
                    symText:qa('.dm-sym').map(s=>s.textContent),
                    symInner:qa('.dm-sym').map(s=>s.innerText),
                    symH:qa('.dm-sym').map(s=>Math.round(s.getBoundingClientRect().height)),
                    moodH:q('.dm-mood')?.getBoundingClientRect().height||0,
                    structural,
                    badStructural:/[\u{1F300}-\u{1FAFF}🌙📖💭🌱📷]/u.test(structural)
                  };
                }""")
                print(label, "dream result", json.dumps(res, ensure_ascii=False))
                if errors:
                    failures.append(f"{label} 解梦结果 JS 错误：{errors}")
                if res["ox"] > 0 or res["badStructural"]:
                    failures.append(f"{label} 结果横溢/结构 emoji 回归：{res}")
                if res["actionIds"][:2] != ["聊聊这个梦", "shareDream"] or \
                        res["chatCount"] != 1 or res["shareCount"] != 1:
                    failures.append(f"{label} 读后动作顺序/唯一性回归：{res}")
                if res["sharePos"] == "absolute" or \
                        "linear-gradient" not in res["chatBg"] or \
                        "linear-gradient" in res["shareBg"]:
                    failures.append(f"{label} 读后动作主次/静态流回归：{res}")
                if res["h2use"] != "#i-moon" or res["chatUse"] != "#i-chat" or \
                        res["shareUse"] != "#i-download" or res["actUse"] != "#i-leaf" or \
                        res["foldUse"] != "#i-book":
                    failures.append(f"{label} 结果本地 SVG 回归：{res}")
                order = res["order"]
                if not (0 < order[0] < order[1] < order[2] < order[3] < order[4] < order[5] < order[6] < order[7]):
                    failures.append(f"{label} 解梦结果层级顺序回归：{order}")
                if mobile_like and res["actionsTop"] > 600:
                    failures.append(f"{label} 移动动作行未接近首屏：{res['actionsTop']}")
                if label == "desktop" and res["actionsTop"] > 720:
                    failures.append(f"{label} 桌面动作行未前移：{res['actionsTop']}")
                if res["actTop"] < res["actionsTop"]:
                    failures.append(f"{label} 小动作顺序回归：{res}")
                if res["symCount"] != 3 or any(res["symOpen"]):
                    failures.append(f"{label} 象征细节默认折叠回归：{res}")
                first_text = res["symText"][0]
                first_inner = res["symInner"][0]
                for needle in (first["trad"], first["ask"], first["varlines"][0]):
                    if needle not in first_text:
                        failures.append(f"{label} 象征折叠事实丢失：{needle}")
                if first["trad"] in first_inner or first["ask"] in first_inner:
                    failures.append(f"{label} 关闭细节仍占位渲染：{first_inner}")
                if first["worry"] not in first_inner or first["echo"] not in first_inner:
                    failures.append(f"{label} 先放心/现代回声未前置：{first_inner}")
                if res["moodH"] < 40:
                    failures.append(f"{label} 心情行触控回归：{res['moodH']}")
                if label == "desktop" and res["cardH"] > 1250:
                    failures.append(f"{label} 桌面结果未显著降高：{res['cardH']}")
                if label == "mobile844" and res["cardH"] > 1565:
                    failures.append(f"{label} 390 结果未显著降高：{res['cardH']}")
                if label == "narrow568" and res["cardH"] > 1875:
                    failures.append(f"{label} 320 结果未显著降高：{res['cardH']}")

                # 象征细节键盘真实展开：hidden-but-present 的册子注/细节变成可读文本。
                page.evaluate("document.querySelector('.dm-sym-fold>summary').focus()")
                page.keyboard.press("Enter")
                page.wait_for_timeout(100)
                det = page.evaluate(r"""() => {
                  const d=document.querySelector('.dm-sym-fold');
                  return {open:d.open,txt:d.innerText,h:d.getBoundingClientRect().height,
                          summaryH:d.querySelector('summary').getBoundingClientRect().height};
                }""")
                print(label, "symbol fold open", json.dumps(det, ensure_ascii=False))
                if not det["open"] or det["h"] <= 80 or first["trad"] not in det["txt"] or \
                        first["ask"] not in det["txt"] or first["varlines"][0] not in det["txt"] or \
                        det["summaryH"] < 42:
                    failures.append(f"{label} 象征细节键盘展开回归：{det}")

                # AI 润色异步插入仍锚在结果卡内部、tail-hook 前。
                page.evaluate("insertAiPolish('dmResult','这是一句测试补充。','')")
                page.wait_for_timeout(120)
                ai = page.evaluate(r"""() => {
                  const card=document.querySelector('.dream-card'),ai=document.querySelector('.ai-polish'),tail=document.querySelector('.tail-hook');
                  return {inside:!!(card&&ai&&card.contains(ai)),
                          beforeTail:!!(ai&&tail&&ai.compareDocumentPosition(tail)&Node.DOCUMENT_POSITION_FOLLOWING),
                          text:ai?.innerText||''};
                }""")
                print(label, "ai polish anchor", json.dumps(ai, ensure_ascii=False))
                if not ai["inside"] or not ai["beforeTail"]:
                    failures.append(f"{label} AI 润色锚点回归：{ai}")

                # 分享图真实生成 modal。
                page.evaluate("document.querySelector('#shareDream').click()")
                page.wait_for_selector(".poster-modal-backdrop.open .poster-modal-img", timeout=10000)
                poster = page.evaluate(r"""() => ({
                  open:!!document.querySelector('.poster-modal-backdrop.open'),
                  img:!!document.querySelector('.poster-modal-backdrop.open .poster-modal-img')
                })""")
                print(label, "dream poster", poster)
                if not poster["open"] or not poster["img"]:
                    failures.append(f"{label} 梦卡图打开回归：{poster}")
                page.evaluate("document.querySelector('.poster-modal-close')?.click()")
                page.wait_for_timeout(100)
                if errors:
                    failures.append(f"{label} 解梦交互后 JS 错误：{errors}")
                ctx.close()
            browser.close()
    finally:
        srv.terminate()
        try:
            srv.wait(timeout=6)
        except Exception:
            srv.kill()
    if failures:
        print("probe_round46_dream_hierarchy FAIL:")
        for f in failures:
            print(" -", f)
        return 1
    print("probe_round46_dream_hierarchy PASS")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
