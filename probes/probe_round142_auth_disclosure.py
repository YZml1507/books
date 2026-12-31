#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""R142 首访账号表单渐进披露回归。

判据：
1. 首访墙默认只见游客主行动、收益说明和「登录 / 注册」details 入口；
   昵称/口令/提交钮 checkVisibility=false。
2. details 展开后登录/注册分段与字段可见，注册/登录模式切换仍正常。
3. 游客进铺后账号卡回「我的」，details 自动打开，不能二次埋住表单。
4. 320px/桌面深色无横向溢出。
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
  const d=q('#acctEntry');
  return {
    wall:!!(q('#authWall')&&q('#authWall').checkVisibility()),
    open:d?d.open:null,
    summary:R(q('#acctEntry summary')),
    note:R(q('.acct-choice-note')),
    guest:R(q('#acctGuest')),
    tabs:R(q('.acct-tabs')),
    nick:R(q('#acctNick')),
    pass:R(q('#acctPass')),
    go:R(q('#acctGo')),
    birth:R(q('#acctBirthBox')),
    gender:R(q('#acctGenderBox')),
    cardH:q('#accountCard')?+q('#accountCard').getBoundingClientRect().height.toFixed(1):0,
    art:getComputedStyle(q('.auth-wall-art')).display,
    accountView:!!(q('#view-account')&&q('#view-account').classList.contains('active')),
    ox:document.documentElement.scrollWidth-document.documentElement.clientWidth
  };
}"""


def new_page(browser, base, width=320, height=568, seed="localStorage.clear();", dark=False):
    ctx = browser.new_context(
        viewport={"width": width, "height": height}, service_workers="block",
        timezone_id="Asia/Shanghai", locale="zh-CN",
        color_scheme="dark" if dark else "light")
    ctx.add_init_script(seed)
    page = ctx.new_page()
    errors = []
    page.on("pageerror", lambda e: errors.append(str(e)))
    page.goto(base + "/", wait_until="domcontentloaded")
    page.wait_for_timeout(850)
    return ctx, page, errors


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
            st = page.evaluate(AUDIT)
            print("closed", json.dumps(st, ensure_ascii=False))
            if errors:
                failures.append(f"首访墙 JS错误：{errors[:2]}")
            if not st["wall"] or st["open"] is not False:
                failures.append(f"首访 details 初始状态错误：{st}")
            if not st["summary"] or not st["summary"]["vis"] or "登录 / 注册" not in st["summary"]["txt"]:
                failures.append(f"账号入口 summary 不可见：{st['summary']}")
            if not st["note"] or "换手机" not in st["note"]["txt"] or "找回手账" not in st["note"]["txt"]:
                failures.append(f"收益说明错误：{st['note']}")
            for key in ("tabs", "nick", "pass", "go"):
                if not st[key] or st[key]["vis"]:
                    failures.append(f"首访默认误露账号表单 {key}：{st[key]}")
            if st["cardH"] > 350:
                failures.append(f"首访账号卡仍过高：{st['cardH']}")
            if st["ox"] > 0:
                failures.append(f"320px 首访横向溢出 {st['ox']}")

            page.click("#acctEntry summary")
            page.wait_for_timeout(180)
            st = page.evaluate(AUDIT)
            print("opened", json.dumps(st, ensure_ascii=False))
            if st["open"] is not True:
                failures.append("details 点击后未打开")
            for key in ("tabs", "nick", "pass", "go"):
                if not st[key] or not st[key]["vis"]:
                    failures.append(f"details 打开后 {key} 仍不可见：{st[key]}")
            if st["cardH"] < 430:
                failures.append(f"details 打开后内容高度异常：{st['cardH']}")
            if st["art"] != "none":
                failures.append(f"矮屏展开后装饰店招未让位：{st['art']}")
            page.click("#acctTabReg")
            page.wait_for_timeout(180)
            st = page.evaluate(AUDIT)
            if not st["birth"] or not st["birth"]["vis"] or not st["gender"] or not st["gender"]["vis"]:
                failures.append(f"注册模式生辰/性别未展开：{st}")
            if st["go"]["txt"] != "注册":
                failures.append(f"注册主按钮文案错误：{st['go']}")
            page.click("#acctTabLogin")
            page.wait_for_timeout(180)
            st = page.evaluate(AUDIT)
            if st["birth"]["vis"] or st["gender"]["vis"] or st["go"]["txt"] != "登录":
                failures.append(f"登录模式字段/按钮错误：{st}")

            page.click("#acctGuest")
            page.wait_for_timeout(650)
            st = page.evaluate(AUDIT)
            print("guest", json.dumps(st, ensure_ascii=False))
            if st["wall"] or st["open"] is not True:
                failures.append(f"游客进铺后 details 未自动打开：{st}")
            page.click("#dailyAcct")
            page.wait_for_timeout(600)
            st = page.evaluate(AUDIT)
            print("account-view", json.dumps(st, ensure_ascii=False))
            if not st["accountView"] or st["open"] is not True or not st["nick"]["vis"] or not st["go"]["vis"]:
                failures.append(f"我的账号表单被二次埋住：{st}")
            ctx.close()

            ctx, page, errors = new_page(
                browser, base, width=1280, height=800,
                seed="localStorage.clear();", dark=True)
            st = page.evaluate(AUDIT)
            print("desktop-dark", json.dumps(st, ensure_ascii=False))
            if errors:
                failures.append(f"桌面深色 JS错误：{errors[:2]}")
            if st["ox"] > 0 or st["open"] is not False or st["nick"]["vis"]:
                failures.append(f"桌面深色首访披露错误：{st}")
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
