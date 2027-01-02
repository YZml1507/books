#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""R142/R172/R197 账号表单披露回归。

R142  originally tested the full-screen first-visit auth wall. R172 retired
that wall: first use is zero-gate guest entry and the account form lives in
「我的」. R197 also makes the obsolete wall initially hidden so its assets do
not compete for first-load bandwidth. Current contract:

1. first visit opens the shop directly; auth wall stays hidden and the account
   card is already restored to #acctSlot with #acctEntry open;
2. opening 我的 reveals login fields immediately, while register-only birth
   and gender controls stay collapsed until 注册 is selected;
3. login/register mode switching remains correct at 320px and desktop dark.
"""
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

AUDIT = r"""() => {
  const q=s=>document.querySelector(s);
  const R=e=>{if(!e)return null;const r=e.getBoundingClientRect();
    return{vis:e.checkVisibility(),x:+r.x.toFixed(1),y:+r.y.toFixed(1),
      h:+r.height.toFixed(1),w:+r.width.toFixed(1),txt:(e.textContent||'').trim()}};
  const d=q('#acctEntry'), card=q('#accountCard');
  return {
    wallHidden:!!(q('#authWall')&&q('#authWall').hidden),
    wallVisible:!!(q('#authWall')&&q('#authWall').checkVisibility()),
    parent:card&&card.parentElement?card.parentElement.id:'',
    open:d?d.open:null,
    summary:R(q('#acctEntry summary')),
    note:R(q('.acct-choice-note')),
    tabs:R(q('.acct-tabs')),
    nick:R(q('#acctNick')),
    pass:R(q('#acctPass')),
    go:R(q('#acctGo')),
    birth:R(q('#acctBirthBox')),
    gender:R(q('#acctGenderBox')),
    accountView:!!(q('#view-account')&&q('#view-account').classList.contains('active')),
    ox:document.documentElement.scrollWidth-document.documentElement.clientWidth
  };
}"""


def new_page(browser, base, width=320, height=568, dark=False):
    ctx = browser.new_context(
        viewport={"width": width, "height": height}, service_workers="block",
        timezone_id="Asia/Shanghai", locale="zh-CN",
        color_scheme="dark" if dark else "light")
    ctx.add_init_script("localStorage.clear();")
    page = ctx.new_page()
    errors = []
    page.on("pageerror", lambda e: errors.append(str(e)))
    page.goto(base + "/", wait_until="domcontentloaded")
    page.wait_for_timeout(850)
    return ctx, page, errors


def check_initial(page, label, failures):
    st = page.evaluate(AUDIT)
    print(label + "-initial", json.dumps(st, ensure_ascii=False))
    if not st["wallHidden"] or st["wallVisible"]:
        failures.append(f"{label} 游客首访登录墙未隐藏：{st}")
    if st["parent"] != "acctSlot" or st["open"] is not True:
        failures.append(f"{label} 账号卡未归位/披露状态错误：{st}")
    if st["accountView"]:
        failures.append(f"{label} 首访误进账号视图：{st}")
    if st["nick"] and st["nick"]["vis"]:
        failures.append(f"{label} 首页隐藏视图里的表单误可见：{st['nick']}")
    if st["ox"] > 0:
        failures.append(f"{label} 横向溢出：{st['ox']}")
    return st


def check_account_modes(page, label, failures):
    page.click("#dailyAcct")
    page.wait_for_timeout(650)
    st = page.evaluate(AUDIT)
    print(label + "-account", json.dumps(st, ensure_ascii=False))
    if not st["accountView"] or st["open"] is not True:
        failures.append(f"{label} 我的账号表单被二次埋住：{st}")
    for key in ("tabs", "nick", "pass", "go"):
        if not st[key] or not st[key]["vis"]:
            failures.append(f"{label} 登录字段 {key} 不可见：{st[key]}")
    if st["birth"]["vis"] or st["gender"]["vis"] or st["go"]["txt"] != "登录":
        failures.append(f"{label} 登录模式字段/按钮错误：{st}")
    page.click("#acctTabReg")
    page.wait_for_timeout(160)
    st = page.evaluate(AUDIT)
    if not st["birth"]["vis"] or not st["gender"]["vis"] or st["go"]["txt"] != "注册":
        failures.append(f"{label} 注册模式生辰/性别未展开：{st}")
    page.click("#acctTabLogin")
    page.wait_for_timeout(160)
    st = page.evaluate(AUDIT)
    if st["birth"]["vis"] or st["gender"]["vis"] or st["go"]["txt"] != "登录":
        failures.append(f"{label} 切回登录后字段/按钮错误：{st}")
    if st["ox"] > 0:
        failures.append(f"{label} 账号视图横向溢出：{st['ox']}")


def main() -> int:
    try:
        from playwright.sync_api import sync_playwright
    except ImportError:
        print("probe_round142_auth_disclosure SKIP-ENV: playwright 未安装")
        return 2
    try:
        srv, base = start_server()
    except RuntimeError as exc:
        print("probe_round142_auth_disclosure SKIP-ENV:", exc)
        return 2
    failures = []
    try:
        with sync_playwright() as pw:
            browser = pw.chromium.launch()
            ctx, page, errors = new_page(browser, base)
            check_initial(page, "mobile", failures)
            if errors:
                failures.append(f"mobile JS错误：{errors[:2]}")
            check_account_modes(page, "mobile", failures)
            ctx.close()

            ctx, page, errors = new_page(browser, base, width=1280, height=800, dark=True)
            check_initial(page, "desktop-dark", failures)
            if errors:
                failures.append(f"desktop-dark JS错误：{errors[:2]}")
            check_account_modes(page, "desktop-dark", failures)
            ctx.close()
            browser.close()
    finally:
        try:
            srv.terminate()
            srv.wait(timeout=8)
        except Exception:
            try:
                srv.kill()
            except Exception:
                pass
    if failures:
        print("probe_round142_auth_disclosure FAIL")
        for f in failures:
            print("-", f)
        return 1
    print("probe_round142_auth_disclosure PASS")
    return 0


if __name__ == "__main__":
    sys.exit(main())
