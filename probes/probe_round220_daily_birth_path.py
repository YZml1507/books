"""probe_round220_daily_birth_path.py — 首访生日增强路径触控与落点回归闸。

用户可见承诺：
1. 首访礼物封套里的「填生日，拆更准的」是完整触控目标：至少 44×44、
   单行、有明确次级按钮边界；它不再被说明句挤成句中小链接。
2. 关闭态视觉只保留两条清楚路径；说明句仍保留在 DOM/读屏上下文，
   表单展开后「生日只用于排盘」在输入区可见。
3. 点击生日路径后与拆签后的补生日提示同口径：打开表单、聚焦首个空字段，
   并用 R201 落点描边/「↓ 生日填在这里」说明页面为什么换位。
4. 首访控件数量、零门槛通用签路径、封面高度和 320/390/深色无溢出不回退。

退出码：0 全绿；1 有回归；2 环境不可用。
"""
from __future__ import annotations

import os
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
for _p in (ROOT, os.path.join(ROOT, "src")):
    if _p not in sys.path:
        sys.path.insert(0, _p)

from probes.probe_round126_progressive_account import start_server  # noqa: E402

try:
    sys.stdout.reconfigure(encoding="utf-8")
except Exception:
    pass

INITIAL = r"""() => {
  const q=s=>document.querySelector(s), qa=s=>[...document.querySelectorAll(s)];
  const rect=e=>{if(!e)return null;const r=e.getBoundingClientRect();
    return{x:+r.x.toFixed(1),y:+r.y.toFixed(1),bottom:+r.bottom.toFixed(1),w:+r.width.toFixed(1),h:+r.height.toFixed(1),vis:e.checkVisibility()}};
  const nav=(q('.bottom-nav')||{getBoundingClientRect:()=>({top:innerHeight})}).getBoundingClientRect().top;
  const controls=qa('#homeMain button,#homeMain summary,#homeMain input,#homeMain select,#homeMain [role="button"]')
    .filter(e=>{const r=e.getBoundingClientRect();return e.checkVisibility()&&r.bottom>0&&r.top<nav});
  const birth=q('#dailyBirthOpen'), gen=q('#dailyGenericReveal'), sub=q('.daily-cover-sub'), subtxt=q('.daily-cover-subtxt');
  const bcs=birth?getComputedStyle(birth):null;
  return {
    ox:document.documentElement.scrollWidth-document.documentElement.clientWidth,
    theme:document.documentElement.dataset.theme||'light',
    cover:rect(q('#dailyCover')), generic:rect(gen), birth:rect(birth), sub:rect(sub),
    birthText:birth?.textContent.trim()||'', birthFont:bcs?.fontSize||'', birthWhiteSpace:bcs?.whiteSpace||'',
    birthMinHeight:bcs?.minHeight||'', birthBorderWidth:bcs?.borderTopWidth||'',
    birthScrollWidth:birth?.scrollWidth||0, birthClientWidth:birth?.clientWidth||0,
    subtxtText:subtxt?.textContent||'', subtxtRect:rect(subtxt),
    firstFocus:document.body.classList.contains('home-first-focus'),
    controlCount:controls.length,
    askHidden:!!q('#dailyAsk')?.hidden,
    genericText:gen?.textContent.trim()||''
  };
}"""

