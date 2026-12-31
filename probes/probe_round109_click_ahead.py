#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""R109 首屏 click-ahead / 交互就绪回归。

判据：
1. 老客/游客资格不等 app.js：HTML 解析到登录墙后即收墙，slow4G 回访
   可直接看到首页壳；未登录新客的登录墙仍保持。
2. app.js 绑定前点击首屏主动作（礼物封面、功能宫格、底部导航、登录墙
   关键按钮）会立刻得到 `.early-tap` 反馈并记录最后一次；脚本就绪后
   无需第二次点击即走原有处理器。
3. 已绑定后的正常点击不再进入队列；显式 view 深链不重放首屏壳误触点。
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
    "localStorage.clear();"
    "localStorage.setItem('xmguest','1');"
    "localStorage.setItem('welcomed','1');"
    "localStorage.setItem('me',JSON.stringify({y:1990,m:5,d:15,h:10,g:'f'}));"
    "localStorage.setItem('visits','2026-12-29');"
)
SEED_NEW = "localStorage.clear();"


async def poll_eval(page, expr, timeout_ms=5000):
    deadline = time.time() + timeout_ms / 1000
    while time.time() < deadline:
        if await page.evaluate(expr):
            return True
        await page.wait_for_timeout(80)
    return False


async def run_case(pw, base, name, seed, selector, url, checker, failures,
                   expect_kind=None, expect_key=None, pre_selector=None):
    browser = await pw.chromium.launch()
    ctx = await browser.new_context(
        viewport={"width": 390, "height": 700}, service_workers="block",
        timezone_id="Asia/Shanghai", locale="zh-CN")
    await ctx.add_init_script(seed)
    page = await ctx.new_page()
    errors = []
    page.on("pageerror", lambda e: errors.append(str(e)))

    async def delay_app(route):
        await asyncio.sleep(1.5)
        await route.continue_()

    await page.route("**/static/app.js*", delay_app)
    await page.goto(base + url, wait_until="commit")
    try:
        if pre_selector:
            await page.wait_for_selector(pre_selector, state="visible", timeout=8000)
            await page.locator(pre_selector).click()
            await page.wait_for_timeout(60)
        await page.wait_for_selector(selector, state="visible", timeout=8000)
    except Exception as exc:
        failures.append(f"{name} 首屏目标未按静态壳出现：{exc}")
        await browser.close()
        return
    pre = await page.evaluate(
        "({ready:document.readyState,"
        "coverReady:!!window.__dailyCoverReady,"
        "cardsReady:!!window.__funcCardsReady,"
        "navReady:!!window.__bottomNavReady,"
        "acctReady:!!window.__acctReady,"
        "wall:!!document.getElementById('authWall')&&"
        "!document.getElementById('authWall').hidden})")
    if pre["coverReady"] or pre["cardsReady"] or pre["navReady"] or pre["acctReady"]:
        failures.append(f"{name} 测试未覆盖绑定前窗口：{pre}")
        await browser.close()
        return

    await page.locator(selector).click()
    queued = await page.evaluate(
        "({q:window.__earlyTap||null,"
        "cls:document.querySelector('.early-tap')!=null,"
        "wall:!!document.getElementById('authWall')&&"
        "!document.getElementById('authWall').hidden})")

    if expect_kind is not None:
        await expect_queued(name, queued, expect_kind, expect_key, failures)
    if not await poll_eval(page, "!!window.__acctReady", 10000):
        failures.append(f"{name} app.js 未在延迟后完成初始化")
        await browser.close()
        return
    await page.wait_for_timeout(160)
    try:
        out = await checker(page)
    except Exception as exc:
        failures.append(f"{name} 结果检查异常：{exc}")
        await browser.close()
        return
    print(name, json.dumps({"pre": pre, "queued": queued, "out": out},
                           ensure_ascii=False))
    if errors:
        failures.append(f"{name} JS错误：{errors[:2]}")
    await ctx.close()
    await browser.close()


async def expect_queued(name, queued, kind, key, failures):
    q = queued.get("q") or {}
    if q.get("kind") != kind or q.get("key") != key or not q.get("ts"):
        failures.append(f"{name} 未记录 click-ahead：{queued}")
    if not queued.get("cls"):
        failures.append(f"{name} 缺少 .early-tap 即时反馈：{queued}")


