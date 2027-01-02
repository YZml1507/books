#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""R146/R148 账号、记忆、备份文案与确认层回归。

判据：
1. 登录后的账号卡不再出现「数据不动/救不回/全删」等威胁或机制直译；
2. 基础按钮不常驻解释；注销在具体确认层说明后果，分组忘掉仍沿用同一个动作词；
3. 排盘历史入口、备份/恢复按钮与粘贴弹层使用自然的动词+对象；
4. 390/320px 深浅色无横向溢出、无 JS 错误。
"""
import asyncio
import json
import os
import re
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

BANNED = [
    "只登出，数据不动", "数据不动", "档案/记录一起删，救不回", "救不回",
    "再点一次：档案/记录和账号全删", "再点，真忘掉", "还没有备份记录",
    "备份我的数据", "导入备份", "可导出备份", "本机回看",
    "铺子不替你存档案", "游客数据", "数据攒多了", "你刚清空了数据",
    "手账还留在这台设备", "以前看过的盘都在这儿", "账号和手账都会删掉，不能恢复",
]


def seed_script():
    me = json.dumps({"y": 1990, "m": 5, "d": 15, "h": 8, "g": "女", "n": "阿宁"}, ensure_ascii=False)
    return (
        "localStorage.clear();"
        "localStorage.setItem('xmguest','1');"
        "localStorage.setItem('welcomed','1');"
        "localStorage.setItem('xmaccount',JSON.stringify({n:'阿宁',p:'123456'}));"
        "localStorage.setItem('me'," + json.dumps(me) + ");"
        "localStorage.setItem('mood:2026-12-30','2');"
        "localStorage.setItem('visits','2026-12-30');"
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


async def check_account(browser, base, width, dark=False):
    ctx, page, errors = await new_page(browser, width, dark)
    await page.goto(base + "/?view=account", wait_until="domcontentloaded")
    await page.wait_for_selector(".mem-row.has", timeout=10000)
    state = await page.evaluate("""() => ({
      text:document.querySelector('#view-account')?.innerText||'',
      logoutText:document.getElementById('acctLogout')?.textContent.trim()||'',
      wipeText:document.getElementById('historyWipe')?.textContent.trim()||'',
      logoutHasSmall:!!document.querySelector('#acctLogout small'),
      wipeHasSmall:!!document.querySelector('#historyWipe small'),
      sync:document.getElementById('acctLastSync')?.textContent||'',
      conflict:document.querySelector('.acct-conflict-txt')?.innerText||'',
      historyText:document.getElementById('acctHistoryLink')?.innerText||'',
      historyHasSmall:!!document.querySelector('#acctHistoryLink small'),
      ox:document.documentElement.scrollWidth-document.documentElement.clientWidth
    })""")
    await page.click("#historyWipe")
    await page.wait_for_selector(".acct-choice-back .acct-choice", timeout=5000)
    armed = await page.evaluate("""() => ({
      title:document.querySelector('.acct-choice h3')?.textContent||'',
      body:document.querySelector('.acct-choice p')?.textContent||'',
      actions:[...document.querySelectorAll('.acct-choice-btns button')].map(b=>({text:b.textContent,cls:b.className})),
      focus:document.activeElement?.textContent||'',
      aria:document.querySelector('.acct-choice')?.getAttribute('aria-label')||''
    })""")
    await page.click(".acct-choice-btns button.ghost")
    await page.wait_for_timeout(80)
    armed["closed"] = not await page.locator(".acct-choice-back").count()
    mem = await page.evaluate("""() => {
      const btn=document.querySelector('.mem-row.has .mem-del');
      if (!btn) return {before:'',after:'',missing:true};
      const before=btn.textContent; btn.click();
      return {before,after:btn.textContent,missing:false};
    }""")
    hits = [x for x in BANNED if x in state["text"]]
    await ctx.close()
    return {"state": state, "armed": armed, "mem": mem, "hits": hits, "errors": errors}


async def check_history(browser, base, width, dark=False):
    ctx, page, errors = await new_page(browser, width, dark)
    await page.goto(base + "/?view=history", wait_until="domcontentloaded")
    await page.wait_for_selector("#historyExportJson", state="attached", timeout=10000)
    await page.wait_for_timeout(1200)
    buttons = await page.evaluate("""() => ({
      exportJson:document.getElementById('historyExportJson')?.innerText||'',
      importBtn:document.getElementById('historyImportBtn')?.innerText||'',
      h2:document.querySelector('#view-history h2')?.innerText||'',
      text:document.querySelector('#view-history')?.innerText||'',
      ox:document.documentElement.scrollWidth-document.documentElement.clientWidth
    })""")
    await page.click("#historyImportBtn")
    await page.wait_for_selector("#posterModal.open", timeout=5000)
    modal = await page.evaluate("""() => ({
      title:document.querySelector('#posterModal .poster-modal-title')?.textContent||'',
      aria:document.querySelector('#posterModal .poster-modal')?.getAttribute('aria-label')||'',
      placeholder:document.querySelector('#posterModal textarea')?.getAttribute('placeholder')||'',
      tip:document.querySelector('#posterModal .poster-modal-tip')?.textContent||'',
      action:document.getElementById('importPasteGo')?.textContent||''
    })""")
    hits = [x for x in BANNED if x in buttons["text"] or x in (modal["title"] + modal["tip"] + modal["action"])]
    await ctx.close()
    return {"buttons": buttons, "modal": modal, "hits": hits, "errors": errors}


async def run():
    try:
        from playwright.async_api import async_playwright
    except ImportError:
        print("probe_round146_copy_voice SKIP-ENV: playwright 未安装")
        return 2
    try:
        srv, base = start_server()
    except RuntimeError as exc:
        print("probe_round146_copy_voice SKIP-ENV:", exc)
        return 2
    failures = []
    report = {}
    try:
        async with async_playwright() as pw:
            browser = await pw.chromium.launch()
            report["account390"] = await check_account(browser, base, 390)
            report["account320dark"] = await check_account(browser, base, 320, dark=True)
            report["history390"] = await check_history(browser, base, 390)
            report["history320dark"] = await check_history(browser, base, 320, dark=True)
            await browser.close()
    finally:
        srv.terminate()
        try:
            srv.wait(timeout=8)
        except Exception:
            srv.kill()
    print("round146", json.dumps({
        "account390": report["account390"]["state"],
        "armed": report["account390"]["armed"],
        "mem": report["account390"]["mem"],
        "history390": report["history390"]["buttons"],
        "modal": report["history390"]["modal"],
    }, ensure_ascii=False))
    for label in ("account390", "account320dark"):
        case = report[label]
        st = case["state"]
        if st["logoutText"] != "退出登录" or st["logoutHasSmall"]:
            failures.append(f"{label} 退出按钮仍带常驻解释：{st}")
        if st["wipeText"] != "注销账户" or st["wipeHasSmall"]:
            failures.append(f"{label} 注销按钮仍带常驻解释：{st}")
        if "两边都改过手账" not in st["conflict"]:
            failures.append(f"{label} 冲突标题仍系统腔：{st['conflict']}")
        if "排盘历史" not in st["historyText"] or "以前看过的盘" in st["historyText"] or st["historyHasSmall"]:
            failures.append(f"{label} 历史入口仍有冗余解释：{st['historyText']}")
        arm = case["armed"]
        if arm["title"] != "注销“阿宁”的账户？" or arm["body"] != "账户和这台设备上的手账都会删掉，不能恢复。":
            failures.append(f"{label} 注销确认层后果不具体：{arm}")
        if len(arm["actions"]) != 2 or arm["actions"][0]["text"] != "注销账户" or "danger" not in arm["actions"][0]["cls"] or arm["actions"][1]["text"] != "取消":
            failures.append(f"{label} 注销确认按钮不符：{arm}")
        if arm["focus"] != "取消" or not arm.get("closed"):
            failures.append(f"{label} 注销确认默认焦点/取消关闭不符：{arm}")
        if case["mem"]["missing"] or case["mem"]["before"] != "忘掉" or case["mem"]["after"] != "再点一次忘掉":
            failures.append(f"{label} 分组忘掉二段确认不符：{case['mem']}")
        if "记过 1 天心情" not in st["text"] or not re.search(r"来过 \d+ 天", st["text"]):
            failures.append(f"{label} 小满记得的摘要仍像计数表：{st['text']}")
        if st["ox"] != 0:
            failures.append(f"{label} 横向溢出 {st['ox']}px")
        if case["hits"]:
            failures.append(f"{label} 旧系统腔残留：{case['hits']}")
        if case["errors"]:
            failures.append(label + " JS错误：" + " | ".join(case["errors"][:2]))
    for label in ("history390", "history320dark"):
        case = report[label]
        bt = case["buttons"]
        if "保存一份备份" not in bt["exportJson"] or "从备份恢复" not in bt["importBtn"]:
            failures.append(f"{label} 历史工具钮文案不符：{bt}")
        if "以前看过的盘都在这儿" in bt["h2"] or "排盘历史" not in bt["h2"]:
            failures.append(f"{label} 历史标题仍有冗余解释：{bt['h2']}")
        mo = case["modal"]
        if mo["title"] != "从备份恢复" or mo["aria"] != "从备份恢复" or mo["action"] != "恢复这份备份":
            failures.append(f"{label} 恢复弹层动作文案不符：{mo}")
        if "备忘录或文件传输助手" not in mo["placeholder"]:
            failures.append(f"{label} 恢复弹层占位说明仍带斜杠堆叠：{mo}")
        if bt["ox"] != 0:
            failures.append(f"{label} 横向溢出 {bt['ox']}px")
        if case["hits"]:
            failures.append(f"{label} 旧系统腔残留：{case['hits']}")
        if case["errors"]:
            failures.append(label + " JS错误：" + " | ".join(case["errors"][:2]))
    if failures:
        print("probe_round146_copy_voice FAIL")
        for f in failures:
            print(" -", f)
        return 1
    print("probe_round146_copy_voice PASS")
    return 0


if __name__ == "__main__":
    raise SystemExit(asyncio.run(run()))
