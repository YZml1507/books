#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""R151 行动路标最后一公里回归。

判据：
1. 未建档时点「去填生日」落首页轻量 dailyAsk，表单展开并聚焦第一个空生日格；
   不代填、不代交、不写 me。
2. 已建档时点同一路标进八字排盘页并聚焦生日字段，不打开 dailyAsk。
3. 点「去打卡」滚到打卡区后焦点落到第一张可点签/按钮；不替用户打卡。
   R172 起未建档也先看通用签，生日不再是打卡前置门槛。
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


def seed_guest(with_me=False):
    parts = [
        "localStorage.clear();",
        "localStorage.setItem('welcomed','1');",
        "localStorage.setItem('xmguest','1');",
    ]
    if with_me:
        me = json.dumps({"y": 1990, "m": 5, "d": 15, "h": 8, "g": "女", "n": "阿宁"}, ensure_ascii=False)
        parts.append("localStorage.setItem('me'," + json.dumps(me) + ");")
    return "".join(parts)


async def new_page(browser, base, seed):
    ctx = await browser.new_context(
        viewport={"width": 390, "height": 844}, service_workers="block",
        timezone_id="Asia/Shanghai", locale="zh-CN",
        user_agent="Mozilla/5.0 (Linux; Android 13) AppleWebKit/537.36 MicroMessenger/8.0")
    await ctx.add_init_script(seed)
    page = await ctx.new_page()
    errors = []
    page.on("pageerror", lambda e: errors.append(str(e)))
    await page.goto(base + "/", wait_until="domcontentloaded")
    await page.wait_for_timeout(800)
    return ctx, page, errors


async def mount_chip(page, action, wait_ms=760):
    await page.evaluate(
        """(action) => {
          const old = document.getElementById('probeBubble');
          if (old) old.remove();
          const b = document.createElement('div');
          b.id = 'probeBubble';
          document.body.appendChild(b);
          _chatActChip(b, action);
        }""", action)
    await page.click("#probeBubble .chat-act-chip")
    await page.wait_for_timeout(wait_ms)


async def birth_state(page):
    return await page.evaluate("""() => ({
      askHidden:document.getElementById('dailyAsk')?.hidden,
      askVisible:!!document.getElementById('dailyAsk')?.checkVisibility(),
      activeKey:document.activeElement?.dataset?.k || document.activeElement?.id || '',
      activeTag:document.activeElement?.tagName || '',
      baziActive:!!document.getElementById('view-bazi')?.classList.contains('active'),
      me:localStorage.getItem('me'),
      y:document.querySelector('#dailyAsk [data-k="y"]')?.value || '',
      formY:document.getElementById('year')?.value || '',
      ox:document.documentElement.scrollWidth-document.documentElement.clientWidth
    })""")


