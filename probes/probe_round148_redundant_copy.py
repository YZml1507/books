#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""R148 冗余解释删减回归。

判据：
1. 退出登录/注销账户/排盘历史在基础界面只留动作名，无按钮下 small；
2. 注销确认层点名对象、说明具体后果，取消默认聚焦且不会清数据；
3. 点确认后仍执行原有本机清除（xmaccount/me 移除）；
4. 桌面与 390/320px 无横向溢出、无 JS 错误。
"""
import asyncio
import json
import os
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
for _p in (ROOT, os.path.join(ROOT, "src")):
    if _p not in sys.path:
        sys.path.insert(0, _p)
try:
    sys.stdout.reconfigure(encoding="utf-8")
except Exception:
    pass

from probes.probe_round126_progressive_account import start_server  # noqa: E402


def seed_script():
    me = json.dumps({"y": 1990, "m": 5, "d": 15, "h": 8, "g": "女", "n": "阿宁"}, ensure_ascii=False)
    return (
        "localStorage.clear();"
        "localStorage.setItem('xmguest','1');"
        "localStorage.setItem('welcomed','1');"
        "localStorage.setItem('xmaccount',JSON.stringify({n:'阿宁',p:'123456'}));"
        "localStorage.setItem('me'," + json.dumps(me) + ");"
    )


async def new_page(browser, width, dark=False):
    ctx = await browser.new_context(
        viewport={"width": width, "height": 844}, timezone_id="Asia/Shanghai",
        locale="zh-CN", color_scheme="dark" if dark else "light",
        user_agent="Mozilla/5.0 (Linux; Android 13) AppleWebKit/537.36 MicroMessenger/8.0")
    await ctx.add_init_script(seed_script())
    page = await ctx.new_page()
    errors = []
    page.on("pageerror", lambda e: errors.append(str(e)))
    return ctx, page, errors


async def open_account(page, base):
    await page.goto(base + "/?view=account", wait_until="domcontentloaded")
    await page.wait_for_selector("#acctLogged:not([hidden])", timeout=10000)


async def base_state(page):
    return await page.evaluate("""() => ({
      logout:document.getElementById('acctLogout')?.textContent.trim()||'',
      wipe:document.getElementById('historyWipe')?.textContent.trim()||'',
      smalls:document.querySelectorAll('#acctLogout small,#historyWipe small,#acctHistoryLink small').length,
      history:document.getElementById('acctHistoryLink')?.innerText.trim()||'',
      accountH2:document.querySelector('#view-account h2')?.innerText.trim()||'',
      btnHeights:[...document.querySelectorAll('#acctLogout,#historyWipe')].map(b=>b.getBoundingClientRect().height),
      btnYs:[...document.querySelectorAll('#acctLogout,#historyWipe')].map(b=>b.getBoundingClientRect().y),
      ox:document.documentElement.scrollWidth-document.documentElement.clientWidth
    })""")


async def open_confirm(page):
    await page.click("#historyWipe")
    await page.wait_for_selector(".acct-choice-back .acct-choice", timeout=5000)
    return await page.evaluate("""() => ({
      title:document.querySelector('.acct-choice h3')?.textContent||'',
      body:document.querySelector('.acct-choice p')?.textContent||'',
      actions:[...document.querySelectorAll('.acct-choice-btns button')].map(b=>({text:b.textContent,cls:b.className})),
      focus:document.activeElement?.textContent||''
    })""")


async def run():
    try:
        from playwright.async_api import async_playwright
    except ImportError:
        print("probe_round148_redundant_copy SKIP-ENV: playwright 未安装")
        return 2
    try:
        srv, base = start_server()
    except RuntimeError as exc:
        print("probe_round148_redundant_copy SKIP-ENV:", exc)
        return 2
    failures = []
    report = {}
    try:
        async with async_playwright() as pw:
            browser = await pw.chromium.launch()

            # 390：基础界面 + 取消分支。
            ctx, page, errors = await new_page(browser, 390)
            await open_account(page, base)
            st = await base_state(page)
            modal = await open_confirm(page)
            await page.click(".acct-choice-btns button.ghost")
            await page.wait_for_timeout(120)
            after_cancel = await page.evaluate("""() => ({
              modal:!!document.querySelector('.acct-choice-back'),
              account:localStorage.getItem('xmaccount'),
              me:localStorage.getItem('me')
            })""")
            report["cancel390"] = {"state": st, "modal": modal, "after": after_cancel}
            if st["logout"] != "退出登录" or st["wipe"] != "注销账户" or st["smalls"] != 0:
                failures.append(f"390 基础按钮仍带解释：{st}")
            if "排盘历史" not in st["history"] or "以前看过的盘" in st["history"] or "身份 ·" in st["accountH2"]:
                failures.append(f"390 历史入口/我的标题仍有冗余解释：{st}")
            if modal["title"] != "注销“阿宁”的账户？" or modal["body"] != "账户和这台设备上的手账都会删掉，不能恢复。":
                failures.append(f"390 注销确认层后果不具体：{modal}")
            if len(modal["actions"]) != 2 or modal["actions"][0]["text"] != "注销账户" or "danger" not in modal["actions"][0]["cls"] or modal["actions"][1]["text"] != "取消" or modal["focus"] != "取消":
                failures.append(f"390 注销确认按钮/焦点不符：{modal}")
            if after_cancel["modal"] or not after_cancel["account"] or not after_cancel["me"]:
                failures.append(f"390 取消后状态异常：{after_cancel}")
            if st["ox"] != 0 or errors:
                failures.append(f"390 溢出/JS错误：ox={st['ox']} errors={errors[:2]}")
            await ctx.close()

            # 320 深色：确认分支仍执行原清除。
            ctx, page, errors = await new_page(browser, 320, dark=True)
            await open_account(page, base)
            modal = await open_confirm(page)
            await page.click(".acct-choice-btns button.danger")
            cleared = False
            for _ in range(18):
                await page.wait_for_timeout(500)
                gone = await page.evaluate("""() => ({
                  account:localStorage.getItem('xmaccount'),
                  me:localStorage.getItem('me'),
                  modal:!!document.querySelector('.acct-choice-back')
                })""")
                if gone["account"] is None and gone["me"] is None:
                    cleared = True
                    break
            report["confirm320dark"] = {"modal": modal, "gone": gone, "cleared": cleared}
            if not cleared or gone["modal"]:
                failures.append(f"320 确认注销未执行原清除/弹层残留：{gone}")
            if errors:
                failures.append("320 JS错误：" + " | ".join(errors[:2]))
            await ctx.close()

            # 桌面：紧凑单行按钮与无溢出。
            ctx, page, errors = await new_page(browser, 1280)
            await open_account(page, base)
            st = await base_state(page)
            report["desktop"] = st
            if st["smalls"] != 0 or any(h < 43 or h > 46 for h in st["btnHeights"]) or abs(st["btnYs"][0] - st["btnYs"][1]) < 20:
                failures.append(f"desktop 按钮紧凑/分离形态不符：{st}")
            if st["ox"] != 0 or errors:
                failures.append(f"desktop 溢出/JS错误：ox={st['ox']} errors={errors[:2]}")
            await ctx.close()
            await browser.close()
    finally:
        srv.terminate()
        try:
            srv.wait(timeout=8)
        except Exception:
            srv.kill()
    print("round148", json.dumps(report, ensure_ascii=False))
    if failures:
        print("probe_round148_redundant_copy FAIL")
        for f in failures:
            print(" -", f)
        return 1
    print("probe_round148_redundant_copy PASS")
    return 0


if __name__ == "__main__":
    raise SystemExit(asyncio.run(run()))
