#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""probe_round215_qiming_names_progressive.py — 第215轮起名名单渐进披露回归。

判据：
1. 8 张候选卡仍在 DOM，但首层只完整露出契合度前 3；其余进明确计数 details。
2. 展开后第 4–8 名卡片、出处、评分和心水收藏完整可用。
3. 风格 chip/换批仍真实重算，新名单默认重新收起；分享与 AI 点评明显上移。
4. 320px 深色无横向溢出，无结构 emoji 回归。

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
      const root = document.querySelector('#qmResult');
      const q = s => root && root.querySelector(s);
      const qa = s => root ? [...root.querySelectorAll(s)] : [];
      const Y = e => e ? Math.round(e.getBoundingClientRect().top + scrollY) : null;
      const H = e => e ? Math.round(e.getBoundingClientRect().height) : null;
      const ry = Y(root);
      const cards = qa('.calc-grid .calc-block');
      const visible = cards.filter(x => x.checkVisibility());
      return {
        ox: document.documentElement.scrollWidth - document.documentElement.clientWidth,
        resultH: H(root),
        cards: cards.length,
        visibleCards: visible.length,
        visibleNames: visible.map(x => (x.querySelector('h3')?.textContent || '').split('\n')[0]),
        hiddenNames: cards.filter(x => !x.checkVisibility())
          .map(x => (x.querySelector('h3')?.textContent || '').split('\n')[0]),
        allNames: cards.map(x => (x.querySelector('h3')?.textContent || '').split('\n')[0]),
        more: !!q('.qm-more-names'),
        moreOpen: !!q('.qm-more-names')?.open,
        moreH: H(q('.qm-more-names')),
        moreSummary: q('.qm-more-names summary')?.textContent.trim() || '',
        moreInGrid: !!(q('.qm-more-names') && q('.qm-more-names').parentElement?.classList.contains('calc-grid')),
        shareRel: q('#shareQiming') ? Y(q('#shareQiming')) - ry : null,
        aiRel: q('#nameReviewBtn') ? Y(q('#nameReviewBtn')) - ry : null,
        basisRel: q('.qm-basis') ? Y(q('.qm-basis')) - ry : null,
        controls: qa('button,summary,a').filter(x => x.checkVisibility()).length,
        lines: (root?.innerText || '').split('\n').filter(x => x.trim()).length,
        chars: (root?.innerText || '').length,
        scoreDetails: qa('.qm-score-detail').length,
        activeStyle: q('.qm-style-chip.active')?.dataset.style || '',
        badEmoji: /[\u{1F300}-\u{1FAFF}\u2600-\u27BF]/u.test(root?.innerText || '')
      };
    }""")


def submit(page, base: str) -> None:
    page.goto(base + "/?view=qiming", wait_until="domcontentloaded")
    page.wait_for_selector("#qmSubmit", timeout=10000)
    page.wait_for_timeout(400)
    page.fill("#qm_surname", "林")
    page.fill("#qm_year", "1995")
    page.fill("#qm_month", "5")
    page.fill("#qm_day", "20")
    page.select_option("#qm_gender", "女")
    page.click("#qmSubmit")
    page.wait_for_selector("#qmResult .calc-grid .calc-block", timeout=15000)
    page.wait_for_timeout(500)


def check_initial(res: dict, label: str, failures: list[str]) -> None:
    print(label, "initial", json.dumps({
        "resultH": res["resultH"], "cards": res["cards"], "visible": res["visibleCards"],
        "controls": res["controls"], "shareRel": res["shareRel"], "aiRel": res["aiRel"],
        "moreH": res["moreH"], "lines": res["lines"], "ox": res["ox"]
    }, ensure_ascii=False))
    if res["ox"] > 0 or res["badEmoji"]:
        failures.append(f"{label} 横溢/结构emoji回归：{res}")
    if res["cards"] != 8 or res["visibleCards"] != 3 or len(res["hiddenNames"]) != 5:
        failures.append(f"{label} 前三甲/其余候选可见性回归：{res}")
    if not res["more"] or res["moreOpen"] or not res["moreInGrid"]:
        failures.append(f"{label} 再看层缺失/初始展开/网格位置回归：{res}")
    if res["moreH"] > 72:
        failures.append(f"{label} 再看层收起后过高：{res['moreH']}")
    m = re.search(r"其余(\d+)个名字", res["moreSummary"])
    if not m or int(m.group(1)) != len(res["hiddenNames"]):
        failures.append(f"{label} 再看层数量不明：{res['moreSummary']}")
    if res["scoreDetails"] != 8:
        failures.append(f"{label} 评分拆解数量缺失：{res['scoreDetails']}")
    if res["resultH"] > 2200 or res["shareRel"] is None or res["shareRel"] > 1800:
        failures.append(f"{label} 分享动作未明显上移：{res}")
    if res["controls"] > 18:
        failures.append(f"{label} 首层控件仍过多：{res['controls']}")


def main() -> int:
    try:
        from playwright.sync_api import sync_playwright
    except ImportError:
        print("probe_round215_qiming_names_progressive SKIP-ENV: playwright 未安装")
        return 2
    try:
        srv, base = start_server()
    except Exception as exc:
        print("probe_round215_qiming_names_progressive SKIP-ENV:", exc)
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
                submit(page, base)
                res = audit(page)
                check_initial(res, label, failures)

                # 键盘打开“再看”：后 5 张完整出现，第一张 hidden 卡的心水真实可点。
                page.evaluate("document.querySelector('.qm-more-names summary').focus()")
                page.keyboard.press("Enter")
                page.wait_for_timeout(180)
                opened = audit(page)
                print(label, "expanded", json.dumps({
                    "visible": opened["visibleCards"], "open": opened["moreOpen"],
                    "hidden": len(opened["hiddenNames"]), "ox": opened["ox"]
                }, ensure_ascii=False))
                if not opened["moreOpen"] or opened["visibleCards"] != 8 or opened["hiddenNames"]:
                    failures.append(f"{label} 再看层展开候选缺失：{opened}")
                if opened["allNames"] != res["allNames"] or any(not x for x in opened["allNames"]):
                    failures.append(f"{label} 展开后名单顺序/姓名丢失：{opened['allNames']}")
                if opened["ox"] > 0:
                    failures.append(f"{label} 展开后横向溢出：{opened['ox']}")

                # nth-of-type 对嵌套结构不稳；直接取所有心水按钮中的第4枚（索引3）。
                fav_state = page.evaluate(r"""() => {
                  const bs=[...document.querySelectorAll('#qmResult .qm-fav')];
                  const b=bs[3];
                  if (!b) return {missing:true};
                  b.click();
                  return new Promise(resolve => setTimeout(() => resolve({
                    count:bs.length, on:b.classList.contains('on'),
                    use:b.querySelector('use')?.getAttribute('href') || ''
                  }), 180));
                }""")
                if fav_state.get("missing") or fav_state["count"] != 8 or                     not fav_state["on"] or fav_state["use"] != "#i-heart":
                    failures.append(f"{label} 后5名心水收藏链路回归：{fav_state}")

                # 风格 chip 换批真实重算；新批的“再看”回到收起，首层仍只见前三。
                with page.expect_response(
                    lambda r: "/api/qiming" in r.url and r.request.method == "POST",
                    timeout=10000):
                    page.evaluate("document.querySelector('#qmResult .qm-style-chip[data-style=\"chuci\"]').click()")
                page.wait_for_timeout(350)
                rebatch = audit(page)
                print(label, "rebatch", json.dumps({
                    "active": rebatch["activeStyle"], "visible": rebatch["visibleCards"],
                    "open": rebatch["moreOpen"], "cards": rebatch["cards"]
                }, ensure_ascii=False))
                if rebatch["activeStyle"] != "chuci" or rebatch["cards"] != 8 or                     rebatch["visibleCards"] != 3 or rebatch["moreOpen"]:
                    failures.append(f"{label} 换批/重新收起回归：{rebatch}")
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
        print("probe_round215_qiming_names_progressive FAIL")
        for f in failures:
            print(" -", f)
        return 1
    print("probe_round215_qiming_names_progressive PASS qiming top3 progressive names")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