AFTER_CLICK = r"""() => {
  const q=s=>document.querySelector(s);
  const ask=q('#dailyAsk'), note=q('.da-note-text'), subtxt=q('.daily-cover-subtxt');
  const after=ask?getComputedStyle(ask,'::after'):null;
  const cs=ask?getComputedStyle(ask):null;
  const rect=e=>{if(!e)return null;const r=e.getBoundingClientRect();
    return{y:+r.y.toFixed(1),bottom:+r.bottom.toFixed(1),w:+r.width.toFixed(1),h:+r.height.toFixed(1),vis:e.checkVisibility()}};
  return {
    ox:document.documentElement.scrollWidth-document.documentElement.clientWidth,
    askHidden:!!ask?.hidden, ask:rect(ask),
    focusKey:document.activeElement?.dataset?.k||'', focusCls:document.activeElement?.className||'',
    hit:!!ask?.classList.contains('scroll-target-hit'),
    pos:!!ask?.classList.contains('scroll-target-pos'),
    cue:ask?.getAttribute('data-scroll-cue')||'',
    outlineWidth:cs?.outlineWidth||'', outlineStyle:cs?.outlineStyle||'',
    afterContent:after?.content||'', afterDisplay:after?.display||'',
    note:note?.textContent||'', noteVisible:!!note?.checkVisibility(),
    subtxtDisplay:subtxt?getComputedStyle(subtxt).display:'missing',
    subtxtText:subtxt?.textContent||'',
    collapse:rect(q('.da-collapse')), submit:rect(q('.da-btn')),
    expanded:q('#dailyBirthOpen')?.getAttribute('aria-expanded')||''
  };
}"""


