#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""probe_round95_mochi_completion_bridge.py — 第九十五轮默契挑战完成桥回归。

判据：
1. 5/5 前完成条隐藏；手机端答完后出现在底部导航上方，且不自动滚走。
2. 桌面端不出现固定完成条；手机端换题导致答案不完整时完成条退场，补齐后回归。
3. 出题人点「去写名字」后收起完成条、滚到昵称/生成区并聚焦昵称。
4. 受邀人点「看默契分」直接出结果；reduced-motion 下无入场动画。
5. 答题顺序、题库、回看、链接生成与计分链路不回归。
"""
from __future__ import annotations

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
from probes.probe_round29_daily_card import expanded_seed  # noqa: E402


def answer_five(page) -> None:
    for _ in range(5):
        # DOM click 不做 Playwright 的自动滚动，贴近用户点按当前可见选项；
        # 本轮要明确区分“产品自动滚走”和“测试驱动为了找元素而滚动”。
        page.evaluate("document.querySelector('.mc-q:not([hidden]) .mc-opt').click()")
        page.wait_for_timeout(330)


def main() -> int:
    try:
        from playwright.sync_api import sync_playwright
    except ImportError:
        print("probe_round95_mochi_completion_bridge SKIP-ENV: playwright 未安装")
        return 2
    app_port = next((p for p in range(9190, 9220) if free_port(p)), None)
    if app_port is None:
        print("probe_round95_mochi_completion_bridge SKIP-ENV: 无空闲端口")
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
            print("probe_round95_mochi_completion_bridge SKIP-ENV: 服务未就绪")
            return 2
        base = f"http://127.0.0.1:{app_port}"

        with sync_playwright() as pw:
            browser = pw.chromium.launch()
            for label, vp, theme in (
                ("desktop1280", {"width": 1280, "height": 800}, ""),
                ("mobile390", {"width": 390, "height": 844}, ""),
                ("narrow320", {"width": 320, "height": 568}, ""),
                ("narrow320-dark", {"width": 320, "height": 568}, "dark"),
            ):
                ctx = browser.new_context(
                    viewport=vp, service_workers="block",
                    timezone_id="Asia/Shanghai")
                seed = expanded_seed()
                if theme:
                    seed += "\nlocalStorage.setItem('uiTheme','" + theme + "');"
                ctx.add_init_script(seed)
                page = ctx.new_page()
                errors: list[str] = []
                page.on("pageerror", lambda e: errors.append(str(e)))
                page.goto(base + "/?view=mochi", wait_until="domcontentloaded")
                page.wait_for_selector("#mochiQ0 .mc-opt", timeout=10000)
                page.wait_for_timeout(420)
                before = page.evaluate(
                    "document.getElementById('mochiCompleteDock').checkVisibility()")
                if before:
                    failures.append(f"{label} 5/5 前完成条已出现")
                answer_five(page)
                state = page.evaluate(r"""() => {
                  const q=s=>document.querySelector(s);
                  const R=n=>{if(!n)return null;const r=n.getBoundingClientRect();
                    return {y:r.y,b:r.bottom,w:r.width,h:r.height}};
                  return {sy:scrollY,ox:document.documentElement.scrollWidth-document.documentElement.clientWidth,
                    dockVis:q('#mochiCompleteDock').checkVisibility(),
                    dockHidden:q('#mochiCompleteDock').hidden,
                    dock:R(q('#mochiCompleteDock')),go:R(q('#mochiCompleteGo')),
                    navTop:q('.bottom-nav')?.getBoundingClientRect().top||innerHeight,
                    label:q('#mochiCompleteGo')?.textContent||'',hans:q('#mochiBox').dataset.hans||''};
                }""")
                mobile = vp["width"] < 840
                if mobile and not state["dockVis"]:
                    failures.append(f"{label} 5/5 后完成条未出现：{state}")
                if mobile and state["dockVis"] and state["dock"]["b"] > state["navTop"]:
                    failures.append(f"{label} 完成条压住底部导航：{state}")
                if mobile and state["dockVis"] and state["go"]["h"] < 43.5:
                    failures.append(f"{label} 完成条按钮低于 44px 触控合同：{state}")
                if mobile and state["label"] != "去写名字":
                    failures.append(f"{label} 出题人完成条文案回归：{state}")
                if not mobile and state["dockVis"]:
                    failures.append(f"{label} 桌面端固定完成条误出现：{state}")
                if state["sy"] != 0:
                    failures.append(f"{label} 答完后被自动滚走：{state}")
                if state["ox"] > 0:
                    failures.append(f"{label} 完成条横向溢出：{state}")
                if state["hans"] != "00000":
                    failures.append(f"{label} 答案记录回归：{state}")

                if label == "narrow320":
                    page.locator(".mc-q:not([hidden]) .mc-reroll").click()
                    page.wait_for_timeout(420)
                    hidden_after_reroll = page.evaluate(
                        "document.getElementById('mochiCompleteDock').checkVisibility()")
                    if hidden_after_reroll:
                        failures.append("换题清空一题后完成条未退场")
                    page.locator(".mc-q:not([hidden]) .mc-opt").first.click()
                    page.wait_for_timeout(360)
                    back = page.evaluate(
                        "document.getElementById('mochiCompleteDock').checkVisibility()")
                    if not back:
                        failures.append("补齐答案后完成条未回归")

                    page.locator("#mochiCompleteGo").click()
                    page.wait_for_timeout(720)
                    after = page.evaluate(r"""() => {
                      const q=s=>document.querySelector(s);const R=n=>{const r=n.getBoundingClientRect();
                        return {y:r.y,b:r.bottom,h:r.height}};
                      return {sy:scrollY,dockVis:q('#mochiCompleteDock').checkVisibility(),
                        focus:document.activeElement&&document.activeElement.id,
                        nick:R(q('#mochiNick')),make:R(q('#mochiMake')),
                        navTop:q('.bottom-nav').getBoundingClientRect().top};
                    }""")
                    if after["dockVis"] or after["focus"] != "mochiNick":
                        failures.append(f"去写名字后完成条/聚焦回归：{after}")
                    if after["make"]["b"] >= after["navTop"]:
                        failures.append(f"去写名字后生成按钮仍被导航压住：{after}")
                    page.fill("#mochiNick", "小满")
                    page.locator("#mochiMake").click()
                    page.wait_for_timeout(360)
                    link = page.locator("#mochiLink").input_value()
                    if "#mc=" not in link:
                        failures.append("出题人生成挑战链回归")
                    else:
                        guest = browser.new_context(
                            viewport={"width": 320, "height": 568},
                            service_workers="block", timezone_id="Asia/Shanghai")
                        guest.add_init_script(expanded_seed())
                        gp = guest.new_page()
                        gp.goto(link, wait_until="domcontentloaded")
                        gp.wait_for_selector("#mochiQ0 .mc-opt", timeout=10000)
                        answer_five(gp)
                        gd = gp.evaluate(r"""() => ({
                          vis:document.getElementById('mochiCompleteDock').checkVisibility(),
                          label:document.getElementById('mochiCompleteGo').textContent,
                          disabled:document.getElementById('mochiDone').disabled})""")
                        if not gd["vis"] or gd["label"] != "看默契分" or gd["disabled"]:
                            failures.append(f"受邀人完成桥回归：{gd}")
                        gp.locator("#mochiCompleteGo").click()
                        gp.wait_for_timeout(650)
                        result = gp.evaluate(r"""() => ({
                          txt:document.getElementById('mochiBox').innerText,
                          dockVis:document.getElementById('mochiCompleteDock').checkVisibility()})""")
                        if "默契结果出来啦" not in result["txt"] or result["dockVis"]:
                            failures.append(f"受邀人直接看结果回归：{result}")
                        guest.close()
                if errors:
                    failures.append(label + " 页面 JS 错误：" + " | ".join(errors[:3]))
                ctx.close()

            # 直接滚下去点生成（不经完成条）也必须收起完成条；切到自写题
            # 这种没有答题 stepper 的模式更不能残留浮层。
            for mode in ("direct-generate", "custom-editor"):
                ectx = browser.new_context(
                    viewport={"width": 320, "height": 568},
                    service_workers="block", timezone_id="Asia/Shanghai")
                ectx.add_init_script(expanded_seed())
                ep = ectx.new_page()
                ep.goto(base + "/?view=mochi", wait_until="domcontentloaded")
                ep.wait_for_selector("#mochiQ0 .mc-opt", timeout=10000)
                answer_five(ep)
                if not ep.evaluate("document.getElementById('mochiCompleteDock').checkVisibility()"):
                    failures.append(mode + " 前置完成条未出现")
                if mode == "direct-generate":
                    ep.evaluate("document.getElementById('mochiNick').value='小满'")
                    ep.evaluate("document.getElementById('mochiMake').click()")
                    ep.wait_for_timeout(300)
                    direct = ep.evaluate(r"""() => ({
                      dockVis:document.getElementById('mochiCompleteDock').checkVisibility(),
                      link:document.getElementById('mochiLink')?.value||''})""")
                    if direct["dockVis"] or "#mc=" not in direct["link"]:
                        failures.append(f"直接生成后完成条残留：{direct}")
                else:
                    ep.evaluate("document.querySelector('[data-pack=\"custom\"]').click()")
                    ep.wait_for_timeout(420)
                    custom = ep.evaluate(r"""() => ({
                      dockVis:document.getElementById('mochiCompleteDock').checkVisibility(),
                      editor:!!document.getElementById('mochiE0')})""")
                    if custom["dockVis"] or not custom["editor"]:
                        failures.append(f"自写题模式完成条残留：{custom}")
                ectx.close()

            rctx = browser.new_context(
                viewport={"width": 320, "height": 568}, reduced_motion="reduce",
                service_workers="block", timezone_id="Asia/Shanghai")
            rctx.add_init_script(expanded_seed())
            rp = rctx.new_page()
            rp.goto(base + "/?view=mochi", wait_until="domcontentloaded")
            rp.wait_for_selector("#mochiQ0 .mc-opt", timeout=10000)
            answer_five(rp)
            anim = rp.evaluate(
                "getComputedStyle(document.getElementById('mochiCompleteDock')).animationName")
            if anim != "none":
                failures.append(f"reduced-motion 完成条动画未停用：{anim}")
            rctx.close()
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
        print("probe_round95_mochi_completion_bridge FAIL")
        for f in failures:
            print(" -", f)
        return 1
    print("probe_round95_mochi_completion_bridge PASS desktop/mobile/narrow/dark/host/guest/reduced")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
