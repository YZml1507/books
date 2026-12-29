"""probe_round40_qiming_hierarchy.py — 第四十轮五行起名结果层级闸。

用户可见口径：
  1. 提交后先看到真实名字卡；候选池、五行数字、八字摘要、温暖说明不再压在名单前。
  2. 「为什么这样挑」默认折叠但数据完整，候选表限高可滚动。
  3. 每张卡的评分拆解默认收起，展开后分项仍在。
  4. 风格 chips 清掉继承 margin，关键触控保持约 44px。
  5. 标题、出处、评分、心水、分享、AI、交叉引用、品牌水印走本地 SVG。
  6. 风格切换与心水收藏不回归，四视口无横向溢出。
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
        print("probe_round40_qiming_hierarchy SKIP-ENV: playwright 未安装")
        return 2
    app_port = next((p for p in range(8785, 8815) if free_port(p)), None)
    if app_port is None:
        print("probe_round40_qiming_hierarchy SKIP-ENV: 无空闲端口")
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
            print("probe_round40_qiming_hierarchy SKIP-ENV: 服务未就绪")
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
                page.goto(f"{base}/?view=qiming", wait_until="domcontentloaded")
                page.wait_for_selector("#qmSubmit", timeout=10000)
                page.fill("#qm_surname", "李")
                page.fill("#qm_year", "1990")
                page.fill("#qm_month", "5")
                page.fill("#qm_day", "15")
                page.select_option("#qm_gender", "女")
                page.evaluate("document.querySelector('#qmSubmit').click()")
                page.wait_for_selector("#qmResult .calc-grid .calc-block", timeout=15000)
                page.wait_for_timeout(180)
                res = page.evaluate(r"""() => {
                  const q=s=>document.querySelector(s),qa=s=>Array.from(document.querySelectorAll(s));
                  const R=n=>{if(!n)return null;const r=n.getBoundingClientRect();return {y:r.y,h:r.height,w:r.width,mt:getComputedStyle(n).marginTop};};
                  const grid=q('#qmResult .calc-grid'),basis=q('#qmResult .qm-basis');
                  const first=q('#qmResult .calc-grid .calc-block');
                  const detail=q('#qmResult .qm-score-detail');
                  return {
                    ox:document.documentElement.scrollWidth-document.documentElement.clientWidth,
                    formH2Use:q('#view-qiming h2 use')?.getAttribute('href')||'',
                    h2use:q('#qmResult h2 use')?.getAttribute('href')||'',
                    namesUse:q('.qm-names-h use')?.getAttribute('href')||'',
                    first:R(first),totalH:R(q('#qmResult'))?.h||0,basisY:R(basis)?.y||-1,
                    namesY:R(q('.qm-names-h'))?.y||-1,
                    gridBeforeBasis:!!(grid&&basis&&(grid.compareDocumentPosition(basis)&Node.DOCUMENT_POSITION_FOLLOWING)),
                    cards:qa('#qmResult .calc-grid .calc-block').length,
                    details:qa('#qmResult .qm-score-detail').length,
                    detailsClosed:qa('#qmResult .qm-score-detail').every(d=>!d.open),
                    detailH:detail?.querySelector('summary')?.getBoundingClientRect().height||0,
                    scoreParts:detail?.querySelectorAll('.qm-part').length||0,
                    basisOpen:basis?.open,basisRows:basis?.querySelectorAll('tbody tr').length||0,
                    warmLines:basis?.querySelectorAll('.warm-reply p').length||0,
                    tableMax:basis?getComputedStyle(basis.querySelector('.table-scroll')).maxHeight:'',
                    chip:R(q('#qmResult .qm-style-chip')),
                    chipYs:qa('#qmResult .qm-style-chip').map(n=>Math.round(n.getBoundingClientRect().y)),
                    chipActive:q('#qmResult .qm-style-chip.active')?.dataset.style||'',
                    share:R(q('#shareQiming')),ai:R(q('#nameReviewBtn')),fav:R(first?.querySelector('.qm-fav')),
                    badgeUses:first?Array.from(first.querySelectorAll('.qm-score use,.qm-badge use')).map(n=>n.getAttribute('href')):[],
                    scoreUse:detail?.querySelector('summary use')?.getAttribute('href')||'',
                    favUse:first?.querySelector('.qm-fav use')?.getAttribute('href')||'',
                    storyUse:first?.querySelector('.qm-story use')?.getAttribute('href')||'',
                    originUse:first?.querySelector('.qm-origin use')?.getAttribute('href')||'',
                    basisUse:q('.qm-basis>summary use')?.getAttribute('href')||'',
                    shareUse:q('#shareQiming use')?.getAttribute('href')||'',
                    aiUse:q('#nameReviewBtn use')?.getAttribute('href')||'',
                    crossUse:q('#qmResult .cross-ref use')?.getAttribute('href')||'',
                    disclaimerUse:q('#qmResult .qm-disclaimer use')?.getAttribute('href')||'',
                    brandUse:q('#qmResult .card-brand use')?.getAttribute('href')||'',
                    badEmoji:/[\u{1F300}-\u{1FAFF}\u2600-\u27BF]/u.test(q('#qmResult')?.innerText||'')
                  };
                }""")
                print(label, "qiming result", json.dumps(res, ensure_ascii=False))
                if errors:
                    failures.append(f"{label} 起名结果 JS 错误：{errors}")
                if res["ox"] > 0 or res["badEmoji"]:
                    failures.append(f"{label} 起名横溢/结构 emoji 回归：{res}")
                if res["formH2Use"] != "#i-leaf" or res["h2use"] != "#i-leaf" or \
                        res["namesUse"] != "#i-book":
                    failures.append(f"{label} 起名标题本地 SVG 回归：{res}")
                if res["first"]["y"] < 250 or res["first"]["y"] >= 500 or \
                        res["first"]["h"] >= 380:
                    failures.append(f"{label} 起名第一卡首屏/紧凑度回归：{res}")
                if (label == "desktop" and res["totalH"] >= 2200) or \
                        (label.startswith("mobile") and res["totalH"] >= 3600) or \
                        (label == "narrow568" and res["totalH"] >= 4000):
                    failures.append(f"{label} 起名结果总长未有效收口：{res}")
                if not res["gridBeforeBasis"] or not (0 < res["namesY"] < res["first"]["y"] < res["basisY"]):
                    failures.append(f"{label} 起名名单/技术依据顺序回归：{res}")
                if res["cards"] != 8 or res["details"] != 8 or not res["detailsClosed"] or \
                        res["scoreParts"] < 5 or res["detailH"] < 43.0:
                    failures.append(f"{label} 评分拆解折叠/名单数量回归：{res}")
                if res["basisOpen"] or res["basisRows"] < 40 or res["warmLines"] < 4 or \
                        res["tableMax"] != "320px":
                    failures.append(f"{label} 技术依据默认态/完整性回归：{res}")
                if not res["chip"] or res["chip"]["mt"] != "0px" or res["chip"]["h"] < 43.0 or \
                        res["chip"]["w"] < 43.0 or res["chipActive"] != "classics":
                    failures.append(f"{label} 风格 chip 触控/默认态回归：{res}")
                if label != "narrow568" and len(set(res["chipYs"])) != 1:
                    failures.append(f"{label} 风格 chip 仍出现孤儿行：{res}")
                if label == "narrow568" and len(set(res["chipYs"])) > 2:
                    failures.append(f"{label} 窄屏风格 chip 行数失控：{res}")
                if "#i-star" not in res["badgeUses"] or "#i-trophy" not in res["badgeUses"] or \
                        res["scoreUse"] != "#i-star" or res["favUse"] != "#i-heart" or \
                        res["storyUse"] != "#i-scroll" or res["originUse"] != "#i-book":
                    failures.append(f"{label} 名单卡本地 SVG 回归：{res}")
                if res["basisUse"] != "#i-scroll" or res["shareUse"] != "#i-download" or \
                        res["aiUse"] != "#i-sparkle" or res["crossUse"] != "#i-sparkle" or \
                        res["disclaimerUse"] != "#i-sparkle" or res["brandUse"] != "#i-bear":
                    failures.append(f"{label} 起名行动/尾部本地 SVG 回归：{res}")
                if res["share"]["h"] < 43.0 or res["ai"]["h"] < 43.0 or res["fav"]["h"] < 43.0:
                    failures.append(f"{label} 起名动作触控回归：{res}")

                # 评分拆解真实展开：分项 chips 可见且仍完整。
                page.evaluate("document.querySelector('#qmResult .qm-score-detail summary').click()")
                page.wait_for_timeout(80)
                opened = page.evaluate(r"""() => {
                  const d=document.querySelector('#qmResult .qm-score-detail');
                  const r=d.querySelector('.qm-parts').getBoundingClientRect();
                  return {open:d.open,h:r.height,labels:Array.from(d.querySelectorAll('.qm-part')).map(n=>n.textContent)};
                }""")
                print(label, "score detail open", opened)
                if not opened["open"] or opened["h"] <= 0 or len(opened["labels"]) < 5:
                    failures.append(f"{label} 评分拆解展开回归：{opened}")

                # 心水按钮真实点击：类点亮后仍保留本地 SVG，不回退成字符心。
                page.evaluate("document.querySelector('#qmResult .qm-fav').click()")
                page.wait_for_timeout(260)
                fav = page.evaluate(r"""() => {
                  const b=document.querySelector('#qmResult .qm-fav');
                  return {on:b.classList.contains('on'),use:b.querySelector('use')?.getAttribute('href')||'',text:b.textContent};
                }""")
                print(label, "qiming fav click", fav)
                if not fav["on"] or fav["use"] != "#i-heart" or "♥" in fav["text"]:
                    failures.append(f"{label} 心水按钮 SVG/点亮回归：{fav}")

                # 风格 chip 自带换批链路：真实 POST 重算，active 类跟上。
                with page.expect_response(lambda r: "/api/qiming" in r.url and r.request.method == "POST", timeout=10000):
                    page.evaluate("document.querySelector('#qmResult .qm-style-chip[data-style=\"chuci\"]').click()")
                page.wait_for_timeout(120)
                style = page.evaluate(r"""() => ({
                  active:document.querySelector('#qmResult .qm-style-chip.active')?.dataset.style||'',
                  cards:document.querySelectorAll('#qmResult .calc-grid .calc-block').length,
                  basis:!!document.querySelector('#qmResult .qm-basis')
                })""")
                print(label, "qiming style rebatch", style)
                if style["active"] != "chuci" or style["cards"] != 8 or not style["basis"]:
                    failures.append(f"{label} 风格切换/换批回归：{style}")

                # 技术折叠真实展开：表格限高滚动、warm/摘要仍在 DOM 且可读。
                page.evaluate("document.querySelector('#qmResult .qm-basis>summary').click()")
                page.wait_for_timeout(120)
                basis = page.evaluate(r"""() => {
                  const b=document.querySelector('#qmResult .qm-basis');
                  const ts=b.querySelector('.table-scroll');
                  return {open:b.open,tableClient:ts.clientHeight,tableScroll:ts.scrollHeight,
                    warmVis:b.querySelector('.warm-reply').getBoundingClientRect().height,
                    rows:b.querySelectorAll('tbody tr').length,
                    hasSummary:(b.textContent||'').includes('五行分布')};
                }""")
                print(label, "qiming basis open", basis)
                if not basis["open"] or basis["rows"] < 40 or not basis["hasSummary"] or \
                        basis["warmVis"] <= 0 or basis["tableClient"] > 321 or \
                        basis["tableScroll"] <= basis["tableClient"]:
                    failures.append(f"{label} 技术依据展开/表格限高回归：{basis}")
                if errors:
                    failures.append(f"{label} 起名交互后 JS 错误：{errors}")
                ctx.close()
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
        print("probe_round40_qiming_hierarchy FAIL")
        for f in failures:
            print(" -", f)
        return 1
    print("probe_round40_qiming_hierarchy PASS")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
