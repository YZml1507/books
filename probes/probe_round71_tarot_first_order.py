#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""probe_round71_tarot_first_order.py — 第七十一轮塔罗首屏顺序回归。

判据：
1. R203 后 DOM/视觉顺序为：问题输入 → 快捷抽牌 → 自己抽面板 → 更多塔罗玩法（大众占卜/高级牌阵/牌册）→ 结果。
2. 320×568 下三个快捷抽牌入口完整可见，「更多塔罗玩法」入口不被底部导航裁掉。
3. 大众占卜、高级牌阵、牌册默认收起但不删除；打开「更多塔罗玩法」后仍可开。
4. 快捷抽一张、大众占卜主题/牌堆、高级牌阵提交控件链路不回归。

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
        print("probe_round71_tarot_first_order SKIP-ENV: playwright 未安装")
        return 2
    app_port = next((p for p in range(9086, 9115) if free_port(p)), None)
    if app_port is None:
        print("probe_round71_tarot_first_order SKIP-ENV: 无空闲端口")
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
            print("probe_round71_tarot_first_order SKIP-ENV: 服务未就绪")
            return 2
        base = f"http://127.0.0.1:{app_port}"

        with sync_playwright() as pw:
            browser = pw.chromium.launch()
            for label, vp, theme in (
                ("desktop1280", {"width": 1280, "height": 800}, ""),
                ("mobile390", {"width": 390, "height": 667}, ""),
                ("narrow320", {"width": 320, "height": 568}, ""),
                ("mobile390-dark", {"width": 390, "height": 667}, "dark"),
            ):
                ctx = browser.new_context(viewport=vp)
                seed = expanded_seed()
                if theme:
                    seed += "\nlocalStorage.setItem('uiTheme','" + theme + "');"
                ctx.add_init_script(seed)
                page = ctx.new_page()
                errors: list[str] = []
                page.on("pageerror", lambda e: errors.append(str(e)))
                page.goto(base + "/?view=tarot", wait_until="domcontentloaded")
                page.wait_for_timeout(650)
                state = page.evaluate(r"""() => {
                  const q=s=>document.querySelector(s);
                  const R=n=>{if(!n)return null;const r=n.getBoundingClientRect();
                    return {x:r.x,y:r.y,b:r.bottom,w:r.width,h:r.height,vis:n.checkVisibility(),txt:(n.innerText||'').trim().replace(/\n/g,'/').slice(0,40)};};
                  const nav=q('.bottom-nav')?.getBoundingClientRect();
                  const nodes={
                    question:q('#tr_question'),quick:q('.tr-quick'),pile:q('#pileBlock'),
                    advanced:[...document.querySelectorAll('.tarot-disclosure')].find(x=>x!==q('#pileBlock')&&x!==q('#tarotAlbumDrawer')),
                    pick:q('#trPickPanel'),more:q('#tarotMore'),album:q('#tarotAlbumDrawer'),result:q('#trResult')};
                  const keys=Object.keys(nodes);
                  const want=['question','quick','pick','more','pile','advanced','album','result'];
                  const domOk=want.every((k,i)=>!i || (nodes[want[i-1]] && nodes[k] && (nodes[want[i-1]].compareDocumentPosition(nodes[k]) & Node.DOCUMENT_POSITION_FOLLOWING)));
                  const visualOk=want.filter(k=>nodes[k] && nodes[k].checkVisibility()).every((k,i,arr)=>!i || nodes[arr[i-1]].getBoundingClientRect().y <= nodes[k].getBoundingClientRect().y + .5);
                  return {ox:document.documentElement.scrollWidth-document.documentElement.clientWidth,
                    order:keys.map(k=>({k,y:nodes[k]?nodes[k].getBoundingClientRect().y:-1,vis:nodes[k]?nodes[k].checkVisibility():false})),
                    domOk,visualOk,
                    positiveTab:keys.some(k=>nodes[k] && Number(nodes[k].getAttribute('tabindex')||0)>0),
                    question:R(nodes.question),quickBtns:[...document.querySelectorAll('.tr-quick-btn')].filter(x=>x.checkVisibility()).map(R),
                    pile:R(nodes.pile),advanced:R(nodes.advanced),album:R(nodes.album),moreBtn:R(q('#tarotMoreBtn')),navY:nav?nav.top:0,
                    pileSummary:q('#pileBlock summary')?.innerText.trim()||'',
                    advSummary:nodes.advanced?.querySelector('summary')?.innerText.trim()||'',
                    albumSummary:q('#tarotAlbumDrawer summary')?.innerText.trim()||''};
                }""")
                if not state["domOk"] or not state["visualOk"]:
                    failures.append(f"{label} 塔罗 DOM/视觉顺序回归：{state}")
                if state["positiveTab"]:
                    failures.append(f"{label} 塔罗首屏存在正 tabindex 扰乱键盘序：{state}")
                if len(state["quickBtns"]) < 3 or any(not x["vis"] or x["h"] < 43.5 for x in state["quickBtns"][:3]):
                    failures.append(f"{label} 快捷抽牌入口可见性/触控回归：{state}")
                if any([state["pile"]["vis"], state["advanced"]["vis"], state["album"]["vis"]]):
                    failures.append(f"{label} R203 次级塔罗入口未默认收起：{state}")
                if not state["moreBtn"] or not state["moreBtn"]["vis"]:
                    failures.append(f"{label} 更多塔罗玩法入口不可见：{state}")
                if "大众占卜" not in state["pileSummary"] or "自定义牌阵" not in state["advSummary"] or "我的牌册" not in state["albumSummary"]:
                    failures.append(f"{label} 塔罗次级入口命名回归：{state}")
                if label == "narrow320":
                    if any(x["b"] >= state["navY"] for x in state["quickBtns"][:3]):
                        failures.append(f"窄屏快捷抽牌未完整落在底部导航前：{state}")
                    if not state["moreBtn"] or state["moreBtn"]["b"] > state["navY"] + 1:
                        failures.append(f"窄屏更多塔罗玩法入口被底部导航裁切：{state}")
                if state["ox"] > 0:
                    failures.append(f"{label} 塔罗首屏横向溢出：{state}")
                if errors:
                    failures.append(label + " 页面 JS 错误：" + " | ".join(errors[:3]))
                ctx.close()

            ctx = browser.new_context(viewport={"width": 320, "height": 568})
            ctx.add_init_script(expanded_seed())
            page = ctx.new_page()
            page.goto(base + "/?view=tarot", wait_until="domcontentloaded")
            page.wait_for_timeout(650)
            page.fill("#tr_question", "这段感情怎么走？")
            page.evaluate("document.querySelector('#trQ1').click()")
            page.wait_for_selector(".tarot-result-card .tr-answer-card", timeout=12000)
            if not page.evaluate("() => !!document.querySelector('#trResult [data-chat-entry]')"):
                failures.append("快捷抽一张结果链路回归")
            page.click('#tarotMoreBtn')
            page.wait_for_timeout(120)
            page.evaluate("document.querySelector('#pileBlock').open=true")
            page.evaluate("document.querySelector('[data-ptopic=\"love\"]').click()")
            page.wait_for_timeout(160)
            pile = page.evaluate(r"""() => ({
              row:document.querySelector('#pileRow')?.checkVisibility(),
              cards:document.querySelectorAll('.pile-card').length})""")
            if not pile["row"] or pile["cards"] != 3:
                failures.append(f"大众占卜主题/牌堆链路回归：{pile}")
            adv_open = page.evaluate(r"""() => {
              const d=[...document.querySelectorAll('.tarot-disclosure')].find(x=>x!==document.querySelector('#pileBlock')&&x!==document.querySelector('#tarotAlbumDrawer'));
              d.open=true; return {submit:document.querySelector('#trSubmit')?.checkVisibility(),seed:document.querySelector('#tr_seed')?.checkVisibility()};
            }""")
            if not adv_open["submit"] or not adv_open["seed"]:
                failures.append(f"高级牌阵展开链路回归：{adv_open}")
            page.evaluate("document.querySelector('#tarotAlbumDrawer').open=true")
            page.wait_for_timeout(160)
            if not page.evaluate("() => document.querySelector('#tarotAlbum')?.checkVisibility()"):
                failures.append("我的牌册展开链路回归")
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
        print("probe_round71_tarot_first_order FAIL")
        for f in failures:
            print(" -", f)
        return 1
    print("probe_round71_tarot_first_order PASS desktop/mobile/narrow/dark")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