def main() -> int:
    try:
        from playwright.sync_api import sync_playwright
    except ImportError:
        print("probe_round220_daily_birth_path SKIP-ENV: playwright 未安装")
        return 2

    srv, base = start_server()
    failures: list[str] = []
    try:
        with sync_playwright() as pw:
            browser = pw.chromium.launch()
            cases = [
                ("mobile390", {"width": 390, "height": 844}, False),
                ("narrow320-dark", {"width": 320, "height": 700}, True),
                ("short320", {"width": 320, "height": 568}, False),
                ("desktop1280", {"width": 1280, "height": 800}, False),
            ]
            for label, viewport, dark in cases:
                ctx = browser.new_context(
                    viewport=viewport,
                    color_scheme=("dark" if dark else "light"),
                    service_workers="block",
                    locale="zh-CN",
                    timezone_id="Asia/Shanghai",
                    is_mobile=(viewport["width"] <= 390),
                    has_touch=(viewport["width"] <= 390),
                )
                ctx.add_init_script("localStorage.clear();localStorage.setItem('xmguest','1');" + ("localStorage.setItem('uiTheme','dark');" if dark else ""))
                page = ctx.new_page()
                errors: list[str] = []
                page.on("pageerror", lambda exc: errors.append(str(exc)))
                page.goto(base + "/", wait_until="domcontentloaded")
                page.wait_for_timeout(1200)
                d = page.evaluate(INITIAL)
                print(label + "-initial", d)
                if errors:
                    failures.append(f"{label} 页面 JS 错误：{errors[:2]}")
                if d["ox"] > 0:
                    failures.append(f"{label} 横向溢出：{d['ox']}")
                mobile = viewport["width"] <= 390
                if not d["askHidden"] or (mobile and not d["firstFocus"]):
                    failures.append(f"{label} 不是预期首访封面态：{d}")
                if not d["cover"] or not d["generic"] or not d["birth"]:
                    failures.append(f"{label} 礼物双路径缺失：{d}")
                    ctx.close()
                    continue
                cover_limit = 132 if mobile else 210
                if d["cover"]["h"] > cover_limit:
                    failures.append(f"{label} 封面高度异常增加：{d['cover']}")
                if d["birth"]["h"] < 44 or d["birth"]["w"] < 44 or d["birthMinHeight"] != "44px":
                    failures.append(f"{label} 生日路径触控面不足：{d['birth']} min={d['birthMinHeight']}")
                if d["birthWhiteSpace"] != "nowrap" or d["birthScrollWidth"] > d["birthClientWidth"] + 1:
                    failures.append(f"{label} 生日路径不是稳定单行：{d}")
                if d["birthBorderWidth"] in ("", "0px"):
                    failures.append(f"{label} 生日路径缺少次级按钮边界：{d}")
                if d["sub"] and d["birth"]["w"] >= d["sub"]["w"] - 1:
                    failures.append(f"{label} 生日路径仍被拉满/层级不清：birth={d['birth']} sub={d['sub']}")
                if d["subtxtText"] != "不用生日也能先看 ·":
                    failures.append(f"{label} 关闭态说明文本缺失：{d['subtxtText']}")
                if not d["subtxtRect"] or d["subtxtRect"]["w"] > 1.5:
                    failures.append(f"{label} 关闭态说明句仍占视觉宽度：{d['subtxtRect']}")
                if mobile and d["controlCount"] > 9:
                    failures.append(f"{label} 首访首屏控件数回退：{d['controlCount']}")
                if dark and d["theme"] != "dark":
                    failures.append(f"{label} 深色种子未生效：{d['theme']}")

                if mobile:
                    page.tap("#dailyBirthOpen")
                else:
                    page.click("#dailyBirthOpen")
                page.wait_for_timeout(320)
                opened = page.evaluate(AFTER_CLICK)
                print(label + "-opened", opened)
                if opened["ox"] > 0:
                    failures.append(f"{label} 展开后横向溢出：{opened['ox']}")
                if opened["askHidden"] or opened["expanded"] != "true":
                    failures.append(f"{label} 生日表单未按需打开/展开态错误：{opened}")
                if opened["focusKey"] != "y" or "da-in" not in opened["focusCls"]:
                    failures.append(f"{label} 首个空生日字段未聚焦：{opened}")
                if not opened["hit"] or not opened["pos"] or opened["cue"] != "↓ 生日填在这里":
                    failures.append(f"{label} R201 落点证据缺失：{opened}")
                if opened["outlineWidth"] in ("", "0px") or opened["outlineStyle"] == "none":
                    failures.append(f"{label} 落点描边不可见：{opened}")
                if "生日填在这里" not in opened["afterContent"] or opened["afterDisplay"] == "none":
                    failures.append(f"{label} 落点箭头/文案未渲染：{opened}")
                if "生日只用于排盘" not in opened["note"] or not opened["noteVisible"]:
                    failures.append(f"{label} 输入区隐私用途说明缺失：{opened}")
                if opened["subtxtDisplay"] != "none":
                    failures.append(f"{label} 表单展开后封套小注未退役：{opened['subtxtDisplay']}")
                if not opened["collapse"] or opened["collapse"]["h"] < 44 or not opened["submit"] or opened["submit"]["h"] < 44:
                    failures.append(f"{label} 表单出口/提交触控面回退：{opened}")
                ctx.close()

            # 通用签路径仍零门槛：点主按钮不应先打开生日表单。
            ctx = browser.new_context(viewport={"width": 390, "height": 844}, service_workers="block")
            ctx.add_init_script("localStorage.clear();localStorage.setItem('xmguest','1');")
            page = ctx.new_page()
            page.goto(base + "/", wait_until="domcontentloaded")
            page.wait_for_timeout(1000)
            page.click("#dailyGenericReveal")
            page.wait_for_timeout(1000)
            generic = page.evaluate(r"""() => ({
              askHidden:!!document.querySelector('#dailyAsk')?.hidden,
              coverExists:!!document.querySelector('#dailyCover'),
              revealed:(document.querySelector('#dailyCard')?.innerText||'').length>20,
              me:localStorage.getItem('me'),
              nudge:!!document.querySelector('#dailyPersonalizeGo')?.checkVisibility()
            })""")
            print("generic-path", generic)
            if not generic["askHidden"] or generic["coverExists"] or not generic["revealed"] or generic["me"] is not None:
                failures.append(f"通用签零门槛路径回退：{generic}")
            if not generic["nudge"]:
                failures.append(f"拆开后补生日提示缺失：{generic}")
            ctx.close()
            browser.close()
    finally:
        srv.terminate()
        try:
            srv.wait(timeout=5)
        except Exception:
            srv.kill()

    if failures:
        print("probe_round220_daily_birth_path FAIL")
        for failure in failures:
            print(" -", failure)
        return 1
    print("probe_round220_daily_birth_path PASS touch target + privacy/progressive cue + zero-gate")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
