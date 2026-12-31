#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""R108 每日抽签闭环回归。

判据：
1. mini 缎带拆开后，若第一张扣牌被底部导航/视口挡住，只做最小滚动补偿；
   已可见时不再额外滚动，首访整卡封套不走这条引导。
2. 抽中后身份奖励 `.ck-identity` 必须在 `#checkinFx` 内联出现，不再以
   全局 toast 叠住牌面；被动 info/ok toast 在抽签动作开始时让位。
3. 280/320/390/桌面/深色/reduced-motion 下无横向溢出，键盘 Enter 同样生效。
"""
import asyncio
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

SEED_MINI = (
    "localStorage.setItem('xmguest','1');"
    "localStorage.setItem('welcomed','1');"
    "localStorage.setItem('me',JSON.stringify({y:1990,m:5,d:15,h:10,g:'f'}));"
    "localStorage.setItem('visits','2026-12-29');"
)
SEED_FIRST_COMPLETE = (
    "localStorage.setItem('xmguest','1');"
    "localStorage.setItem('welcomed','1');"
    "localStorage.setItem('me',JSON.stringify({y:1990,m:5,d:15,h:10,g:'f'}));"
)

VPS = [
    # label, viewport, theme, motion, expect nudge
    ("narrow280", {"width": 280, "height": 568}, "", "no-preference", True),
    ("narrow320", {"width": 320, "height": 568}, "", "no-preference", True),
    ("short390", {"width": 390, "height": 700}, "", "no-preference", True),
    ("tall390", {"width": 390, "height": 844}, "", "no-preference", False),
    ("desktop1280", {"width": 1280, "height": 800}, "", "no-preference", False),
    ("dark390", {"width": 390, "height": 844}, "dark", "no-preference", False),
    ("reduced390short", {"width": 390, "height": 700}, "", "reduce", True),
]

AUDIT = r"""() => {
  const q=s=>document.querySelector(s);
  const R=e=>{const r=e.getBoundingClientRect();return{x:+r.x.toFixed(1),y:+r.y.toFixed(1),r:+r.right.toFixed(1),b:+r.bottom.toFixed(1),h:+r.height.toFixed(1),w:+r.width.toFixed(1)}};
  const nav=q('.bottom-nav'), first=q('.checkin-opt'), qq=q('#checkinQ'), fx=q('#checkinFx'), id=q('.ck-identity');
  const navOn=nav&&getComputedStyle(nav).display!=='none';
  return {
    ox:document.documentElement.scrollWidth-document.documentElement.clientWidth,
    scrollY:+window.scrollY.toFixed(1), innerH:window.innerHeight,
    navTop:navOn?+nav.getBoundingClientRect().top.toFixed(1):null,
    navDisplay:nav?getComputedStyle(nav).display:'missing',
    q:qq?R(qq):null, first:first?{...R(first),vis:first.checkVisibility(),disabled:first.disabled}:null,
    fx:fx?{...R(fx),text:fx.innerText,vis:fx.checkVisibility()}:null,
    identity:id?{...R(id),text:id.innerText,vis:id.checkVisibility()}:null,
    sb:(window.__sb||[]).filter(x=>x&&typeof x.top==='number'),
    toasts:[...document.querySelectorAll('.toast-item')].map(t=>({text:t.innerText,y:+t.getBoundingClientRect().y.toFixed(1),cls:t.className}))
  };
}"""

INSTRUMENT = (
    "window.__sb=[];"
    "window.__oldScrollBy=window.scrollBy.bind(window);"
    "window.scrollBy=function(o){"
    "if(o&&typeof o.top==='number')window.__sb.push(o);"
    "return window.__oldScrollBy(o);};"
)


def seed(theme="", extra=""):
    js = extra
    if theme:
        js += "localStorage.setItem('uiTheme','%s');" % theme
    return js


def visible_above_bottom_nav(d):
    first = d.get("first")
    if not first or not first.get("vis"):
        return False
    limit = d.get("navTop") if d.get("navTop") is not None else d.get("innerH")
    return first["b"] <= limit - 4 and first["y"] >= 0


async def delayed_daily_case(base, failures):
    """生产慢网竞态：用户已拆开但 /api/daily 尚未返回。

    补偿必须等日卡落定后再量；峰日轻提示不得在用户拆开后异步压回牌面。
    """
    from playwright.async_api import async_playwright
    async with async_playwright() as pw:
        browser = await pw.chromium.launch()
        ctx = await browser.new_context(
            viewport={"width": 390, "height": 700}, service_workers="block",
            timezone_id="Asia/Shanghai", locale="zh-CN")
        await ctx.add_init_script(seed("", SEED_MINI))
        page = await ctx.new_page()
        errors = []
        page.on("pageerror", lambda e: errors.append(str(e)))

        async def delay_daily(route):
            if route.request.method == "POST":
                await asyncio.sleep(2.0)
            await route.continue_()

        await page.route("**/api/daily*", delay_daily)
        await page.goto(base + "/", wait_until="domcontentloaded")
        await page.wait_for_selector(".daily-cover.mini", timeout=10000)
        await page.wait_for_function("!!window.__dailyCoverCleanup", timeout=10000)
        pending = await page.evaluate(
            "({done:window.__dailyLoadDone,hasp:!!window.__dailyLoadPromise})")
        await page.evaluate(INSTRUMENT)
        await page.evaluate("document.querySelector('.daily-cover.mini').click()")
        await page.wait_for_timeout(3300)
        d = await page.evaluate(AUDIT)
        print("delayed-daily", json.dumps(d, ensure_ascii=False), json.dumps(pending))
        if errors:
            failures.append(f"delayed-daily JS错误：{errors[:2]}")
        if not pending.get("hasp") or pending.get("done") is not False:
            failures.append(f"delayed-daily 未覆盖慢网竞态：{pending}")
        if not visible_above_bottom_nav(d):
            failures.append(f"delayed-daily 日卡落定后扣牌仍未露出：{d['first']} nav={d['navTop']}")
        if not d["sb"]:
            failures.append(f"delayed-daily 日卡落定后缺少补偿：{d['sb']}")
        passive = [t for t in d["toasts"]
                   if "toast-info" in t["cls"] or "toast-ok" in t["cls"]]
        if passive:
            failures.append(f"delayed-daily 拆开后异步被动toast压回：{passive}")
        await ctx.close()
        await browser.close()


def main() -> int:
    try:
        from playwright.sync_api import sync_playwright
    except ImportError:
        print("probe_round108_checkin_reward_loop SKIP-ENV: playwright 未安装")
        return 2
    app_port = next((p for p in range(9860, 9895) if free_port(p)), None)
    if app_port is None:
        print("probe_round108_checkin_reward_loop SKIP-ENV: 无空闲端口")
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
            print("probe_round108_checkin_reward_loop SKIP-ENV: 服务未就绪")
            return 2
        base = f"http://127.0.0.1:{app_port}"

        with sync_playwright() as pw:
            browser = pw.chromium.launch()
            for label, vp, theme, motion, expect_nudge in VPS:
                ctx = browser.new_context(
                    viewport=vp, service_workers="block", reduced_motion=motion,
                    timezone_id="Asia/Shanghai", locale="zh-CN")
                ctx.add_init_script(seed(theme, SEED_MINI))
                page = ctx.new_page()
                errors: list[str] = []
                page.on("pageerror", lambda e: errors.append(str(e)))
                page.goto(base + "/", wait_until="domcontentloaded")
                page.wait_for_selector(".daily-cover.mini", timeout=10000)
                page.wait_for_function("!!window.__dailyCoverCleanup", timeout=10000)
                page.evaluate(INSTRUMENT)
                page.evaluate("document.querySelector('.daily-cover.mini').click()")
                page.wait_for_timeout(2100 if motion != "reduce" else 1100)
                d = page.evaluate(AUDIT)
                print(label, json.dumps(d, ensure_ascii=False))
                if errors:
                    failures.append(f"{label} JS错误：{errors[:2]}")
                if d["ox"] > 0:
                    failures.append(f"{label} 横向溢出 {d['ox']}")
                passive_open = [t for t in d["toasts"]
                                if "toast-info" in t["cls"] or "toast-ok" in t["cls"]]
                if passive_open:
                    failures.append(f"{label} 拆开后被动toast仍压仪式：{passive_open}")
                if not visible_above_bottom_nav(d):
                    failures.append(f"{label} 第一张扣牌未完整露出：{d['first']} nav={d['navTop']}")
                had_nudge = len(d["sb"]) > 0
                if expect_nudge and not had_nudge:
                    failures.append(f"{label} 遮挡时未做滚动补偿：{d}")
                if not expect_nudge and had_nudge:
                    failures.append(f"{label} 已可见仍额外滚动：{d['sb']}")
                if expect_nudge and had_nudge:
                    beh = d["sb"][0].get("behavior")
                    want = "auto" if motion == "reduce" else "smooth"
                    if beh != want:
                        failures.append(f"{label} 滚动行为应为{want}，实为{beh}")

                if label == "narrow320":
                    # 制造一个被动 info toast：抽签动作开始后它必须让位；
                    # 身份奖励必须留在卡内，不再变成第二条全局 toast。
                    page.evaluate("showToast('被动测试提示','info')")
                    page.wait_for_timeout(80)
                    page.evaluate("document.querySelector('.checkin-opt.ck-back').click()")
                    page.wait_for_timeout(2600)
                    after = page.evaluate(AUDIT)
                    print(label + "-picked", json.dumps(after, ensure_ascii=False))
                    ident = after.get("identity")
                    fx = after.get("fx")
                    ident_text = (ident or {}).get("text", "").strip()
                    if not ident or not ident.get("vis") or not ident_text:
                        failures.append(f"{label} 身份奖励未inline：{ident}")
                    if not fx or not ident_text or ident_text not in fx.get("text", ""):
                        failures.append(f"{label} 身份奖励不在checkinFx内：{fx}")
                    limit = after["navTop"] if after["navTop"] is not None else after["innerH"]
                    if not fx or not fx.get("vis") or fx["b"] > limit - 4:
                        failures.append(f"{label} 抽中反馈仍被导航/视口遮住：fx={fx} limit={limit}")
                    if len(after["sb"]) < 2:
                        failures.append(f"{label} 抽中后未做反馈可见性补偿：{after['sb']}")
                    toast_txt = "\n".join(t["text"] for t in after["toasts"])
                    if "被动测试提示" in toast_txt or (ident_text and ident_text in toast_txt):
                        failures.append(f"{label} 被动/身份提示仍占toast：{after['toasts']}")
                    page.reload(wait_until="domcontentloaded")
                    page.wait_for_selector(".ck-identity", timeout=10000)
                    persisted = page.evaluate(AUDIT)
                    if not persisted.get("identity") or not persisted["identity"].get("vis"):
                        failures.append(f"{label} 刷新后inline身份奖励丢失：{persisted.get('identity')}")

                    # 键盘 Enter 拆封也走同一可见性补偿。
                    ctx2 = browser.new_context(
                        viewport=vp, service_workers="block", reduced_motion=motion,
                        timezone_id="Asia/Shanghai", locale="zh-CN")
                    ctx2.add_init_script(seed(theme, SEED_MINI))
                    p2 = ctx2.new_page()
                    p2.goto(base + "/", wait_until="domcontentloaded")
                    p2.wait_for_selector(".daily-cover.mini", timeout=10000)
                    p2.wait_for_function("!!window.__dailyCoverCleanup", timeout=10000)
                    p2.locator(".daily-cover.mini").focus()
                    p2.keyboard.press("Enter")
                    p2.wait_for_timeout(2100)
                    kb = p2.evaluate(AUDIT)
                    print(label + "-enter", json.dumps(kb, ensure_ascii=False))
                    if not visible_above_bottom_nav(kb):
                        failures.append(f"{label} Enter拆封后扣牌未露出：{kb['first']} nav={kb['navTop']}")
                    ctx2.close()
                ctx.close()

            # 首访整卡封套：即使档案完整也不走 mini 的滚动补偿。
            ctx = browser.new_context(
                viewport={"width": 320, "height": 568}, service_workers="block",
                timezone_id="Asia/Shanghai", locale="zh-CN")
            ctx.add_init_script(seed("", SEED_FIRST_COMPLETE))
            page = ctx.new_page()
            page.goto(base + "/", wait_until="domcontentloaded")
            page.wait_for_selector(".daily-cover:not(.mini)", timeout=10000)
            page.wait_for_function("!!window.__dailyCoverCleanup", timeout=10000)
            page.evaluate(INSTRUMENT)
            page.evaluate("document.querySelector('.daily-cover').click()")
            page.wait_for_timeout(1700)
            first = page.evaluate(AUDIT)
            print("first-run", json.dumps(first, ensure_ascii=False))
            if first["sb"]:
                failures.append(f"首访整卡封套误用mini滚动补偿：{first['sb']}")
            ctx.close()
            browser.close()

        try:
            asyncio.run(delayed_daily_case(base, failures))
        except Exception as e:
            failures.append(f"delayed-daily 慢网竞态探针异常：{e}")

        if failures:
            print("probe_round108_checkin_reward_loop FAIL")
            for f in failures:
                print(" -", f)
            return 1
        print("probe_round108_checkin_reward_loop PASS")
        return 0
    finally:
        srv.terminate()
        try:
            srv.wait(timeout=6)
        except subprocess.TimeoutExpired:
            srv.kill()


if __name__ == "__main__":
    raise SystemExit(main())
