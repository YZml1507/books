#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""probe_round216_hehun_progressive_chat.py — 第216轮合婚细看折叠与聊天主行动回归。

判据：
1. 新 quick_read 结果默认先读三句；完整判词收进带数量的原生 details，内容不删。
2. 时辰没填/农历换算等口径提示仍直出；旧缓存无 quick_read 时保持连续全文兜底。
3. 「聊聊这件事」是行动排第一主钮且全卡唯一，分享/存这对/邀请仍在；聊天可打开侧栏。
4. 390/320 深色无横向溢出，行动明显上移；桌面阅读栏不失控。

退出码：0 全绿；1 有回归；2 环境不可用。
"""
from __future__ import annotations

import json
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
for _p in (str(ROOT), str(ROOT / "src")):
    if _p not in sys.path:
        sys.path.insert(0, _p)
try:
    sys.stdout.reconfigure(encoding="utf-8")
except Exception:
    pass

from probes.probe_round126_progressive_account import start_server  # noqa: E402


def audit(page) -> dict:
    return page.evaluate(r"""() => {
      const root = document.querySelector('#hhResult');
      const q = s => root && root.querySelector(s);
      const qa = s => root ? [...root.querySelectorAll(s)] : [];
      const Y = e => e ? Math.round(e.getBoundingClientRect().top + scrollY) : null;
      const H = e => e ? Math.round(e.getBoundingClientRect().height) : null;
      const ry = Y(root);
      const detailPs = qa('.hh-warm-fold .warm-reply > p');
      const actions = qa('.hh-result-actions button');
      return {
        ox: document.documentElement.scrollWidth - document.documentElement.clientWidth,
        resultH: H(root),
        quick: !!q('.hh-quick'), quickH: H(q('.hh-quick')),
        fold: !!q('.hh-warm-fold'), foldOpen: !!q('.hh-warm-fold')?.open,
        foldH: H(q('.hh-warm-fold')),
        foldText: q('.hh-warm-fold summary')?.textContent.trim() || '',
        detailCount: detailPs.length,
        detailVisible: detailPs.filter(x => x.checkVisibility()).length,
        detailTexts: detailPs.map(x => x.textContent.trim()),
        caveats: qa('.hh-caveats > p').map(x => ({
          text: x.textContent.trim(), visible: x.checkVisibility()
        })),
        caveatInsideFold: qa('.hh-warm-fold .warm-reply > p')
          .some(x => /时辰没填|生日按农历换算/.test(x.textContent)),
        cap: q('.hh-detail-cap')?.textContent.trim() || '',
        badgeVisible: !!q('.warm-badge')?.checkVisibility(),
        brandVisible: !!q('.card-brand')?.checkVisibility(),
        actionRel: q('.hh-result-actions') ? Y(q('.hh-result-actions')) - ry : null,
        chatRel: q('.hh-result-actions [data-chat-entry]') ? Y(q('.hh-result-actions [data-chat-entry]')) - ry : null,
        shareRel: q('#shareHehun') ? Y(q('#shareHehun')) - ry : null,
        chatCount: qa('[data-chat-entry]').length,
        chatInActions: !!q('.hh-result-actions [data-chat-entry]'),
        chatFirst: actions.length ? !!actions[0].hasAttribute('data-chat-entry') : false,
        actionIds: actions.map(x => x.id || 'chat'),
        actionRects: actions.map(x => {
          const r = x.getBoundingClientRect();
          return { id: x.id || 'chat', y: Math.round(r.y), h: Math.round(r.height), w: Math.round(r.width), vis: x.checkVisibility() };
        }),
        sideRel: q('.hh-side-block') ? Y(q('.hh-side-block')) - ry : null,
        lines: (root?.innerText || '').split('\n').filter(x => x.trim()).length,
        chars: (root?.innerText || '').length
      };
    }""")


def submit(page, base: str):
    page.goto(base + "/?view=hehun", wait_until="domcontentloaded")
    page.wait_for_selector("#hhSubmit", timeout=10000)
    page.wait_for_timeout(500)
    page.evaluate("() => { const d = document.getElementById('hhSelfCompact'); if (d) d.open = true; }")
    for key, value in {
        "hh_a_year": "1995", "hh_a_month": "5", "hh_a_day": "20",
        "hh_b_year": "1992", "hh_b_month": "8", "hh_b_day": "20",
    }.items():
        page.fill("#" + key, value)
    page.select_option("#hh_a_gender", "女")
    page.select_option("#hh_b_gender", "男")
    with page.expect_response(
            lambda r: "/api/hehun" in r.url and r.request.method == "POST",
            timeout=15000) as resp:
        page.click("#hhSubmit")
    page.wait_for_selector("#hhResult .hh-gauge", timeout=15000)
    page.wait_for_timeout(600)
    return resp.value.json()


def check_initial(res: dict, label: str, failures: list[str]) -> None:
    print(label, "initial", json.dumps({
        "resultH": res["resultH"], "foldH": res["foldH"], "detail": res["detailCount"],
        "detailVisible": res["detailVisible"], "actionRel": res["actionRel"],
        "chatRel": res["chatRel"], "chatCount": res["chatCount"], "lines": res["lines"],
        "ox": res["ox"]
    }, ensure_ascii=False))
    if res["ox"] > 0:
        failures.append(f"{label} 横向溢出：{res['ox']}")
    if not res["quick"] or not res["fold"] or res["foldOpen"]:
        failures.append(f"{label} quick_read/细看折叠初始态回归：{res}")
    if res["detailCount"] < 5 or res["detailVisible"] != 0:
        failures.append(f"{label} 细看内容缺失或未收起：{res}")
    if not re.search(r"（\d+句）", res["foldText"]):
        failures.append(f"{label} 细看入口缺数量：{res['foldText']}")
    if res["cap"]:
        failures.append(f"{label} 新结果仍平铺旧细看标题：{res['cap']}")
    if not res["caveats"] or not all(x["visible"] for x in res["caveats"]) or res["caveatInsideFold"]:
        failures.append(f"{label} 时辰/农历透明提示未直出：{res['caveats']}")
    if res["chatCount"] != 1 or not res["chatInActions"] or not res["chatFirst"]:
        failures.append(f"{label} 聊天主按钮唯一性/位置回归：{res}")
    if res["actionIds"] != ["chat", "shareHehun", "hhSavePair", "hhInvite"]:
        failures.append(f"{label} 行动顺序回归：{res['actionIds']}")
    if any((not x["vis"]) or x["h"] < 43 for x in res["actionRects"]):
        failures.append(f"{label} 行动触控回归：{res['actionRects']}")
    if res["actionRel"] is None or res["actionRel"] > 1050 or res["chatRel"] != res["actionRel"]:
        failures.append(f"{label} 行动/聊天未明显上移：{res}")
    if res["resultH"] > 2200:
        failures.append(f"{label} 结果高度未收口：{res['resultH']}")
    if not res["badgeVisible"] or not res["brandVisible"]:
        failures.append(f"{label} 娱乐/品牌标记消失：{res}")


def main() -> int:
    try:
        from playwright.sync_api import sync_playwright
    except ImportError:
        print("probe_round216_hehun_progressive_chat SKIP-ENV: playwright 未安装")
        return 2
    try:
        srv, base = start_server()
    except Exception as exc:
        print("probe_round216_hehun_progressive_chat SKIP-ENV:", exc)
        return 2
    failures: list[str] = []
    try:
        with sync_playwright() as pw:
            browser = pw.chromium.launch()
            seed = (
                "localStorage.setItem('xmguest','1');"
                "localStorage.setItem('welcomed','1');"
                "localStorage.setItem('me',JSON.stringify({y:1995,m:5,d:20,h:9,g:'女',n:'阿雪'}));"
            )
            for label, vp, dark in [
                ("mobile390", {"width": 390, "height": 844}, False),
                ("narrow320-dark", {"width": 320, "height": 700}, True),
            ]:
                ctx = browser.new_context(
                    viewport=vp, is_mobile=True, has_touch=True,
                    color_scheme="dark" if dark else "light", service_workers="block")
                ctx.add_init_script(seed)
                page = ctx.new_page()
                errors: list[str] = []
                page.on("pageerror", lambda e: errors.append(str(e)))
                api_json = submit(page, base)
                res = audit(page)
                check_initial(res, label, failures)

                expected = [x for x in (api_json.get("warm", {}).get("reply") or [])
                            if not re.search(r"时辰没填|生日按农历换算", x)]
                if res["detailTexts"] != expected:
                    failures.append(f"{label} 折叠判词顺序/内容不等价：{res['detailTexts']} != {expected}")

                # 键盘展开：全部原句出现，透明提示仍留在折叠层外。
                page.evaluate("document.querySelector('.hh-warm-fold summary').focus()")
                page.keyboard.press("Enter")
                page.wait_for_timeout(180)
                opened = audit(page)
                print(label, "expanded", json.dumps({
                    "open": opened["foldOpen"], "visible": opened["detailVisible"],
                    "count": opened["detailCount"], "ox": opened["ox"]
                }, ensure_ascii=False))
                if not opened["foldOpen"] or opened["detailVisible"] != opened["detailCount"] or opened["ox"] > 0:
                    failures.append(f"{label} 细看展开回归：{opened}")

                # 主聊天钮打开侧栏；结果内仍只有这一颗入口。
                page.evaluate("document.querySelector('#hhResult .hh-result-actions [data-chat-entry]').click()")
                page.wait_for_timeout(350)
                chat = page.evaluate(r"""() => ({
                  open: document.getElementById('recentSidebar')?.classList.contains('open'),
                  entries: document.querySelectorAll('#hhResult [data-chat-entry]').length,
                  inputVisible: !!document.getElementById('chatInput')?.checkVisibility()
                })""")
                print(label, "chat-open", chat)
                if not chat["open"] or not chat["inputVisible"] or chat["entries"] != 1:
                    failures.append(f"{label} 聊天打开/唯一入口回归：{chat}")
                page.keyboard.press("Escape")
                page.wait_for_timeout(120)

                # 旧缓存没有 quick_read：保持连续全文兜底，不造只剩导语的折叠壳。
                legacy = dict(api_json)
                legacy["warm"] = dict(api_json.get("warm") or {})
                legacy["warm"].pop("quick_read", None)
                old = page.evaluate(r"""(j) => {
                  const html = buildHehunResult(j);
                  const d = document.createElement('div');
                  d.innerHTML = html;
                  return {
                    fold: !!d.querySelector('.hh-warm-fold'),
                    cap: !!d.querySelector('.hh-detail-cap'),
                    replyCount: d.querySelectorAll('.warm-reply > p').length,
                    chatCount: d.querySelectorAll('[data-chat-entry]').length
                  };
                }""", legacy)
                want_count = len(api_json.get("warm", {}).get("reply") or [])
                if old["fold"] or not old["cap"] or old["replyCount"] != want_count or old["chatCount"] != 1:
                    failures.append(f"{label} 旧缓存连续全文兜底回归：{old}")
                if errors:
                    failures.append(f"{label} 页面运行错误：" + " | ".join(errors[:3]))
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
        print("probe_round216_hehun_progressive_chat FAIL")
        for f in failures:
            print(" -", f)
        return 1
    print("probe_round216_hehun_progressive_chat PASS hehun progressive detail + chat action")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
