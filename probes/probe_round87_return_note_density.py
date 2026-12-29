#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""R87 移动久归问候上下文回归。

判据：
1. ≥3 天回访时，≥561px 仍显示原桌面 returnBanner；≤560px 不再让全宽横幅占位。
2. 移动端问候转为「今天想看点什么」标题行右端的被动小注，不撑高标题行、无按钮、无横向溢出。
3. 320×568 首屏回到 Round86 密度：第一功能行约 y262，第四行完整，第五行有续滚线索。
4. usage:last 不足 3 天或当日已关闭时不出现；桌面 CTA 仍收起并打开聊天。
"""
import datetime as dt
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

TODAY = dt.date.today().isoformat()
OLD_DAY = (dt.date.today() - dt.timedelta(days=4)).isoformat()
VPS = (
    ("desktop1280", {"width": 1280, "height": 800}, ""),
    ("boundary561", {"width": 561, "height": 700}, ""),
    ("mobile560", {"width": 560, "height": 700}, ""),
    ("mobile390", {"width": 390, "height": 844}, ""),
    ("narrow320", {"width": 320, "height": 568}, ""),
    ("narrow280", {"width": 280, "height": 568}, ""),
    ("mobile390-dark", {"width": 390, "height": 844}, "dark"),
)


def seed(old=True, dismissed=False, theme=""):
    lines = [
        "localStorage.setItem('xmguest','1');",
        "localStorage.setItem('welcomed','1');",
        "localStorage.setItem('birthdayGifted','1');",
        "localStorage.setItem('me',JSON.stringify({y:1995,m:5,d:20,h:9,g:'女',n:'阿雪'}));",
        "localStorage.setItem('usage:last','" + (OLD_DAY if old else TODAY) + "');",
    ]
    if dismissed:
        lines.append("localStorage.setItem('returnBannerDismissed','" + TODAY + "');")
    if theme:
        lines.append("localStorage.setItem('uiTheme','%s');" % theme)
    return "\n".join(lines)


def main() -> int:
    try:
        from playwright.sync_api import sync_playwright
    except ImportError:
        print("probe_round87_return_note_density SKIP-ENV: playwright 未安装")
        return 2
    app_port = next((p for p in range(9436, 9475) if free_port(p)), None)
    if app_port is None:
        print("probe_round87_return_note_density SKIP-ENV: 无空闲端口")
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
            print("probe_round87_return_note_density SKIP-ENV: 服务未就绪")
            return 2
        base = f"http://127.0.0.1:{app_port}"

        audit = r"""() => {
          const q=s=>document.querySelector(s);
          const R=e=>{if(!e)return null;const r=e.getBoundingClientRect();return {x:r.x,y:r.y,b:r.bottom,r:r.right,h:r.height,w:r.width,vis:e.checkVisibility(),hidden:e.hidden};};
          return {
            ox:document.documentElement.scrollWidth-document.documentElement.clientWidth,
            banner:R(q('#returnBanner')), note:R(q('#iaReturnNote')),
            noteText:q('#iaReturnNote')?.innerText||'', noteButtons:q('#iaReturnNote')?.querySelectorAll('button').length||0,
            label:R(q('.ia-group[data-group="ask"]>.ia-label')),
            renge:R(q('.func-card[data-view="renge"]')), huangli:R(q('.func-card[data-view="huangli"]')), chat:R(q('.func-card[data-view="chat"]')), nav:R(q('#bottomNav')),
            returnChat:R(q('#returnChat')), returnDismiss:R(q('#returnDismiss')),
            theme:document.documentElement.dataset.theme||''
          };
        }"""

        with sync_playwright() as pw:
            browser = pw.chromium.launch()
            for label, vp, theme in VPS:
                ctx = browser.new_context(viewport=vp, service_workers="block")
                ctx.add_init_script(seed(old=True, theme=theme))
                page = ctx.new_page()
                errors: list[str] = []
                page.on("pageerror", lambda e: errors.append(str(e)))
                page.goto(base + "/", wait_until="domcontentloaded")
                page.wait_for_timeout(1400)
                d = page.evaluate(audit)
                mobile = vp["width"] <= 560
                if d["ox"] > 0:
                    failures.append(f"{label} 横向溢出 {d['ox']}")
                if mobile:
                    if d["banner"]["vis"]:
                        failures.append(f"{label} 移动端全宽久归横幅仍占位：{d['banner']}")
                    if not d["note"]["vis"] or "小满一直在" not in d["noteText"]:
                        failures.append(f"{label} 移动久归小注未出现：{d['note']} {d['noteText']}")
                    if d["noteButtons"]:
                        failures.append(f"{label} 移动小注误带按钮：{d['noteButtons']}")
                    if d["label"]["h"] > 24 or d["note"]["h"] > 20:
                        failures.append(f"{label} 小注撑高标题行：label={d['label']} note={d['note']}")
                    if d["note"]["r"] > d["label"]["r"] + 1:
                        failures.append(f"{label} 小注溢出标题行：label={d['label']} note={d['note']}")
                    if vp["width"] in (320, 390):
                        if d["renge"]["y"] > 264 or d["huangli"]["b"] >= d["nav"]["y"]:
                            failures.append(f"{label} 首屏功能密度未恢复：renge={d['renge']} huangli={d['huangli']} nav={d['nav']}")
                    if vp["width"] == 320 and d["nav"]["y"] - d["chat"]["y"] < 8:
                        failures.append(f"{label} 第五入口续滚线索不足：chat={d['chat']} nav={d['nav']}")
                else:
                    if not d["banner"]["vis"]:
                        failures.append(f"{label} 桌面久归横幅未出现：{d['banner']}")
                    if d["note"]["vis"]:
                        failures.append(f"{label} 桌面误显移动小注：{d['note']}")
                    for key in ("returnChat", "returnDismiss"):
                        if d[key]["w"] < 44 or d[key]["h"] < 44:
                            failures.append(f"{label} 桌面横幅按钮触控回归：{key}={d[key]}")
                if errors:
                    failures.append(f"{label} 页面 JS 错误：" + " | ".join(errors[:3]))
                # 桌面 CTA 仍是承接动作：收起横幅/小注、写当天 dismissal 并开聊天。
                if label == "desktop1280":
                    page.click("#returnChat")
                    page.wait_for_timeout(250)
                    cta = page.evaluate(r"""() => ({
                      bannerHidden:document.getElementById('returnBanner').hidden,
                      noteHidden:document.getElementById('iaReturnNote').hidden,
                      dismissed:localStorage.getItem('returnBannerDismissed'),
                      chatOpen:!!document.querySelector('#recentSidebar.open')
                    })""")
                    if not cta["bannerHidden"] or not cta["noteHidden"] or cta["dismissed"] != TODAY or not cta["chatOpen"]:
                        failures.append(f"desktop CTA 承接收起回归：{cta}")
                ctx.close()

            # 负例：不足 3 天 / 当日已关闭，两种承载都不出现。
            for name, init in (
                ("recent-visit", seed(old=False)),
                ("dismissed", seed(old=True, dismissed=True)),
            ):
                ctx = browser.new_context(viewport={"width": 390, "height": 844}, service_workers="block")
                ctx.add_init_script(init)
                page = ctx.new_page()
                errors = []
                page.on("pageerror", lambda e: errors.append(str(e)))
                page.goto(base + "/", wait_until="domcontentloaded")
                page.wait_for_timeout(1000)
                d = page.evaluate(audit)
                if d["banner"]["vis"] or d["note"]["vis"]:
                    failures.append(f"{name} 负例仍显示久归问候：banner={d['banner']} note={d['note']}")
                if errors:
                    failures.append(f"{name} 页面 JS 错误：" + " | ".join(errors[:3]))
                ctx.close()
            browser.close()
    finally:
        srv.terminate()
        try:
            srv.wait(timeout=5)
        except subprocess.TimeoutExpired:
            srv.kill()

    if failures:
        print("probe_round87_return_note_density FAIL")
        for f in failures:
            print(" -", f)
        return 1
    print("probe_round87_return_note_density PASS desktop/boundary/mobile/narrow/extra-narrow/dark/trigger-negative")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