async def browser_checks(base, failures):
    from playwright.async_api import async_playwright
    async with async_playwright() as pw:
        async def cover_check(page):
            ok = await poll_eval(page, "!document.getElementById('dailyCover')")
            out = await page.evaluate(
                "({gone:!document.getElementById('dailyCover'),"
                "revealed:(()=>{for(let i=0;i<localStorage.length;i++){"
                "const k=localStorage.key(i);if(k&&k.indexOf('dailyRevealed:')===0)return true;"
                "}return false})(),"
                "checkin:!!document.querySelector('.checkin-opt')})")
            out["poll"] = ok
            return out

        name = "cover-mini"
        browser = await pw.chromium.launch()
        ctx = await browser.new_context(
            viewport={"width": 390, "height": 700}, service_workers="block",
            timezone_id="Asia/Shanghai", locale="zh-CN")
        await ctx.add_init_script(SEED_MINI)
        page = await ctx.new_page()
        errors = []
        page.on("pageerror", lambda e: errors.append(str(e)))

        async def delay_app(route):
            await asyncio.sleep(1.5)
            await route.continue_()

        await page.route("**/static/app.js*", delay_app)
        await page.goto(base + "/", wait_until="commit")
        await page.wait_for_selector("#dailyCover", state="visible", timeout=8000)
        pre = await page.evaluate(
            "({coverReady:!!window.__dailyCoverReady,"
            "cardsReady:!!window.__funcCardsReady,"
            "acctReady:!!window.__acctReady,"
            "wall:!!document.getElementById('authWall')&&"
            "!document.getElementById('authWall').hidden})")
        await page.locator("#dailyCover").click()
        queued = await page.evaluate(
            "({q:window.__earlyTap||null,"
            "cls:document.querySelector('.early-tap')!=null})")
        if not await poll_eval(page, "!!window.__acctReady", 10000):
            failures.append("cover-mini app.js 未完成初始化")
        out = await cover_check(page)
        print(name, json.dumps({"pre": pre, "queued": queued, "out": out},
                               ensure_ascii=False))
        if pre["wall"]:
            failures.append(f"cover-mini 老客/游客墙未提前收起：{pre}")
        await expect_queued(name, queued, "cover", "cover", failures)
        if not (out.get("poll") and out.get("gone") and out.get("revealed") and out.get("checkin")):
            failures.append(f"cover-mini 重放后礼物未拆开：{out}")
        if errors:
            failures.append(f"cover-mini JS错误：{errors[:2]}")
        await ctx.close()
        await browser.close()

        async def tarot_check(page):
            ok = await poll_eval(page, "document.body.dataset.view==='tarot'")
            out = await page.evaluate(
                "({view:document.body.dataset.view,"
                "active:!!document.querySelector('#view-tarot.active'),"
                "early:window.__earlyTap||null})")
            out["poll"] = ok
            assert ok and out["view"] == "tarot" and out["active"] and not out["early"]
            return out

        await run_case(pw, base, "func-tarot", SEED_MINI,
                       '.func-card[data-view="tarot"]', "/", tarot_check, failures,
                       "view", "tarot")

        async def account_check(page):
            ok = await poll_eval(page, "document.body.dataset.view==='account'")
            out = await page.evaluate(
                "({view:document.body.dataset.view,"
                "active:!!document.querySelector('#view-account.active')})")
            out["poll"] = ok
            assert ok and out["view"] == "account" and out["active"]
            return out

        await run_case(pw, base, "bnav-account", SEED_MINI,
                       '.bottom-nav-btn[data-bnav="account"]', "/",
                       account_check, failures, "bnav", "account")

        async def guest_check(page):
            ok = await poll_eval(
                page, "document.getElementById('authWall').hidden===true")
            out = await page.evaluate(
                "({guest:localStorage.getItem('xmguest'),"
                "wallHidden:document.getElementById('authWall').hidden})")
            out["poll"] = ok
            assert ok and out["guest"] == "1" and out["wallHidden"]
            return out

        await run_case(pw, base, "new-guest", SEED_NEW, "#acctGuest", "/",
                       guest_check, failures, "auth", "acctGuest")

        async def reg_check(page):
            ok = await poll_eval(
                page, "!document.getElementById('acctBirthBox').hidden")
            out = await page.evaluate(
                "({birthHidden:document.getElementById('acctBirthBox').hidden,"
                "go:document.getElementById('acctGo').textContent})")
            out["poll"] = ok
            assert ok and not out["birthHidden"] and out["go"] == "注册"
            return out

        await run_case(pw, base, "new-register-tab", SEED_NEW, "#acctTabReg", "/",
                       reg_check, failures, "auth", "acctTabReg",
                       pre_selector="#acctEntry summary")

        async def go_check(page):
            ok = await poll_eval(
                page, "document.body.innerText.includes('先给自己起个名')")
            out = await page.evaluate(
                "({toast:document.body.innerText.includes('先给自己起个名')})")
            out["poll"] = ok
            assert ok and out["toast"]
            return out

        await run_case(pw, base, "new-login-action", SEED_NEW, "#acctGo", "/",
                       go_check, failures, "auth", "acctGo",
                       pre_selector="#acctEntry summary")

        # 深链：view=tarot 时首页壳短暂可见，封面误触点不得抢深链。
        browser = await pw.chromium.launch()
        ctx = await browser.new_context(
            viewport={"width": 390, "height": 700}, service_workers="block",
            timezone_id="Asia/Shanghai", locale="zh-CN")
        await ctx.add_init_script(SEED_MINI)
        page = await ctx.new_page()
        errors = []
        page.on("pageerror", lambda e: errors.append(str(e)))

        async def delay_app2(route):
            await asyncio.sleep(1.5)
            await route.continue_()

        await page.route("**/static/app.js*", delay_app2)
        await page.goto(base + "/?view=tarot", wait_until="commit")
        # R139 后深链初始化前不再错露首页壳：封面对用户不可见。
        # 这里用 DOM click 代表脚本/测试误触，验证它依旧不进队列、不抢深链。
        await page.wait_for_selector("#dailyCover", state="attached", timeout=8000)
        boot = await page.evaluate(
            "({coverVisible:document.getElementById('dailyCover').checkVisibility(),"
            "deep:document.documentElement.classList.contains('deep-boot'),"
            "panel:!!document.querySelector('.deep-boot-panel')})")
        await page.evaluate("document.getElementById('dailyCover').click()")
        preq = await page.evaluate(
            "({q:window.__earlyTap||null,"
            "cls:document.querySelector('.early-tap')!=null,boot:null})")
        preq["boot"] = boot
        if not await poll_eval(page, "document.body.dataset.view==='tarot'", 10000):
            failures.append("deeplink 未落到塔罗")
        out = await page.evaluate(
            "({view:document.body.dataset.view,"
            "cover:!!document.getElementById('dailyCover'),"
            "early:window.__earlyTap||null})")
        print("deeplink-skip", json.dumps({"preq": preq, "out": out}, ensure_ascii=False))
        if preq.get("q") or preq.get("cls"):
            failures.append(f"deeplink 误把首屏壳点击入队：{preq}")
        boot0 = preq.get("boot") or {}
        if boot0.get("coverVisible") or not boot0.get("deep"):
            failures.append(f"deeplink 初始化前仍错露首页封面：{boot0}")
        if out.get("view") != "tarot" or not out.get("cover"):
            failures.append(f"deeplink 被早点击抢走或封面被误拆：{out}")
        if errors:
            failures.append(f"deeplink JS错误：{errors[:2]}")
        await ctx.close()
        await browser.close()

        # 正常已绑定点击：捕获器必须让位，不能额外排队或重复 push。
        browser = await pw.chromium.launch()
        ctx = await browser.new_context(
            viewport={"width": 390, "height": 700}, service_workers="block",
            timezone_id="Asia/Shanghai", locale="zh-CN")
        await ctx.add_init_script(SEED_MINI)
        page = await ctx.new_page()
        errors = []
        page.on("pageerror", lambda e: errors.append(str(e)))
        await page.goto(base + "/", wait_until="domcontentloaded")
        if not await poll_eval(page, "!!window.__funcCardsReady", 10000):
            failures.append("normal-click 初始化未完成")
        hist0 = await page.evaluate("history.length")
        await page.evaluate("document.querySelector('.func-card[data-view=\"tarot\"]').click()")
        await page.wait_for_timeout(180)
        out = await page.evaluate(
            "({view:document.body.dataset.view,early:window.__earlyTap||null,"
            "cls:document.querySelector('.early-tap')!=null,history:history.length,"
            "off:window.__earlyTapOff})")
        out["history0"] = hist0
        print("normal-click", json.dumps(out, ensure_ascii=False))
        if out.get("view") != "tarot" or out.get("early") or out.get("cls") or out.get("off") is not None:
            failures.append(f"normal-click 已绑定点击误入队列：{out}")
        if out.get("history") != hist0 + 1:
            failures.append(f"normal-click history 异常（疑似重复push）：{out}")
        if errors:
            failures.append(f"normal-click JS错误：{errors[:2]}")
        await ctx.close()
        await browser.close()


def main() -> int:
    try:
        import playwright  # noqa: F401
    except ImportError:
        print("probe_round109_click_ahead SKIP-ENV: playwright 未安装")
        return 2
    app_port = next((p for p in range(9860, 9895) if free_port(p)), None)
    if app_port is None:
        print("probe_round109_click_ahead SKIP-ENV: 无空闲端口")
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
            print("probe_round109_click_ahead SKIP-ENV: 服务未就绪")
            return 2
        base = f"http://127.0.0.1:{app_port}"
        asyncio.run(browser_checks(base, failures))
    finally:
        srv.terminate()
        try:
            srv.wait(timeout=5)
        except subprocess.TimeoutExpired:
            srv.kill()
    if failures:
        print("probe_round109_click_ahead FAIL")
        for f in failures:
            print(" -", f)
        return 1
    print("probe_round109_click_ahead PASS")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
