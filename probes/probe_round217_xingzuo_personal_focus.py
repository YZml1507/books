#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""probe_round217_xingzuo_personal_focus.py — 第217轮星座个性化焦点回归。

判据：
1. 未建档/游客仍看「当班」主卡，接口不带 focus_sign，结构与原文案不变。
2. 已建档用户主卡按自己的太阳星座展示，明示生日来源；今日当班降级为一行对照。
3. focus_sign 只接星座名并驱动后端 AI facts；聊天上下文与分享海报讲同一座。
4. 自己的星座正好当班时不重复；在本命盘抽屉补完生日后主卡无刷新跳转地更新。
5. 十二宫全览/我的高亮/翻日期保持，390/320 深色无横向溢出和 JS 错误。

退出码：0 全绿；1 有回归；2 环境不可用。
"""
from __future__ import annotations

import json
import sys
import urllib.parse
import urllib.request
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
from guji.llm_polish import facts_xingzuo  # noqa: E402

PATCH = r"""
window.__posterTexts=[];
(function(){
  const proto = window.CanvasRenderingContext2D && CanvasRenderingContext2D.prototype;
  if (!proto || proto.__r217Patched) return;
  const old = proto.fillText;
  proto.fillText = function(text, x, y, maxWidth) {
    try { window.__posterTexts.push(String(text)); } catch (e) {}
    return old.call(this, text, x, y, maxWidth);
  };
  proto.__r217Patched = true;
})();
"""


def seed(me: dict | None = None, dark: bool = False) -> str:
    out = (PATCH +
           "localStorage.setItem('xmguest','1');"
           "localStorage.setItem('welcomed','1');")
    if me:
        out += "localStorage.setItem('me'," + json.dumps(json.dumps(me, ensure_ascii=False)) + ");"
    if dark:
        out += "localStorage.setItem('uiTheme','dark');"
    return out


def set_fixed_date(page, year="2027", month="1", day="1") -> None:
    page.click("#xzDateToggle")
    page.evaluate(
        """([y,m,d]) => {
          xz_year.value=y; xz_year.dispatchEvent(new Event('change',{bubbles:true}));
          xz_month.value=m; xz_month.dispatchEvent(new Event('change',{bubbles:true}));
          xz_day.value=d; xz_day.dispatchEvent(new Event('change',{bubbles:true}));
        }""",
        [year, month, day],
    )
    page.click("#xzSubmit")
    page.wait_for_function(
        "() => document.getElementById('xzDateLabel')?.textContent === '%s年%s月%s日'" % (
            int(year), int(month), int(day)),
        timeout=10000,
    )
    page.wait_for_timeout(350)


def audit(page) -> dict:
    return page.evaluate(r"""() => {
      const q=s=>document.querySelector(s), qa=s=>[...document.querySelectorAll(s)];
      const R=e=>e?e.getBoundingClientRect():null;
      return {
        ox:document.documentElement.scrollWidth-document.documentElement.clientWidth,
        resultH:R(q('#xzResult'))?.height||0,
        label:q('.xz-today-label')?.textContent||'',
        sign:q('.xz-today-sign')?.textContent||'',
        src:q('.xz-hero-src')?.textContent||'',
        srcVis:!!q('.xz-hero-src')?.checkVisibility(),
        note:q('.xz-today-note')?.innerText||'',
        duty:q('.xz-duty-label')?.textContent||'',
        detail:q('.xz-detail')?.innerText||'',
        palace:q('.xz-palace-line')?.innerText||'',
        palaceNote:q('.xz-palace-note')?.innerText||'',
        mineDom:qa('.xz-mine-tag').length,
        mineVisible:qa('.xz-mine-tag').filter(x=>x.checkVisibility()).length,
        moreOpen:!!q('.xz-more-signs')?.open,
        chat:buildChatContext('xingzuo'),
        raw:sessionStorage.getItem('lastResult:xingzuo')||''
      };
    }""")


def main() -> int:
    try:
        from playwright.sync_api import sync_playwright
    except ImportError:
        print("probe_round217_xingzuo_personal_focus SKIP-ENV: playwright 未安装")
        return 2
    try:
        srv, base = start_server()
    except Exception as exc:
        print("probe_round217_xingzuo_personal_focus SKIP-ENV:", exc)
        return 2
    failures: list[str] = []
    try:
        api_url = base + "/api/xingzuo?date=2027-01-01&focus_sign=" + urllib.parse.quote("金牛")
        with urllib.request.urlopen(api_url, timeout=8) as resp:
            api_json = json.loads(resp.read().decode("utf-8"))
        facts = facts_xingzuo(api_json)
        print("api-focus", {"focus": api_json.get("focus_sign"), "facts": facts[:5]})
        if api_json.get("focus_sign") != "金牛":
            failures.append("后端 focus_sign 未 additive 回显")
        if not any("用户太阳星座：金牛座" in x for x in facts) or \
                not any("写作重点：爱情/事业/财运按用户太阳星座写" in x for x in facts):
            failures.append(f"AI facts 未按 focus 宫组织：{facts}")
        with urllib.request.urlopen(base + "/api/xingzuo?date=2027-01-01&focus_sign=x", timeout=8) as resp:
            bad_json = json.loads(resp.read().decode("utf-8"))
        if "focus_sign" in bad_json:
            failures.append("非法 focus_sign 未静默忽略")

        with sync_playwright() as pw:
            browser = pw.chromium.launch()

            # 1) 游客固定日期：仍是当班主卡，任何星座请求都不带 focus_sign。
            ctx = browser.new_context(viewport={"width": 390, "height": 844}, service_workers="block")
            ctx.add_init_script(seed())
            page = ctx.new_page()
            urls: list[str] = []
            page.on("request", lambda r: urls.append(r.url) if "/api/xingzuo" in r.url else None)
            errors: list[str] = []
            page.on("pageerror", lambda e: errors.append(str(e)))
            page.goto(base + "/?view=xingzuo", wait_until="domcontentloaded")
            page.wait_for_selector(".xz-detail", timeout=10000)
            set_fixed_date(page)
            g = audit(page)
            print("guest-fixed", json.dumps({k: g[k] for k in ("label", "sign", "src", "note", "palace", "resultH", "ox")}, ensure_ascii=False))
            if g["label"] != "当日当班" or g["sign"] != "天秤" or g["src"] or g["duty"]:
                failures.append(f"游客当班主卡结构回归：{g}")
            if "当日当班" not in g["label"] or "宜开口" not in g["note"] or "天秤宫" not in g["palace"]:
                failures.append(f"游客固定日期文案缺失：{g}")
            if g["mineDom"] != 0 or g["mineVisible"] != 0 or "_xz_focus" in g["raw"]:
                failures.append(f"游客不应出现个人标记/元数据：{g}")
            if any("focus_sign=" in u for u in urls):
                failures.append(f"游客请求泄露 focus_sign：{urls}")
            if g["chat"]["msg"].find("天秤座当班") < 0 or g["chat"]["facts"] != ["今天轮到天秤座当班"]:
                failures.append(f"游客聊天上下文回归：{g['chat']}")
            if g["ox"] > 0 or errors:
                failures.append(f"游客溢出/JS错误：{g['ox']} {errors[:2]}")
            ctx.close()

            # 2) 金牛用户：主卡讲金牛，当班天秤是一行对照；聊天/海报同座。
            for label, vp, dark in [
                ("profile390", {"width": 390, "height": 844}, False),
                ("profile320-dark", {"width": 320, "height": 700}, True),
            ]:
                ctx = browser.new_context(
                    viewport=vp, service_workers="block", is_mobile=True,
                    has_touch=True, color_scheme="dark" if dark else "light")
                ctx.add_init_script(seed({"y": 1995, "m": 5, "d": 20, "h": 9, "g": "女", "n": "阿雪"}, dark))
                page = ctx.new_page()
                urls = []
                page.on("request", lambda r: urls.append(r.url) if "/api/xingzuo" in r.url else None)
                errors = []
                page.on("pageerror", lambda e: errors.append(str(e)))
                page.goto(base + "/?view=xingzuo", wait_until="domcontentloaded")
                page.wait_for_selector(".xz-detail", timeout=10000)
                initial = audit(page)
                set_fixed_date(page)
                d = audit(page)
                print(label, json.dumps({k: d[k] for k in ("label", "sign", "src", "duty", "note", "palace", "mineDom", "mineVisible", "resultH", "ox")}, ensure_ascii=False))
                if initial["label"] != "你的太阳星座" or initial["sign"] != "金牛":
                    failures.append(f"{label} 首屏自动结果未个性化：{initial}")
                if d["label"] != "你的太阳星座" or d["sign"] != "金牛" or not d["srcVis"] or "5月20日" not in d["src"]:
                    failures.append(f"{label} 个人主卡/生日来源缺失：{d}")
                if d["duty"] != "当日当班：天秤" or "宜开口" not in d["note"]:
                    failures.append(f"{label} 当班对照行缺失：{d}")
                if "金牛宫" not in d["palace"] or "稳住自己的节奏" not in d["palaceNote"]:
                    failures.append(f"{label} 宫殿/底色未按金牛：{d}")
                for frag in ("从具体的近况聊起", "做减法", "有副业灵感"):
                    if frag not in d["detail"]:
                        failures.append(f"{label} 三维未按金牛固定日文案：{frag} {d['detail']}")
                if d["mineDom"] != 1 or d["mineVisible"] != 0:
                    failures.append(f"{label} 十二宫我的标记仍应只在折叠层内：{d}")
                if not any("focus_sign=" in u for u in urls):
                    failures.append(f"{label} 请求未带 focus_sign：{urls}")
                if any("1995" in u or "%E5%B9%B4" in u for u in urls):
                    failures.append(f"{label} 自动星座请求疑似带生日本体：{urls}")
                ch = d["chat"]
                if "金牛座" not in ch["msg"] or not any("我的太阳星座：金牛座" in x for x in ch["facts"]) or \
                        not any("今天轮到天秤座当班" in x for x in ch["facts"]):
                    failures.append(f"{label} 聊天上下文主客体割裂：{ch}")
                if "_xz_focus" not in d["raw"] or "金牛" not in d["raw"]:
                    failures.append(f"{label} 结果元数据未冻结个人星座：{d['raw'][:160]}")

                # 十二宫展开后“我”可见；翻日期仍保留展开态。
                if label == "profile390":
                    page.click(".xz-more-signs summary")
                    page.wait_for_timeout(120)
                    grid = page.evaluate(r"""() => ({
                      open:document.querySelector('.xz-more-signs')?.open,
                      mineVisible:[...document.querySelectorAll('.xz-mine-tag')].filter(x=>x.checkVisibility()).length,
                      activeMine:!!document.querySelector('.xz-card.xz-mine.xz-active')
                    })""")
                    print(label + "-grid", grid)
                    if not grid["open"] or grid["mineVisible"] != 1 or grid["activeMine"]:
                        failures.append(f"{label} 十二宫我的高亮/当班区分回归：{grid}")
                    page.click("#xzNext")
                    page.wait_for_timeout(900)
                    if not page.evaluate("!!document.querySelector('.xz-more-signs')?.open"):
                        failures.append(f"{label} 翻日后十二宫展开态未保留")

                    # 海报：捕获 canvas fillText，主标题/明细都应是金牛；天秤只作当班次级行。
                    page.evaluate("document.getElementById('shareXingzuo').click()")
                    page.wait_for_selector(".poster-modal-backdrop.open", timeout=15000)
                    texts = page.evaluate("window.__posterTexts.join('|')")
                    print(label + "-poster-texts", texts[:260])
                    if "金牛座" not in texts or "按生日" not in texts:
                        failures.append(f"{label} 海报标题未按个人星座/来源：{texts[:220]}")
                    duty_now = page.evaluate("document.querySelector('.xz-duty-label')?.textContent || ''")
                    duty_sign = duty_now.split("：")[-1] if "：" in duty_now else ""
                    if "今日当班" not in texts or (duty_sign and duty_sign + "座" not in texts):
                        failures.append(f"{label} 海报缺今日当班对照：duty={duty_now} texts={texts[:220]}")
                    page.keyboard.press("Escape")
                    page.wait_for_timeout(150)

                if d["resultH"] > 680 or d["ox"] > 0 or errors:
                    failures.append(f"{label} 高度/溢出/JS错误：H={d['resultH']} ox={d['ox']} {errors[:2]}")
                ctx.close()

            # 3) 天秤用户在同日当班：标题合并，不再出现一行重复对照。
            ctx = browser.new_context(viewport={"width": 390, "height": 844}, service_workers="block")
            ctx.add_init_script(seed({"y": 1995, "m": 9, "d": 25, "h": 9, "g": "女"}))
            page = ctx.new_page()
            page.goto(base + "/?view=xingzuo", wait_until="domcontentloaded")
            page.wait_for_selector(".xz-detail", timeout=10000)
            set_fixed_date(page)
            same = audit(page)
            print("same-sign", json.dumps({k: same[k] for k in ("label", "sign", "src", "duty", "note")}, ensure_ascii=False))
            if same["label"] != "当日当班 · 也是你的星座" or same["sign"] != "天秤" or same["duty"]:
                failures.append(f"同座当班去重回归：{same}")
            ctx.close()

            # 4) 首次在星座页补生日：不跳转、不刷新，日运主卡随后切到个人星座。
            ctx = browser.new_context(viewport={"width": 390, "height": 844}, service_workers="block")
            ctx.add_init_script(seed())
            page = ctx.new_page()
            errors = []
            page.on("pageerror", lambda e: errors.append(str(e)))
            page.goto(base + "/?view=xingzuo", wait_until="domcontentloaded")
            page.wait_for_selector(".xz-detail", timeout=10000)
            before = audit(page)
            page.evaluate("document.getElementById('birthDrawer').open=true")
            page.fill("#b_year", "1995")
            page.fill("#b_month", "5")
            page.fill("#b_day", "20")
            page.fill("#b_hour", "9")
            page.select_option("#b_gender", "女")
            page.click("#birthSubmit")
            page.wait_for_selector("#birthResult .birth-card", timeout=15000)
            page.wait_for_function(
                "() => document.querySelector('.xz-today-label')?.textContent === '你的太阳星座'",
                timeout=10000)
            after = audit(page)
            scroll_y = page.evaluate("scrollY")
            print("birth-first-update", json.dumps({
                "before": [before["label"], before["sign"]],
                "after": [after["label"], after["sign"], after["src"]],
                "scrollY": scroll_y,
            }, ensure_ascii=False))
            if before["label"] == "你的太阳星座" or after["sign"] != "金牛" or "5月20日" not in after["src"]:
                failures.append(f"补生日后主卡未即时个性化：before={before} after={after}")
            if errors:
                failures.append("补生日路径 JS 错误：" + " | ".join(errors[:2]))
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
        print("probe_round217_xingzuo_personal_focus FAIL")
        for f in failures:
            print(" -", f)
        return 1
    print("probe_round217_xingzuo_personal_focus PASS xingzuo personal focus + chat/poster coherence")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
