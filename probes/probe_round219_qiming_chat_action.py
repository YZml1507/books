#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""probe_round219_qiming_chat_action.py — 第219轮起名聊天主行动回归。

判据：
1. 起名结果动作排为「聊聊这件事 / 分享图」；聊天唯一且带
   data-chat-entry，不再由通用逻辑落到页尾。
2. 页内 AI 点评不使用聊天胶囊外观，禁用态/典故先读/分享海报链路不回退。
3. 390/320 深色无横向溢出，触控目标 ≥44px；深色下聊天仍是主行动视觉。
退出码：0 全绿；1 有回归；2 环境不可用。
"""
from __future__ import annotations

import json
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

SEED = """localStorage.clear();localStorage.setItem('xmguest','1');
localStorage.setItem('welcomed','1');
"""

MEASURE = r"""() => {
 const root=document.querySelector('#qmResult .card');
 const q=s=>root.querySelector(s),qa=s=>[...root.querySelectorAll(s)];
 const Y=e=>e?Math.round(e.getBoundingClientRect().top+scrollY):null;
 const H=e=>e?Math.round(e.getBoundingClientRect().height):null;
 const ry=Y(root);
 return {
  ox:document.documentElement.scrollWidth-document.documentElement.clientWidth,
  resultH:H(root),actionRel:Y(q('.qm-result-actions'))-ry,
  chatRel:Y(q('.qm-result-actions [data-chat-entry]'))-ry,
  chatCount:qa('[data-chat-entry]').length,
  strayBottomChat:qa(':scope > [data-chat-entry]').length,
  brand:!!q('.card-brand')?.checkVisibility(),brandRel:Y(q('.card-brand'))-ry,
  reviewRel:Y(q('#nameReviewBtn'))-ry,reviewCls:q('#nameReviewBtn')?.className,
  reviewDisabled:!!q('#nameReviewBtn')?.disabled,
  reviewBorder:getComputedStyle(q('#nameReviewBtn')).borderTopStyle,
  reviewBg:getComputedStyle(q('#nameReviewBtn')).backgroundImage,
  chatBg:getComputedStyle(q('.qm-result-actions [data-chat-entry]')).backgroundImage,
  buttons:qa('.qm-result-actions button').map(x=>{
    const r=x.getBoundingClientRect();
    return {id:x.id||'chat',y:Y(x)-ry,h:Math.round(r.height),w:Math.round(r.width),text:x.innerText};
  }),
  order:['.qm-style-row','.qm-names-grid','.qm-more-names','.qm-basis','.qm-result-actions','#nameReviewBtn','.cross-ref','.card-brand']
    .map(s=>[s,Y(q(s))-ry])
 };
}"""


def wait_js(page, fn: str, timeout=10000) -> bool:
    end = time.time() + timeout / 1000
    while time.time() < end:
        try:
            if page.evaluate(fn):
                return True
        except Exception:
            pass
        time.sleep(0.15)
    return False


def install_routes(page) -> None:
    # 本地确定性环境没有真 LLM；只给初始结果补一个假任务号，让按钮处于
    # 可点击态。点评 POST 本身仍走真实降级路径，必须渲染「典故先读」。
    def qiming(route):
        response = route.fetch()
        try:
            data = response.json()
        except Exception:
            route.fulfill(response=response)
            return
        data["ai_task_id"] = "r219fake"
        route.fulfill(response=response, json=data)

    def ai_fake(route):
        route.fulfill(
            status=200, content_type="application/json",
            body=json.dumps({"status": "failed"}, ensure_ascii=False))

    page.route("**/api/qiming", qiming)
    page.route("**/api/ai/r219fake", ai_fake)


def submit(page, base: str) -> None:
    page.goto(base + "/?view=qiming", wait_until="domcontentloaded")
    page.wait_for_timeout(600)
    page.fill("#qm_surname", "林")
    page.fill("#qm_year", "1995")
    page.fill("#qm_month", "5")
    page.fill("#qm_day", "20")
    page.select_option("#qm_gender", "女")
    page.click("#qmSubmit")
    page.wait_for_selector("#qmResult .qm-names-grid", timeout=12000)
    page.wait_for_timeout(500)


def main() -> int:
    try:
        from playwright.sync_api import sync_playwright
    except ImportError:
        print("probe_round219_qiming_chat_action SKIP-ENV: playwright 未安装")
        return 2
    try:
        srv, base = start_server()
    except Exception as exc:
        print("probe_round219_qiming_chat_action SKIP-ENV:", exc)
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
                install_routes(page)
                errors: list[str] = []
                page.on("pageerror", lambda e: errors.append(str(e)))
                submit(page, base)
                st = page.evaluate(MEASURE)
                print(label, json.dumps(st, ensure_ascii=False))
                ids = [x["id"] for x in st["buttons"]]
                if ids != ["chat", "shareQiming"]:
                    failures.append(f"{label} 动作顺序回归：{ids}")
                if st["chatCount"] != 1 or st["strayBottomChat"] != 0 or st["chatRel"] != st["actionRel"]:
                    failures.append(f"{label} 聊天唯一/位置回归：{st}")
                if st["chatRel"] > 1500 or not st["brand"] or st["brandRel"] < st["chatRel"]:
                    failures.append(f"{label} 聊天未前移或品牌丢失：{st}")
                if "linear-gradient" not in st["chatBg"]:
                    failures.append(f"{label} 聊天主行动视觉回归：{st['chatBg']}")
                if "chat-entry" in st["reviewCls"] or st["reviewBorder"] != "dashed" or st["reviewBg"] != "none":
                    failures.append(f"{label} AI点评仍伪装成聊天按钮：{st}")
                if st["ox"] > 0 or any(x["h"] < 43 or x["w"] < 44 for x in st["buttons"]):
                    failures.append(f"{label} 溢出/触控回归：{st}")
                order = [v for _, v in st["order"]]
                if not all(order[i] < order[i + 1] for i in range(len(order) - 1)):
                    failures.append(f"{label} 阅读顺序回归：{st['order']}")

                page.evaluate("document.querySelector('#qmResult [data-chat-entry]').click()")
                page.wait_for_timeout(280)
                opened = page.evaluate(
                    "document.getElementById('recentSidebar')?.classList.contains('open')")
                print(label, "chat-open", opened)
                if not opened:
                    failures.append(label + " 聊天侧栏未打开")
                page.click("#recentClose")
                page.wait_for_timeout(160)

                if label == "mobile390":
                    if st["reviewDisabled"]:
                        failures.append(label + " 注入任务号后点评仍禁用")
                    else:
                        page.click("#nameReviewBtn")
                        ok = wait_js(
                            page,
                            "()=>!document.querySelector('#nameReviewOut')?.hidden && "
                            "(document.querySelector('#nameReviewOut')?.innerText||'').includes('典故先读')",
                            6000)
                        print(label, "review-open", ok)
                        if not ok:
                            failures.append(label + " 点评 deterministic 典故卡未打开")
                    page.click("#shareQiming")
                    poster = wait_js(
                        page,
                        "()=>!!document.querySelector('.poster-modal-backdrop.open .poster-modal-img')",
                        12000)
                    print(label, "poster-open", poster)
                    if not poster:
                        failures.append(label + " 分享海报未打开")
                    page.keyboard.press("Escape")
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
        print("probe_round219_qiming_chat_action FAIL")
        for f in failures:
            print(" -", f)
        return 1
    print("probe_round219_qiming_chat_action PASS chat action forward + review/share/brand separation")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
