#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""probe_round214_bazi_progressive_reading.py — 第214轮八字结果渐进阅读回归。

判据：
1. 空问题先见日主/底色/今日建议/下一步；细讲句收进原生 details，原句不删。
2. 带问题先见完整答案主干（对应点、行动、总结），周边年/时/冲合再折叠。
3. 幸运色/数字/时段等 5 项默认只占一个明确入口；展开后事实与依据完整。
4. 聊天/分享/细看区顺序不变且位置上移；320px 深色无横向溢出。

退出码：0 全绿；1 有回归；2 环境不可用。
"""
from __future__ import annotations

import json
import re
import sys
import time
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


def wait_true(page, js: str, timeout_ms: int = 12000) -> bool:
    deadline = time.time() + timeout_ms / 1000
    while time.time() < deadline:
        try:
            if page.evaluate(js):
                return True
        except Exception:
            pass
        page.wait_for_timeout(160)
    return False


def audit(page) -> dict:
    return page.evaluate(r"""() => {
      const card = document.querySelector('.bazi-result-card');
      const q = s => card && card.querySelector(s);
      const qa = s => card ? [...card.querySelectorAll(s)] : [];
      const Y = e => e ? Math.round(e.getBoundingClientRect().top + scrollY) : null;
      const H = e => e ? Math.round(e.getBoundingClientRect().height) : null;
      const relY = e => e && card ? Y(e) - Y(card) : null;
      const direct = qa('.warm-reply > p').map(p => p.textContent.trim());
      const rest = qa('.warm-reply-rest p').map(p => p.textContent.trim());
      return {
        ox: document.documentElement.scrollWidth - document.documentElement.clientWidth,
        resultH: H(card),
        direct,
        directCount: direct.length,
        directText: direct.join('\n'),
        rest,
        restCount: rest.length,
        restVisible: !!q('.warm-reply-rest')?.checkVisibility(),
        replyFold: !!q('.warm-reply-fold'),
        replyFoldOpen: !!q('.warm-reply-fold')?.open,
        replySummary: q('.warm-reply-fold summary')?.textContent.trim() || '',
        replyFoldH: H(q('.warm-reply-fold')),
        tailAfterFold: (() => {
          const ps = qa('.warm-reply > p');
          const last = ps[ps.length - 1];
          return !!(last && last.previousElementSibling &&
            last.previousElementSibling.classList.contains('warm-reply-fold'));
        })(),
        energyFold: !!q('.energy-fold'),
        energyFoldOpen: !!q('.energy-fold')?.open,
        energySummary: q('.energy-fold summary')?.textContent.trim() || '',
        energyFoldH: H(q('.energy-fold')),
        energyVisible: !!q('.energy-card')?.checkVisibility(),
        energyFacts: qa('.energy-item').length,
        energyVisibleFacts: qa('.energy-item').filter(x => x.checkVisibility()).length,
        energyBasis: q('.energy-card .warm-basis')?.textContent.length || 0,
        allText: card ? card.textContent : '',
        chatRel: relY(q('[data-chat-entry]')),
        detailRel: relY(q('.result-detail-zone')),
        order: [
          Y(q('.warm-reply-fold')), Y(q('.energy-fold')), Y(q('.warm-badge')),
          Y(q('.cite-wrap')), Y(q('[data-chat-entry]')), Y(q('.result-detail-zone'))
        ],
        chatCount: qa('[data-chat-entry]').length,
        share: !!q('#shareBazi'),
        saCount: qa('#saZone button').length
      };
    }""")


def submit_bazi(page, base: str, question: str = "") -> None:
    page.goto(base + "/?view=bazi", wait_until="domcontentloaded")
    page.wait_for_selector("#submit", timeout=10000)
    page.wait_for_timeout(450)
    page.select_option("#gender", "女")
    page.fill("#year", "1995")
    page.fill("#month", "5")
    page.fill("#day", "20")
    page.evaluate("document.querySelector('#baziAdvanced').open=true")
    page.fill("#hour", "9")
    if question:
        page.fill("#question", question)
    page.click("#submit")
    page.wait_for_selector(".bazi-result-card", timeout=10000)
    page.wait_for_timeout(500)


def check_common(res: dict, label: str, qmode: bool, failures: list[str]) -> None:
    print(label, "metrics", json.dumps({
        "resultH": res["resultH"], "direct": res["directCount"], "rest": res["restCount"],
        "replyFoldH": res["replyFoldH"], "energyFoldH": res["energyFoldH"],
        "chatRel": res["chatRel"], "detailRel": res["detailRel"], "ox": res["ox"]
    }, ensure_ascii=False))
    if res["ox"] > 0:
        failures.append(f"{label} 横向溢出：{res['ox']}")
    if not res["replyFold"] or res["replyFoldOpen"] or res["restVisible"]:
        failures.append(f"{label} 细讲层初始状态回归：{res}")
    if res["restCount"] < 3:
        failures.append(f"{label} 细讲句数量异常：{res['restCount']}")
    m = re.search(r"（(\d+)句）", res["replySummary"])
    if not m or int(m.group(1)) != res["restCount"]:
        failures.append(f"{label} 细讲入口数量不符：{res['replySummary']} / {res['restCount']}")
    if not res["energyFold"] or res["energyFoldOpen"] or res["energyVisible"]:
        failures.append(f"{label} 本命小参考初始状态回归：{res}")
    if res["energyFoldH"] > 72:
        failures.append(f"{label} 本命小参考收起后仍过高：{res['energyFoldH']}")
    if res["energyFacts"] != 5 or res["energyVisibleFacts"] != 0 or res["energyBasis"] < 40:
        failures.append(f"{label} 本命小参考事实/依据缺失：{res}")
    if "幸运色、数字、时段" not in res["energySummary"]:
        failures.append(f"{label} 本命小参考入口不明：{res['energySummary']}")
    if not all(res["order"][i] < res["order"][i + 1] for i in range(5)):
        failures.append(f"{label} 细讲/小参考/依据/行动/细看顺序回归：{res['order']}")
    if res["chatCount"] != 1 or not res["share"] or res["saCount"] != 8:
        failures.append(f"{label} 行动结构回归：{res}")
    lim = 1750 if qmode else 1550
    if res["chatRel"] is None or res["chatRel"] > lim:
        failures.append(f"{label} 聊天动作未上移：{res['chatRel']}")
    if not all(x in res["allText"] for x in res["rest"]):
        failures.append(f"{label} 折叠细讲原句未保留在 DOM")


def main() -> int:
    try:
        from playwright.sync_api import sync_playwright
    except ImportError:
        print("probe_round214_bazi_progressive_reading SKIP-ENV: playwright 未安装")
        return 2
    try:
        srv, base = start_server()
    except Exception as exc:
        print("probe_round214_bazi_progressive_reading SKIP-ENV:", exc)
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
            for label, vp, dark, question in [
                ("mobile390-empty", {"width": 390, "height": 844}, False, ""),
                ("narrow320-dark-empty", {"width": 320, "height": 700}, True, ""),
                ("mobile390-question", {"width": 390, "height": 844}, False, "最近感情怎么样？"),
            ]:
                ctx = browser.new_context(
                    viewport=vp, is_mobile=True, has_touch=True,
                    color_scheme="dark" if dark else "light", service_workers="block")
                ctx.add_init_script(seed)
                page = ctx.new_page()
                errors: list[str] = []
                page.on("pageerror", lambda e: errors.append(str(e)))
                submit_bazi(page, base, question)
                res = audit(page)
                check_common(res, label, bool(question), failures)

                if question:
                    if res["directCount"] != 4 or "你问「最近感情怎么样？」" not in res["directText"] or \
                            "总结一句" not in res["directText"]:
                        failures.append(f"{label} 提问答案主干被折叠：{res['direct']}")
                    if "另外你盘里" not in "\n".join(res["rest"]):
                        failures.append(f"{label} 提问周边关系未进细讲层：{res['rest']}")
                else:
                    if res["directCount"] != 4 or "日主" not in res["direct"][0] or \
                            "想问具体的事" not in res["direct"][-1] or not res["tailAfterFold"]:
                        failures.append(f"{label} 空问题摘要层回归：{res['direct']}")
                    if not any("时柱" in x or "今年" in x for x in res["rest"]):
                        failures.append(f"{label} 空问题细讲层内容不符：{res['rest']}")

                # 键盘打开细讲层：原句逐字出现，且不是把同一批开头再播一遍。
                page.evaluate("document.querySelector('.warm-reply-fold summary').focus()")
                page.keyboard.press("Enter")
                page.wait_for_timeout(180)
                opened = audit(page)
                if not opened["replyFoldOpen"] or not opened["restVisible"] or \
                        opened["restCount"] != res["restCount"]:
                    failures.append(f"{label} 细讲层键盘展开回归：{opened}")
                if opened["directText"] != res["directText"]:
                    failures.append(f"{label} 展开后摘要被重排/重复：{opened['direct']}")

                # 本命小参考可展开：5 项事实和依据原路恢复。
                page.evaluate("document.querySelector('.energy-fold summary').click()")
                page.wait_for_timeout(180)
                opened2 = audit(page)
                print(label, "expanded", json.dumps({
                    "replyOpen": opened["replyFoldOpen"], "energyOpen": opened2["energyFoldOpen"],
                    "visibleFacts": opened2["energyVisibleFacts"],
                    "resultH": opened2["resultH"], "ox": opened2["ox"]
                }, ensure_ascii=False))
                if not opened2["energyFoldOpen"] or not opened2["energyVisible"] or \
                        opened2["energyVisibleFacts"] != 5:
                    failures.append(f"{label} 本命小参考展开事实回归：{opened2}")
                if opened2["ox"] > 0:
                    failures.append(f"{label} 展开后横向溢出：{opened2['ox']}")

                # 主聊天入口仍在细看区前且真实打开侧栏。
                page.evaluate(
                    "document.querySelector('.bazi-result-card [data-chat-entry]').click()")
                page.wait_for_timeout(240)
                chat_open = page.evaluate(
                    "document.querySelector('#recentSidebar')?.classList.contains('open')")
                if not chat_open:
                    failures.append(f"{label} 聊天动作未打开侧栏")
                page.evaluate("document.querySelector('#recentClose')?.click()")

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
        print("probe_round214_bazi_progressive_reading FAIL")
        for f in failures:
            print(" -", f)
        return 1
    print("probe_round214_bazi_progressive_reading PASS bazi progressive reading")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
