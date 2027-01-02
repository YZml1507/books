"""probe_round42_taohua_hierarchy.py — 第四十二轮桃花结果层级闸。

用户可见口径：
  1. 桃花表单/结果标题、动作、折叠、注记、cross-ref 不再依赖系统 emoji。
  2. warm.reply 不再以一整段长文压下动作：前二行拆成「判词 / 缘分入口」，
     中段默认收进「为什么这样说」，末行交权收口仍可见。
  3. 「看看 TA 的气质画像」是第一枚桃花专属读后动作并恢复一级视觉权重，
     分享图为次级；R218 后全站一致的聊天入口排在这组专属动作前，
     390px 下画像/分享同一行，320px 允许自然换行。
  4. 「为什么这样说 / 桃花坐标 / 桃花节奏表」默认折叠但事实完整，展开可读。
  5. 画像与分享图动作链路不回归，四视口无横向溢出、无 JS 错误。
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
        print("probe_round42_taohua_hierarchy SKIP-ENV: playwright 未安装")
        return 2
    app_port = next((p for p in range(8785, 8815) if free_port(p)), None)
    if app_port is None:
        print("probe_round42_taohua_hierarchy SKIP-ENV: 无空闲端口")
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
            print("probe_round42_taohua_hierarchy SKIP-ENV: 服务未就绪")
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
                page.goto(f"{base}/?view=taohua", wait_until="domcontentloaded")
                page.wait_for_selector("#thSubmit", timeout=10000)
                form_icon = page.evaluate(
                    "document.querySelector('#view-taohua h2 use')?.getAttribute('href')||''")
                page.select_option("#th_gender", "女")
                page.evaluate("document.querySelector('#thSubmit').click()")
                page.wait_for_selector("#thResult .th-key-card", timeout=15000)
                page.wait_for_timeout(160)
                res = page.evaluate(r"""() => {
                  const q=s=>document.querySelector(s),qa=s=>Array.from(document.querySelectorAll(s));
                  const card=q('#thResult .card'),cr=card.getBoundingClientRect();
                  const R=n=>{if(!n)return null;const r=n.getBoundingClientRect();
                    return {y:r.top-cr.top,h:r.height,w:r.width};};
                  const keys=qa('.th-key-card');
                  const sm=q('#shareSoulmate'),sh=q('#shareTaohua');
                  return {
                    ox:document.documentElement.scrollWidth-document.documentElement.clientWidth,
                    cardH:cr.height,
                    h2use:q('#thResult h2 use')?.getAttribute('href')||'',
                    keys:keys.map(n=>({label:n.querySelector('.th-key-label')?.innerText||'',
                      text:n.innerText,y:R(n).y,h:R(n).h,w:R(n).w})),
                    verdictText:keys[0]?.innerText||'',entryText:keys[1]?.innerText||'',
                    doLine:q('.th-do-line')?.innerText||'',
                    actionIds:qa('.th-result-actions .fav-btn').map(n=>n.id),
                    actions:R(q('.th-result-actions')),sm:R(sm),share:R(sh),
                    smBg:getComputedStyle(sm).backgroundImage,
                    shBg:getComputedStyle(sh).backgroundImage,
                    smUse:sm?.querySelector('use')?.getAttribute('href')||'',
                    shareUse:sh?.querySelector('use')?.getAttribute('href')||'',
                    whyOpen:q('.th-why-fold')?.open,
                    whyParas:q('.th-why-fold')?.querySelectorAll('.th-why-body p').length||0,
                    whyText:q('.th-why-fold')?.textContent||'',
                    whyUse:q('.th-why-fold>summary use')?.getAttribute('href')||'',
                    closeText:q('.th-close-note')?.innerText||'',
                    closeUse:q('.th-close-note use')?.getAttribute('href')||'',
                    proOpen:q('.warm-pro-fold')?.open,
                    proUse:q('.warm-pro-fold>summary use')?.getAttribute('href')||'',
                    rhythmOpen:q('.th-rhythm-fold')?.open,
                    rhythmUse:q('.th-rhythm-fold>summary use')?.getAttribute('href')||'',
                    notesUse:q('.th-notes use')?.getAttribute('href')||'',
                    crossUse:q('#thResult .cross-ref use')?.getAttribute('href')||'',
                    order:['.th-key-grid','.th-result-actions','.th-why-fold','.th-close-note','.warm-pro-fold']
                      .map(s=>q(s)?Math.round(q(s).getBoundingClientRect().top-cr.top):-1),
                    badEmoji:/[\u{1F300}-\u{1FAFF}\u2600-\u27BF]/u.test(q('#thResult')?.innerText||''),
                    tailUse:q('#thResult .tail-hook use')?.getAttribute('href')||''
                  };
                }""")
                print(label, "taohua hierarchy", json.dumps(res, ensure_ascii=False))
                if errors:
                    failures.append(f"{label} 桃花结果 JS 错误：{errors}")
                if res["ox"] > 0 or res["badEmoji"]:
                    failures.append(f"{label} 桃花横溢/结构 emoji 回归：{res}")
                if form_icon != "#i-heart" or res["h2use"] != "#i-heart":
                    failures.append(f"{label} 桃花标题本地 SVG 回归：{form_icon}/{res['h2use']}")
                if len(res["keys"]) != 2 or res["keys"][0]["label"] != "判词" or \
                        res["keys"][1]["label"] != "缘分入口":
                    failures.append(f"{label} 判词/入口双卡回归：{res['keys']}")
                if "判词直说" in res["verdictText"] or "入口预判" in res["entryText"]:
                    failures.append(f"{label} 标题前缀仍重复出屏：{res['keys']}")
                if "可做的事：" not in res["doLine"]:
                    failures.append(f"{label} 可执行入口句未高亮：{res}")
                if res["actionIds"] != ["shareSoulmate", "shareTaohua"] or \
                        "linear-gradient" not in res["smBg"] or res["shBg"] != "none":
                    failures.append(f"{label} 读后动作主次/顺序回归：{res}")
                if res["smUse"] != "#i-heart" or res["shareUse"] != "#i-download":
                    failures.append(f"{label} 读后动作本地 SVG 回归：{res}")
                order = res["order"]
                if not (0 < order[0] < order[1] < order[2] < order[3] < order[4]):
                    failures.append(f"{label} 桃花结果层级顺序回归：{order}")
                mobile_like = label in ("mobile844", "mobile667")
                # R218 后动作排多一整行聊天入口；R42 只继续钉专属
                # 画像/分享仍成组、动作排仍在结论附近，行高上限随之有意调整。
                if mobile_like and (res["actions"]["y"] >= 600 or res["actions"]["h"] >= 105):
                    failures.append(f"{label} 读后动作未提前/未同行走回归：{res['actions']}")
                if label == "desktop" and (res["actions"]["y"] >= 480 or res["actions"]["h"] >= 50):
                    failures.append(f"{label} 桌面读后动作层级回归：{res['actions']}")
                if label == "narrow568" and res["actions"]["h"] >= 160:
                    failures.append(f"{label} 窄屏读后动作行数失控：{res['actions']}")
                if res["whyOpen"] or res["whyParas"] != 2 or "桃花位" not in res["whyText"] or \
                        "慢炖" not in res["whyText"]:
                    failures.append(f"{label} 为什么这样说默认态/事实完整回归：{res}")
                if "你的选择" not in res["closeText"] or res["closeUse"] != "#i-heart":
                    failures.append(f"{label} 交权收口可见性回归：{res}")
                if res["proOpen"] or res["rhythmOpen"]:
                    failures.append(f"{label} 技术/节奏折叠默认态回归：{res}")
                if res["whyUse"] != "#i-thought" or res["proUse"] != "#i-search" or \
                        res["rhythmUse"] != "#i-calendar" or res["notesUse"] != "#i-pencil" or \
                        res["crossUse"] != "#i-heart":
                    failures.append(f"{label} 折叠/注记/cross-ref 本地 SVG 回归：{res}")
                if res["sm"]["h"] < 43.0 or res["share"]["h"] < 43.0:
                    failures.append(f"{label} 桃花动作触控回归：{res}")

                # 「为什么这样说」真实展开：中段事实仍在 DOM 且可见。
                page.evaluate("document.querySelector('.th-why-fold>summary').click()")
                page.wait_for_timeout(90)
                why = page.evaluate(r"""() => {
                  const d=document.querySelector('.th-why-fold'),r=d.querySelector('.th-why-body').getBoundingClientRect();
                  return {open:d.open,h:r.height,txt:d.innerText};
                }""")
                print(label, "why fold open", json.dumps(why, ensure_ascii=False))
                if not why["open"] or why["h"] <= 0 or "桃花位" not in why["txt"]:
                    failures.append(f"{label} 为什么这样说展开回归：{why}")

                # 画像动作真实打开；分享图真实生成 modal；关闭后结果 DOM 不丢。
                page.evaluate("document.querySelector('#shareSoulmate').click()")
                page.wait_for_selector("#smCard .sm-card", timeout=10000)
                sm = page.evaluate(r"""() => ({
                  text:document.querySelector('#smCard .sm-card')?.innerText||'',
                  img:!!document.querySelector('#smCard .sm-card img'),
                  y:document.querySelector('#smCard .sm-card')?.getBoundingClientRect().height||0,
                  badEmoji:/[\u{1F300}-\u{1FAFF}\u2600-\u27BF]/u.test(document.querySelector('#smCard .sm-card')?.innerText||''),
                  tipUse:document.querySelector('#smCard .sm-tip use')?.getAttribute('href')||'',
                  timingUse:document.querySelector('#smCard .sm-timing use')?.getAttribute('href')||'',
                  shareUse:document.querySelector('#smShare use')?.getAttribute('href')||''
                })""")
                print(label, "soulmate open", json.dumps(sm, ensure_ascii=False))
                if not sm["img"] or len(sm["text"]) < 20 or sm["y"] <= 0 or sm["badEmoji"]:
                    failures.append(f"{label} 正缘画像打开回归：{sm}")
                if sm["tipUse"] != "#i-sparkle" or sm["timingUse"] != "#i-calendar" or \
                        sm["shareUse"] != "#i-download":
                    failures.append(f"{label} 正缘画像本地 SVG 回归：{sm}")
                page.evaluate("document.querySelector('#shareTaohua').click()")
                page.wait_for_selector(".poster-modal-backdrop.open .poster-modal-img", timeout=10000)
                poster = page.evaluate(r"""() => ({
                  open:!!document.querySelector('.poster-modal-backdrop.open'),
                  img:!!document.querySelector('.poster-modal-backdrop.open .poster-modal-img')
                })""")
                print(label, "taohua poster", poster)
                if not poster["open"] or not poster["img"]:
                    failures.append(f"{label} 分享图打开回归：{poster}")
                page.evaluate("document.querySelector('.poster-modal-close')?.click()")
                page.wait_for_timeout(120)
                if errors:
                    failures.append(f"{label} 桃花交互后 JS 错误：{errors}")
                ctx.close()
            browser.close()
    finally:
        srv.terminate()
        try:
            srv.wait(timeout=8)
        except Exception:
            srv.kill()
    if failures:
        print("probe_round42_taohua_hierarchy FAIL")
        for f in failures:
            print(" -", f)
        return 1
    print("probe_round42_taohua_hierarchy PASS")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
