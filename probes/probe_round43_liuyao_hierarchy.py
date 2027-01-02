"""probe_round43_liuyao_hierarchy.py — 第四十三轮六爻结果层级闸。

用户可见口径：
  1. 六爻表单/结果标题、起卦时间、动作、折叠、cross-ref 不再依赖系统 emoji。
  2. warm.reply 不再以连续长文压下行动：前二行拆成「这卦定性 / 节奏」，
     读后动作紧跟双卡，世应/倾向/应期/动爻/走向变成可扫读信号行。
  3. 「聊聊这件事」是唯一聊天入口且为一级动作；「分享图」为次级静态流动作，
     不再继承 .fav-btn absolute 浮到卡顶。
  4. ≤560px 爻行改两行布局，320px 不再出现 200px+ 窄长爻卡；卦画、世应、
     六亲六神、伏神、图例与经文事实仍完整。
  5. 「为什么这样说 / 卦象推导与经文」默认折叠但事实完整，键盘可展开。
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
        print("probe_round43_liuyao_hierarchy SKIP-ENV: playwright 未安装")
        return 2
    app_port = next((p for p in range(8785, 8815) if free_port(p)), None)
    if app_port is None:
        print("probe_round43_liuyao_hierarchy SKIP-ENV: 无空闲端口")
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
            print("probe_round43_liuyao_hierarchy SKIP-ENV: 服务未就绪")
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
                page.goto(f"{base}/?view=liuyao", wait_until="domcontentloaded")
                page.wait_for_selector("#lySubmit", timeout=10000)
                form_icon = page.evaluate(
                    "document.querySelector('#view-liuyao h2 use')?.getAttribute('href')||''")
                # 固定编号=42 只固定铜钱序列，不改产品算法；隐藏 advanced input
                # 用 DOM 赋值，模拟知道高级设置的用户。
                page.evaluate("""
                  document.querySelector('#ly_seed').value='42';
                  document.querySelector('#ly_question').value='工作调动会不会顺利';
                  document.querySelector('#lySubmit').click();
                """)
                page.wait_for_selector("#lyResult .ly-key-card", timeout=15000)
                page.wait_for_timeout(160)
                res = page.evaluate(r"""() => {
                  const q=s=>document.querySelector(s),qa=s=>Array.from(document.querySelectorAll(s));
                  const card=q('#lyResult .card'),cr=card.getBoundingClientRect();
                  const R=n=>{if(!n)return null;const r=n.getBoundingClientRect();
                    return {y:r.top-cr.top,h:r.height,w:r.width};};
                  const chat=q('.ly-result-actions [data-chat-entry]'),share=q('#shareLiuyao');
                  return {
                    ox:document.documentElement.scrollWidth-document.documentElement.clientWidth,
                    cardH:cr.height,
                    h2use:q('#lyResult h2 use')?.getAttribute('href')||'',
                    castUse:q('.ly-cast-line use')?.getAttribute('href')||'',
                    keys:qa('.ly-key-card').map(n=>n.querySelector('.ly-key-label')?.innerText||''),
                    keyTexts:qa('.ly-key-card').map(n=>n.innerText),
                    signals:qa('.ly-signal').map(n=>n.querySelector('.ly-signal-label')?.innerText||''),
                    hook:q('.tarot-question-hook')?.innerText||'',
                    actions:R(q('.ly-result-actions')),chat:R(chat),share:R(share),
                    actionOrder:qa('.ly-result-actions button').map(n=>n.id||n.innerText.trim()),
                    chatCount:qa('#lyResult [data-chat-entry]').length,
                    chatBg:getComputedStyle(chat).backgroundImage,
                    shareBg:getComputedStyle(share).backgroundImage,
                    sharePos:getComputedStyle(share).position,
                    chatUse:chat?.querySelector('use')?.getAttribute('href')||'',
                    shareUse:share?.querySelector('use')?.getAttribute('href')||'',
                    whyOpen:q('.ly-why-fold')?.open,
                    whyCount:q('.ly-why-fold')?.querySelectorAll('.ly-why-body p').length||0,
                    whyText:q('.ly-why-fold')?.textContent||'',
                    whyUse:q('.ly-why-fold>summary use')?.getAttribute('href')||'',
                    closeText:q('.ly-close-note')?.innerText||'',
                    closeUse:q('.ly-close-note use')?.getAttribute('href')||'',
                    yaoY:R(q('.yao-stack'))?.y||0,
                    yaoH:R(q('.yao-stack'))?.h||0,
                    rows:qa('.yao-row').map(n=>R(n).h),
                    rowText:qa('.yao-row').map(n=>n.innerText),
                    movingRows:qa('.yao-row.moving').length,
                    seats:qa('.yao-seat').map(n=>n.innerText),
                    proOpen:q('.ly-pro-fold')?.open,
                    proUse:q('.ly-pro-fold>summary use')?.getAttribute('href')||'',
                    crossUse:q('.ly-cross-ref use')?.getAttribute('href')||'',
                    order:['.ly-key-grid','.ly-result-actions','.ly-signal-grid','.ly-why-fold','.ly-close-note','.yao-stack','.ly-pro-fold']
                      .map(s=>q(s)?Math.round(q(s).getBoundingClientRect().top-cr.top):-1),
                    badEmoji:/[\u{1F300}-\u{1FAFF}☯🔮🕐📸📐🪙]/u.test(q('#lyResult .card')?.innerText||''),
                    tailUse:q('#lyResult .tail-hook use')?.getAttribute('href')||''
                  };
                }""")
                print(label, "liuyao hierarchy", json.dumps(res, ensure_ascii=False))
                if errors:
                    failures.append(f"{label} 六爻结果 JS 错误：{errors}")
                if res["ox"] > 0 or res["badEmoji"]:
                    failures.append(f"{label} 六爻横溢/结构 emoji 回归：{res}")
                if form_icon != "#i-oracle" or res["h2use"] != "#i-oracle" or \
                        res["castUse"] != "#i-calendar":
                    failures.append(f"{label} 六爻标题/起卦时间本地 SVG 回归：{form_icon}/{res}")
                if res["keys"] != ["这卦定性", "节奏"] or "工作调动" not in res["keyTexts"][0]:
                    failures.append(f"{label} 定性/节奏双卡回归：{res['keys']}")
                need_signals = ["先看哪里", "劲往哪走", "时间窗口", "变与不动", "走向"]
                if res["signals"] != need_signals:
                    failures.append(f"{label} 信号行标签/顺序回归：{res['signals']}")
                if "针对「工作调动" not in res["hook"] or "用神" not in res["hook"]:
                    failures.append(f"{label} 问题钩子回归：{res['hook']}")
                if res["chatCount"] != 1 or res["actionOrder"][0] != "聊聊这件事" or \
                        res["actionOrder"][1] != "shareLiuyao":
                    failures.append(f"{label} 聊天入口唯一性/动作顺序回归：{res}")
                if res["chatUse"] != "#i-chat" or res["shareUse"] != "#i-download" or \
                        "linear-gradient" not in res["chatBg"] or "linear-gradient" in res["shareBg"]:
                    failures.append(f"{label} 动作图标/主次样式回归：{res}")
                if res["sharePos"] != "static":
                    failures.append(f"{label} 分享图仍 absolute 浮顶：{res['sharePos']}")
                order = res["order"]
                if not (0 < order[0] < order[1] < order[2] < order[3] < order[4] < order[5] < order[6]):
                    failures.append(f"{label} 六爻层级顺序回归：{order}")
                mobile_like = label in ("mobile844", "mobile667")
                if mobile_like and (res["actions"]["y"] >= 700 or res["actions"]["h"] >= 55):
                    failures.append(f"{label} 读后动作未提前/未同行走回归：{res['actions']}")
                if label == "desktop" and (res["actions"]["y"] >= 620 or res["actions"]["h"] >= 55):
                    failures.append(f"{label} 桌面读后动作层级回归：{res['actions']}")
                if label == "narrow568" and res["actions"]["h"] >= 110:
                    failures.append(f"{label} 窄屏读后动作行数失控：{res['actions']}")
                if res["chat"]["h"] < 43.0 or res["share"]["h"] < 43.0:
                    failures.append(f"{label} 六爻动作触控回归：{res}")
                if res["whyOpen"] or res["whyCount"] < 2 or "为什么这样说" not in res["whyText"]:
                    failures.append(f"{label} 为什么这样说默认态/事实完整回归：{res}")
                if "卦辞爻辞" not in res["closeText"] or res["closeUse"] != "#i-scroll":
                    failures.append(f"{label} 经文引导收口回归：{res}")
                if res["proOpen"] or res["proUse"] != "#i-search" or \
                        res["crossUse"] != "#i-oracle" or res["whyUse"] != "#i-thought":
                    failures.append(f"{label} 折叠/cross-ref 本地 SVG 回归：{res}")
                if len(res["rows"]) != 6 or res["movingRows"] < 1 or "世" not in res["seats"] or \
                        "应" not in res["seats"]:
                    failures.append(f"{label} 六爻卦面结构回归：{res}")
                max_row = max(res["rows"] or [999])
                if mobile_like and max_row > 105:
                    failures.append(f"{label} 移动爻行仍失控：{res['rows']}")
                if label == "narrow568" and max_row > 105:
                    failures.append(f"{label} 窄屏爻行仍失控：{res['rows']}")
                if label == "desktop" and max_row > 70:
                    failures.append(f"{label} 桌面爻行失控：{res['rows']}")
                if not any("官鬼" in x and "事业与忧心" in x for x in res["rowText"]):
                    failures.append(f"{label} 六亲白话坐标丢失：{res['rowText']}")

                # 「为什么这样说」键盘真实展开：低频依据仍在 DOM 且可见。
                page.evaluate("document.querySelector('.ly-why-fold>summary').focus()")
                page.keyboard.press("Enter")
                page.wait_for_timeout(90)
                why = page.evaluate(r"""() => {
                  const d=document.querySelector('.ly-why-fold'),r=d.querySelector('.ly-why-body').getBoundingClientRect();
                  return {open:d.open,h:r.height,txt:d.innerText};
                }""")
                print(label, "why fold open", json.dumps(why, ensure_ascii=False))
                if not why["open"] or why["h"] <= 0 or len(why["txt"]) < 30:
                    failures.append(f"{label} 为什么这样说展开回归：{why}")

                # 分享图真实生成 modal；关闭后结果 DOM 不丢。
                page.evaluate("document.querySelector('#shareLiuyao').click()")
                page.wait_for_selector(".poster-modal-backdrop.open .poster-modal-img", timeout=10000)
                poster = page.evaluate(r"""() => ({
                  open:!!document.querySelector('.poster-modal-backdrop.open'),
                  img:!!document.querySelector('.poster-modal-backdrop.open .poster-modal-img')
                })""")
                print(label, "liuyao poster", poster)
                if not poster["open"] or not poster["img"]:
                    failures.append(f"{label} 分享图打开回归：{poster}")
                page.evaluate("document.querySelector('.poster-modal-close')?.click()")
                page.wait_for_timeout(120)
                if errors:
                    failures.append(f"{label} 六爻交互后 JS 错误：{errors}")
                ctx.close()
            browser.close()
    finally:
        srv.terminate()
        try:
            srv.wait(timeout=8)
        except Exception:
            srv.kill()
    if failures:
        print("probe_round43_liuyao_hierarchy FAIL")
        for f in failures:
            print(" -", f)
        return 1
    print("probe_round43_liuyao_hierarchy PASS")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
