#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""probe_round218_taohua_chat_action.py — 第218轮桃花聊天主行动回归。

判据：
1. 桃花结果动作排为「聊聊这件事 / 看看TA的气质画像 / 分享图」；
   聊天唯一且带 data-chat-entry，不再作为页尾自动补挂按钮。
2. 气质画像仍保持桃花专属 primary 视觉；品牌水印不因显式聊天入口丢失。
3. 390/320 深色无横向溢出，触控目标 ≥44px；聊天可打开侧栏，
   画像/分享链路不受动作重排影响。
退出码：0 全绿；1 有回归；2 环境不可用。
"""
from __future__ import annotations

import json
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

SEED = """localStorage.clear();localStorage.setItem('xmguest','1');
localStorage.setItem('welcomed','1');
localStorage.setItem('me',JSON.stringify({y:1995,m:5,d:20,h:9,g:'女',n:'阿雪'}));
"""

MEASURE = r"""() => {
 const root=document.querySelector('#thResult .th-result-card');
 const q=s=>root.querySelector(s),qa=s=>[...root.querySelectorAll(s)];
 const Y=e=>e?Math.round(e.getBoundingClientRect().top+scrollY):null;
 const H=e=>e?Math.round(e.getBoundingClientRect().height):null;
 const ry=Y(root);
 return {
  ox:document.documentElement.scrollWidth-document.documentElement.clientWidth,
  resultH:H(root),actionRel:Y(q('.th-result-actions'))-ry,
  chatRel:Y(q('.th-result-actions [data-chat-entry]'))-ry,
  chatCount:qa('[data-chat-entry]').length,
  strayBottomChat:qa(':scope > [data-chat-entry]').length,
  brand:!!q('.card-brand')?.checkVisibility(),brandRel:Y(q('.card-brand'))-ry,
  ids:qa('.th-result-actions button').map(x=>{
    const r=x.getBoundingClientRect();
    return {id:x.id||'chat',y:Y(x)-ry,h:Math.round(r.height),w:Math.round(r.width),text:x.innerText};
  }),
  smBg:getComputedStyle(q('#shareSoulmate')).backgroundImage,
  shareBg:getComputedStyle(q('#shareTaohua')).backgroundImage,
  chatBg:getComputedStyle(q('.th-result-actions [data-chat-entry]')).backgroundImage,
  order:['.th-key-grid','.th-result-actions','.th-why-fold','.warm-pro-fold','.th-rhythm-fold','.cross-ref','.card-brand']
    .map(s=>[s,Y(q(s))-ry])
 };
}"""


def submit(page, base: str) -> None:
    page.goto(base + "/?view=taohua", wait_until="domcontentloaded")
    page.wait_for_timeout(550)
    page.select_option("#th_gender", "女")
    page.click("#thSubmit")
    page.wait_for_selector("#thResult .th-result-card", timeout=12000)
    page.wait_for_timeout(500)


def main() -> int:
    try:
        from playwright.sync_api import sync_playwright
    except ImportError:
        print("probe_round218_taohua_chat_action SKIP-ENV: playwright 未安装")
        return 2
    try:
        srv, base = start_server()
    except Exception as exc:
        print("probe_round218_taohua_chat_action SKIP-ENV:", exc)
        return 2
    failures: list[str] = []
    try:
        with sync_playwright() as pw:
            browser = pw.chromium.launch()
            for label, vp, dark in [
                ("desktop1280", {"width": 1280, "height": 900}, False),
                ("mobile390", {"width": 390, "height": 844}, False),
                ("narrow320-dark", {"width": 320, "height": 700}, True),
            ]:
                ctx = browser.new_context(
                    viewport=vp, is_mobile=vp["width"] < 800,
                    has_touch=vp["width"] < 800, service_workers="block",
                    color_scheme="dark" if dark else "light")
                seed = SEED + ("localStorage.setItem('uiTheme','dark');" if dark else "")
                ctx.add_init_script(seed)
                page = ctx.new_page()
                errors: list[str] = []
                page.on("pageerror", lambda e: errors.append(str(e)))
                submit(page, base)
                st = page.evaluate(MEASURE)
                print(label, json.dumps(st, ensure_ascii=False))
                ids = [x["id"] for x in st["ids"]]
                if ids != ["chat", "shareSoulmate", "shareTaohua"]:
                    failures.append(f"{label} 动作顺序回归：{ids}")
                if st["chatCount"] != 1 or st["strayBottomChat"] != 0 or st["chatRel"] != st["actionRel"]:
                    failures.append(f"{label} 聊天唯一/位置回归：{st}")
                if st["chatRel"] > 700 or st["brandRel"] < st["chatRel"] or not st["brand"]:
                    failures.append(f"{label} 聊天未前移或品牌丢失：{st}")
                if "linear-gradient" not in st["smBg"] or st["chatBg"] == st["smBg"]:
                    failures.append(f"{label} 气质画像 primary 视觉被聊天抢走：{st['smBg']} / {st['chatBg']}")
                if st["ox"] > 0 or any(x["h"] < 43 or x["w"] < 44 for x in st["ids"]):
                    failures.append(f"{label} 溢出/触控回归：{st}")
                order = [v for _, v in st["order"]]
                if not all(order[i] < order[i + 1] for i in range(len(order) - 1)):
                    failures.append(f"{label} 阅读顺序回归：{st['order']}")

                # 聊天真能打开；关闭后再验专属画像和分享图链路。
                page.evaluate("document.querySelector('#thResult [data-chat-entry]').click()")
                page.wait_for_timeout(300)
                opened = page.evaluate(
                    "document.getElementById('recentSidebar')?.classList.contains('open')")
                print(label, "chat-open", opened)
                if not opened:
                    failures.append(label + " 聊天侧栏未打开")
                page.click("#recentClose")
                page.wait_for_timeout(180)
                if label == "mobile390":
                    page.click("#shareSoulmate")
                    page.wait_for_selector("#smCard .sm-card", timeout=5000)
                    sm_ok = page.evaluate(
                        "!!document.querySelector('#smCard .sm-card')?.checkVisibility()")
                    print(label, "soulmate-open", sm_ok)
                    if not sm_ok:
                        failures.append(label + " 气质画像未展开")
                    page.click("#shareTaohua")
                    page.wait_for_selector(".poster-modal-backdrop.open", timeout=15000)
                    poster_ok = page.evaluate(
                        "!!document.querySelector('.poster-modal-backdrop.open .poster-modal-img')")
                    page.keyboard.press("Escape")
                    print(label, "poster-open", poster_ok)
                    if not poster_ok:
                        failures.append(label + " 分享海报未打开")
                if errors:
                    failures.append(label + " JS错误：" + " | ".join(errors[:2]))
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
        print("probe_round218_taohua_chat_action FAIL")
        for f in failures:
            print(" -", f)
        return 1
    print("probe_round218_taohua_chat_action PASS chat action forward + soulmate/share/brand")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
