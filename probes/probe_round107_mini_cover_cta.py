#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""R107 二访 mini 礼物缎带 CTA 回归。

判据：
1. 二访且档案完整时 mini 缎带仍有实体「拆开」视觉 CTA、动作型 aria-label；
   R172 起键盘语义落在内部真实拆开按钮上，整条目标高≥44px。
2. 280/320/390/桌面/深色/reduced-motion 下 CTA 在缎带内不溢出、不压文案；
   整卡封套不误显这个额外 CTA。
3. 点击/Enter 仍按原路径拆封，mini-compact 解除，四签仪式重新可见。
"""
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

VPS = (
    ("narrow280", {"width": 280, "height": 568}, "", "no-preference"),
    ("narrow320", {"width": 320, "height": 568}, "", "no-preference"),
    ("mobile390", {"width": 390, "height": 844}, "", "no-preference"),
    ("desktop1280", {"width": 1280, "height": 800}, "", "no-preference"),
    ("dark390", {"width": 390, "height": 844}, "dark", "no-preference"),
    ("reduced390", {"width": 390, "height": 844}, "", "reduce"),
)

SEED_MINI = (
    "localStorage.setItem('xmguest','1');"
    "localStorage.setItem('welcomed','1');"
    "localStorage.setItem('me',JSON.stringify({y:1990,m:5,d:15,h:10,g:'f'}));"
    "localStorage.setItem('visits','2026-12-29');"
)
SEED_FIRST = "localStorage.setItem('xmguest','1');localStorage.setItem('welcomed','1');"


def seed(theme="", extra=""):
    js = extra
    if theme:
        js += "localStorage.setItem('uiTheme','%s');" % theme
    return js


def main() -> int:
    try:
        from playwright.sync_api import sync_playwright
    except ImportError:
        print("probe_round107_mini_cover_cta SKIP-ENV: playwright 未安装")
        return 2
    app_port = next((p for p in range(9860, 9895) if free_port(p)), None)
    if app_port is None:
        print("probe_round107_mini_cover_cta SKIP-ENV: 无空闲端口")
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
            print("probe_round107_mini_cover_cta SKIP-ENV: 服务未就绪")
            return 2
        base = f"http://127.0.0.1:{app_port}"

        audit_js = r"""() => {
          const q=s=>document.querySelector(s);
          const R=e=>{const r=e.getBoundingClientRect();return{x:+r.x.toFixed(1),y:+r.y.toFixed(1),r:+r.right.toFixed(1),b:+r.bottom.toFixed(1),h:+r.height.toFixed(1),w:+r.width.toFixed(1)}};
          const cov=q('.daily-cover'),cta=q('.daily-cover-cta'),txt=q('.daily-cover-txt'),card=q('.daily-card');
          const cs=cta?getComputedStyle(cta):null;
          return {
            ox:document.documentElement.scrollWidth-document.documentElement.clientWidth,
            cover:cov?{...R(cov),cls:cov.className,role:cov.getAttribute('role'),tab:cov.getAttribute('tabindex'),aria:cov.getAttribute('aria-label')||'',vis:cov.checkVisibility()}:null,
            cardCls:card?card.className:'',
            txt:txt?{...R(txt),text:txt.innerText}:null,
            cta:cta?{...R(cta),text:cta.innerText,vis:cta.checkVisibility(),display:cs.display,bg:cs.backgroundImage,color:cs.color,br:cs.borderRadius}:null,
            checkin:q('#dailyCheckin')?.checkVisibility()||false
          };
        }"""

        with sync_playwright() as pw:
            browser = pw.chromium.launch()
            for label, vp, theme, motion in VPS:
                ctx = browser.new_context(
                    viewport=vp, service_workers="block", reduced_motion=motion)
                ctx.add_init_script(seed(theme, SEED_MINI))
                page = ctx.new_page()
                errors: list[str] = []
                page.on("pageerror", lambda e: errors.append(str(e)))
                page.goto(base + "/", wait_until="domcontentloaded")
                page.wait_for_selector(".daily-cover.mini", timeout=10000)
                d = page.evaluate(audit_js)
                print(label, json.dumps(d, ensure_ascii=False))
                cov, cta, txt = d["cover"], d["cta"], d["txt"]
                if d["ox"] > 0:
                    failures.append(f"{label} 横向溢出 {d['ox']}")
                if not cov or not cov["vis"] or "mini" not in cov["cls"]:
                    failures.append(f"{label} mini 缎带缺失：{cov}")
                    continue
                if cov["role"] != "group" or cov["tab"] is not None or \
                        not cov["aria"].startswith("拆开今日礼物"):
                    failures.append(f"{label} 动作语义缺失：{cov}")
                if cov["h"] < 44:
                    failures.append(f"{label} 缎带目标高不足44：{cov['h']}")
                if not cta or not cta["vis"] or "拆开" not in cta["text"]:
                    failures.append(f"{label} 实体拆开CTA不可见：{cta}")
                else:
                    if "linear-gradient" not in cta["bg"]:
                        failures.append(f"{label} CTA不是实体按钮形：{cta}")
                    if cta["r"] > cov["r"] + 0.5 or cta["x"] < cov["x"] - 0.5:
                        failures.append(f"{label} CTA溢出缎带：cta={cta} cover={cov}")
                    if txt and cta["x"] < txt["r"] - 0.5 and cta["y"] < txt["b"] and cta["b"] > txt["y"]:
                        failures.append(f"{label} CTA压住承接文案：cta={cta} txt={txt}")
                if not txt or not txt["text"] or txt["h"] <= 0:
                    failures.append(f"{label} 内部真实拆开按钮不可见：{txt}")
                if errors:
                    failures.append(f"{label} JS错误：{errors[:2]}")

                # 鼠标/触控路径：点击后封面移除、紧凑态解除、四签仪式回来。
                page.locator(".daily-cover.mini").click()
                page.wait_for_timeout(900)
                after = page.evaluate(audit_js)
                print(label + "-after", json.dumps(after, ensure_ascii=False))
                if after["cover"] or "mini-compact" in after["cardCls"] or not after["checkin"]:
                    failures.append(f"{label} 点击拆封链断裂：{after}")
                ctx.close()

                # 键盘路径单独开干净上下文，Enter 也必须拆封。
                ctx2 = browser.new_context(
                    viewport=vp, service_workers="block", reduced_motion=motion)
                ctx2.add_init_script(seed(theme, SEED_MINI))
                p2 = ctx2.new_page()
                p2.goto(base + "/", wait_until="domcontentloaded")
                p2.wait_for_selector(".daily-cover.mini", timeout=10000)
                p2.locator("#dailyGenericReveal").focus()
                p2.keyboard.press("Enter")
                p2.wait_for_timeout(900)
                kb = p2.evaluate(audit_js)
                if kb["cover"] or "mini-compact" in kb["cardCls"] or not kb["checkin"]:
                    failures.append(f"{label} Enter拆封链断裂：{kb}")
                ctx2.close()

            # 首访/未建档仍是整卡封套；额外CTA不能在 already-CTA 的封套里重复显形。
            ctx = browser.new_context(viewport={"width": 390, "height": 844}, service_workers="block")
            ctx.add_init_script(seed("", SEED_FIRST))
            page = ctx.new_page()
            page.goto(base + "/", wait_until="domcontentloaded")
            page.wait_for_selector(".daily-cover:not(.mini)", timeout=10000)
            first = page.evaluate(audit_js)
            print("first-run", json.dumps(first, ensure_ascii=False))
            if not first["cta"] or first["cta"]["display"] != "none":
                failures.append(f"首访整卡封套误显额外CTA：{first['cta']}")
            ctx.close()
            browser.close()

        if failures:
            print("probe_round107_mini_cover_cta FAIL")
            for f in failures:
                print(" -", f)
            return 1
        print("probe_round107_mini_cover_cta PASS")
        return 0
    finally:
        srv.terminate()
        try:
            srv.wait(timeout=6)
        except subprocess.TimeoutExpired:
            srv.kill()


if __name__ == "__main__":
    raise SystemExit(main())