async def run():
    try:
        from playwright.async_api import async_playwright
    except ImportError:
        print("probe_round151_action_lastmile SKIP-ENV: playwright 未安装")
        return 2
    try:
        srv, base = start_server()
    except RuntimeError as exc:
        print("probe_round151_action_lastmile SKIP-ENV:", exc)
        return 2
    failures = []
    report = {}
    try:
        async with async_playwright() as pw:
            browser = await pw.chromium.launch()

            # 未建档：生日路标走首页轻量表单。
            ctx, page, errors = await new_page(browser, base, seed_guest(False))
            await mount_chip(page, {"view": "bazi", "label": "🎂 去填生日", "anchor": "birth"})
            st = await birth_state(page)
            report["birth_guest"] = st
            if not st["askVisible"] or st["askHidden"] or st["activeKey"] != "y":
                failures.append(f"未建档生日路标未落到 dailyAsk/聚焦年：{st}")
            if st["me"] is not None or st["y"] != "":
                failures.append(f"生日路标疑似代填/代交：{st}")
            if st["baziActive"]:
                failures.append(f"未建档生日路标误进排盘页：{st}")
            if st["ox"] != 0 or errors:
                failures.append(f"未建档生日路标溢出/JS错误：{st['ox']} {errors[:2]}")
            await ctx.close()

            # 已建档：生日路标走排盘修改路径。
            ctx, page, errors = await new_page(browser, base, seed_guest(True))
            await mount_chip(page, {"view": "bazi", "label": "🎂 去填生日", "anchor": "birth"})
            st = await birth_state(page)
            report["birth_profile"] = st
            if not st["baziActive"] or st["activeKey"] != "year":
                failures.append(f"已建档生日路标未进排盘/聚焦年：{st}")
            if st["askVisible"]:
                failures.append(f"已建档仍打开 dailyAsk：{st}")
            if st["ox"] != 0 or errors:
                failures.append(f"已建档生日路标溢出/JS错误：{st['ox']} {errors[:2]}")
            await ctx.close()

            # 未建档点打卡：R172 起礼物门直接拆通用签并落到打卡区；
            # 生日表单不再截停行动，也绝不自动建档/自动打卡。
            ctx, page, errors = await new_page(browser, base, seed_guest(False))
            await page.wait_for_selector("#dailyCheckin .checkin-opt", state="attached", timeout=10000)
            await mount_chip(page, {"view": "home", "label": "✅ 去打卡", "anchor": "checkin"}, wait_ms=1150)
            st = await page.evaluate("""() => ({
              activeCheckin:document.activeElement?.classList.contains('checkin-opt') || false,
              askVisible:!!document.getElementById('dailyAsk')?.checkVisibility(),
              me:localStorage.getItem('me'),
              checkinKeys:Object.keys(localStorage).filter(k=>k.startsWith('checkin:20')),
              checkinVisible:!!document.getElementById('dailyCheckin')?.checkVisibility(),
              coverGone:!document.getElementById('dailyCover'),
              ox:document.documentElement.scrollWidth-document.documentElement.clientWidth
            })""")
            report["checkin_guest_gate"] = st
            if not st["checkinVisible"] or not st["activeCheckin"] or not st["coverGone"]:
                failures.append(f"未建档打卡路标未拆通用签/落到签到卡：{st}")
            if st["askVisible"]:
                failures.append(f"未建档打卡路标仍被生日表单截停：{st}")
            if st["me"] is not None or st["checkinKeys"]:
                failures.append(f"未建档打卡路标疑似自动建档/打卡：{st}")
            if st["ox"] != 0 or errors:
                failures.append(f"未建档打卡路标溢出/JS错误：{st['ox']} {errors[:2]}")
            await ctx.close()

            # 已建档点打卡：封面被真实拆开，焦点落到第一张可点签，
            # 但不自动打卡。
            ctx, page, errors = await new_page(browser, base, seed_guest(True))
            await page.wait_for_selector("#dailyCheckin .checkin-opt", state="attached", timeout=10000)
            await mount_chip(page, {"view": "home", "label": "✅ 去打卡", "anchor": "checkin"}, wait_ms=1150)
            st = await page.evaluate("""() => ({
              activeCheckin:document.activeElement?.classList.contains('checkin-opt') || false,
              activeText:document.activeElement?.innerText || '',
              checkinKeys:Object.keys(localStorage).filter(k=>k.startsWith('checkin:20')),
              checkinVisible:!!document.getElementById('dailyCheckin')?.checkVisibility(),
              coverOpen:!!document.getElementById('dailyCover')?.classList.contains('open'),
              coverGone:!document.getElementById('dailyCover'),
              ox:document.documentElement.scrollWidth-document.documentElement.clientWidth
            })""")
            report["checkin_profile"] = st
            if not st["checkinVisible"] or not st["activeCheckin"]:
                failures.append(f"打卡路标焦点未落到签到卡：{st}")
            if not (st["coverOpen"] or st["coverGone"]):
                failures.append(f"打卡路标未拆开封面：{st}")
            if st["checkinKeys"]:
                failures.append(f"打卡路标疑似自动打卡：{st}")
            if st["ox"] != 0 or errors:
                failures.append(f"打卡路标溢出/JS错误：{st['ox']} {errors[:2]}")
            await ctx.close()
            await browser.close()
    finally:
        srv.terminate()
        try:
            srv.wait(timeout=8)
        except Exception:
            srv.kill()
    print("round151", json.dumps(report, ensure_ascii=False))
    if failures:
        print("probe_round151_action_lastmile FAIL")
        for f in failures:
            print(" -", f)
        return 1
    print("probe_round151_action_lastmile PASS")
    return 0


if __name__ == "__main__":
    raise SystemExit(asyncio.run(run()))
