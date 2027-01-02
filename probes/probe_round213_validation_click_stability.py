#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""probe_round213_validation_click_stability.py — 第213轮校验/点击稳定性回归。

判据：
1. 桃花/八字/合婚已有结果后把数字改错，第一次点提交就必须送达按钮；
   不需要第二下。错误同时出现在结果顶部和字段旁，旧结果卡保留并聚焦错格。
2. 用户一开始修正，字段错误和结果顶部副本立即撤掉；第一次有效点击能真实重算。
3. 指针路径的失焦校验不再抢在 click 前改布局；键盘 Tab 路径仍即时提示。
4. 合婚选填抽屉里的时辰错误仍会展开抽屉并聚焦。

退出码：0 全绿；1 有回归；2 环境不可用。
"""
from __future__ import annotations

import json
import os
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

from probes.probe_round126_progressive_account import start_server  # noqa: E402


def wait_true(page, js: str, timeout_ms: int = 15000) -> bool:
    deadline = time.time() + timeout_ms / 1000
    while time.time() < deadline:
        try:
            if page.evaluate(js):
                return True
        except Exception:
            pass
        page.wait_for_timeout(180)
    return False


def install_hit_log(page) -> None:
    page.evaluate("""() => {
      window.__hits = [];
      if (!window.__hitLog213) {
        window.__hitLog213 = true;
        document.addEventListener('click', e => {
          const b = e.target && e.target.closest ? e.target.closest('button') : null;
          window.__hits.push({
            raw: (e.target && (e.target.id || e.target.className || e.target.tagName)) || '',
            btn: b ? (b.id || b.textContent.trim()) : ''
          });
        }, true);
      }
    }""")


def hit_state(page, result_sel: str, err_id: str) -> dict:
    return page.evaluate("""([resultSel, errId]) => ({
      hits: window.__hits || [],
      fails: document.querySelectorAll(resultSel + ' .fail-line').length,
      err: (document.getElementById(errId) || {}).textContent || '',
      active: document.activeElement && document.activeElement.id,
      invalid: (document.getElementById(errId.replace(/_err$/, '')) || {}).getAttribute ?
        document.getElementById(errId.replace(/_err$/, '')).getAttribute('aria-invalid') : null
    })""", [result_sel, err_id])


def main() -> int:
    try:
        from playwright.sync_api import sync_playwright
    except ImportError:
        print("probe_round213_validation_click_stability SKIP-ENV: playwright 未安装")
        return 2
    try:
        srv, base = start_server()
    except Exception as exc:
        print("probe_round213_validation_click_stability SKIP-ENV:", exc)
        return 2
    failures: list[str] = []
    try:
        with sync_playwright() as pw:
            browser = pw.chromium.launch()
            ctx = browser.new_context(
                viewport={"width": 390, "height": 844}, is_mobile=True, has_touch=True)
            ctx.add_init_script(
                "localStorage.setItem('xmguest','1');"
                "localStorage.setItem('welcomed','1');"
                "localStorage.setItem('me',JSON.stringify({y:1995,m:5,d:20,h:9,g:'女',n:'阿雪'}));")
            page = ctx.new_page()
            errors: list[str] = []
            page.on("pageerror", lambda e: errors.append(str(e)))
            page.goto(base + "/?view=taohua", wait_until="domcontentloaded")
            page.wait_for_selector("#thSubmit", timeout=10000)
            page.wait_for_timeout(1200)
            install_hit_log(page)

            # 桃花：先出真实旧结果，再把选填时辰改错。第一次点击必须送达。
            page.click("#thSubmit")
            if not wait_true(page, "() => !!document.querySelector('#thResult .warm-wrap')"):
                failures.append("桃花首轮结果未生成")
            page.evaluate("document.querySelector('#thMore').open=true")
            page.fill("#th_hour", "25")
            page.evaluate("window.__hits=[]")
            page.locator("#thSubmit").tap()
            page.wait_for_timeout(650)
            th = hit_state(page, "#thResult", "th_hour_err")
            th["warm"] = page.evaluate("document.querySelectorAll('#thResult .warm-wrap').length")
            th["drawerOpen"] = page.evaluate("document.querySelector('#thMore').open")
            print("taohua first invalid click", json.dumps(th, ensure_ascii=False))
            if not th["hits"] or th["hits"][-1]["btn"] != "thSubmit":
                failures.append(f"桃花第一次提交点击未送达按钮：{th['hits']}")
            if th["fails"] != 1 or "0–23" not in th["err"] or th["active"] != "th_hour":
                failures.append(f"桃花一次点击校验双位置/焦点回归：{th}")
            if th["warm"] < 1 or not th["drawerOpen"]:
                failures.append(f"桃花校验覆盖旧结果或未展开抽屉：{th}")

            # 修正输入：错误双位置即时撤销；第一次有效点击真实重算。
            page.fill("#th_hour", "19")
            page.wait_for_timeout(180)
            fixed = hit_state(page, "#thResult", "th_hour_err")
            if fixed["fails"] != 0 or fixed["err"]:
                failures.append(f"桃花修正后错误副本未撤销：{fixed}")
            page.evaluate("window.__hits=[]")
            with page.expect_response(
                lambda r: r.request.method == "POST" and r.url.rstrip("/").endswith("/api/taohua"),
                timeout=15000) as th_resp:
                page.click("#thSubmit")
            if not th_resp.value.ok:
                failures.append(f"桃花修正后第一次有效提交接口失败：{th_resp.value.status}")
            if not wait_true(page, "() => !!document.querySelector('#thResult .warm-wrap')"):
                failures.append("桃花修正后第一次有效提交未重算")

            # 键盘 Tab 失焦仍即时报；不因为指针延迟策略变成迟迟不报。
            page.wait_for_timeout(1000)
            page.evaluate("document.querySelector('#thMore').open=true")
            page.fill("#th_hour", "25")
            page.keyboard.press("Tab")
            page.wait_for_timeout(160)
            if "0–23" not in page.evaluate(
                    "(document.getElementById('th_hour_err')||{}).textContent||''"):
                failures.append("键盘 Tab 失焦校验不再即时")

            # 指针点下一个控件：错误行等 click 后再插，焦点/触点不应错位。
            page.fill("#th_hour", "19")
            page.wait_for_timeout(80)
            page.fill("#th_hour", "25")
            page.evaluate("window.__hits=[]")
            page.locator("#th_cal").tap()
            page.wait_for_timeout(560)
            cross = page.evaluate("""() => ({
              hits: window.__hits || [], active: document.activeElement.id,
              err: (document.getElementById('th_hour_err')||{}).textContent || ''
            })""")
            print("taohua cross-field tap", json.dumps(cross, ensure_ascii=False))
            if not cross["hits"] or cross["hits"][-1]["raw"] != "th_cal" or                     cross["active"] != "th_cal" or "0–23" not in cross["err"]:
                failures.append(f"指针跨控件失焦校验错位：{cross}")

            # 八字：出生年在主表单，错误行最容易把提交钮推走；第一次点击必须命中。
            page.evaluate("showView('bazi')")
            page.wait_for_timeout(300)
            page.click("#submit")
            if not wait_true(page, "() => document.querySelector('#result').children.length > 0"):
                failures.append("八字首轮结果未生成")
            page.fill("#year", "25")
            page.evaluate("window.__hits=[]")
            page.click("#submit")
            page.wait_for_timeout(650)
            bz = hit_state(page, "#result", "year_err")
            print("bazi first invalid click", json.dumps(bz, ensure_ascii=False))
            if not bz["hits"] or bz["hits"][-1]["btn"] != "submit":
                failures.append(f"八字第一次提交点击未送达按钮：{bz['hits']}")
            if bz["fails"] != 1 or "1900–2100" not in bz["err"] or bz["active"] != "year":
                failures.append(f"八字一次点击校验双位置/焦点回归：{bz}")

            # 合婚：TA 时辰在选填抽屉；一次点击后错误展开抽屉并聚焦。
            page.evaluate("showView('hehun')")
            page.wait_for_timeout(350)
            page.fill("#hh_b_year", "1992")
            page.fill("#hh_b_month", "8")
            page.fill("#hh_b_day", "20")
            page.select_option("#hh_b_gender", "男")
            page.click("#hhSubmit")
            if not wait_true(page, "() => !!document.querySelector('#hhResult .hh-gauge')"):
                failures.append("合婚首轮结果未生成")
            page.evaluate("document.querySelector('.hh-more').open=true")
            page.fill("#hh_b_hour", "25")
            page.evaluate("window.__hits=[]")
            page.click("#hhSubmit")
            page.wait_for_timeout(650)
            hh = hit_state(page, "#hhResult", "hh_b_hour_err")
            hh["drawerOpen"] = page.evaluate("document.querySelector('.hh-more').open")
            print("hehun first invalid click", json.dumps(hh, ensure_ascii=False))
            if not hh["hits"] or hh["hits"][-1]["btn"] != "hhSubmit":
                failures.append(f"合婚第一次提交点击未送达按钮：{hh['hits']}")
            if hh["fails"] != 1 or "0–23" not in hh["err"] or \
                    hh["active"] != "hh_b_hour" or not hh["drawerOpen"]:
                failures.append(f"合婚抽屉错误展开/双位置/焦点回归：{hh}")

            if errors:
                failures.append("页面运行错误：" + " | ".join(errors[:3]))
            ctx.close()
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
        print("probe_round213_validation_click_stability FAIL")
        for f in failures:
            print(" -", f)
        return 1
    print("probe_round213_validation_click_stability PASS taohua/bazi/hehun first-click validation")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
