#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""probe_round212_hehun_known_self.py — 第212轮合婚已知信息自动化回归。

判据：
1. 已建档常态：与 me 完全一致的「我」侧收成原生 details 摘要，TA 四格仍直出；
   摘要有 44px 触控、真实日期/性别、无障碍“修改我的生日”标签，主 CTA 显著上移。
2. 点「改」展开原 fieldset，手改后摘要跟随当前值且不再自动收起。
3. 无档案/首访不新增摘要层，原两组八格 geometry 不变。
4. 隐藏值若异常，提交校验会展开 details、聚焦出错字段；真实提交仍出合拍结果。
5. 邀请链按 B 侧=受邀者本人收摘要，不把发起人/受邀者身份搞反。

退出码：0 全绿；1 有回归；2 环境不可用。
"""
from __future__ import annotations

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


def seed_profile(theme: str = "") -> str:
    js = (
        "localStorage.setItem('xmguest','1');"
        "localStorage.setItem('welcomed','1');"
        "localStorage.setItem('me',JSON.stringify({y:1995,m:5,d:20,h:9,g:'女',n:'阿雪'}));"
    )
    if theme:
        js += "localStorage.setItem('uiTheme','" + theme + "');"
    return js


def seed_guest() -> str:
    return "localStorage.setItem('xmguest','1');localStorage.setItem('welcomed','1');localStorage.removeItem('me');"


AUDIT = r"""() => {
  const q=s=>document.querySelector(s), qa=s=>[...document.querySelectorAll(s)];
  const R=e=>{if(!e)return null;const r=e.getBoundingClientRect();
    return{y:r.y,b:r.bottom,h:r.height,w:r.width,vis:e.checkVisibility()}};
  const nav=(q('.bottom-nav')||{getBoundingClientRect:()=>({top:innerHeight})}).getBoundingClientRect().top;
  /* 测“表单首层”复杂度，不测用户已存 CP 数量——hhFavRow 是 R39 有意
   * 保留的低频回看区，芯片多少取决于用户档案，不能让表单判据漂移。 */
  const ctr=qa('#view-hehun button,#view-hehun input,#view-hehun select,#view-hehun summary')
    .filter(e=>{const r=e.getBoundingClientRect();return !e.closest('#hhFavRow')&&e.checkVisibility()&&r.bottom>0&&r.top<nav});
  const det=q('#hhSelfCompact');
  return {
    ox:document.documentElement.scrollWidth-innerWidth,
    det:det?{open:det.open,r:R(det),text:(det.querySelector('.hh-self-data')||{}).textContent||'',
      summaryText:(det.querySelector('summary')||{}).innerText||'',
      aria:(det.querySelector('summary')||{}).getAttribute?.('aria-label')||'',
      containsLegend:(det.querySelector('.hh-person legend')||{}).textContent||''}:null,
    people:qa('.hh-person').map(fs=>({legend:(fs.querySelector('legend')||{}).textContent||'',r:R(fs),
      visibleControls:[...fs.querySelectorAll('input,select')].filter(e=>e.checkVisibility()).length})),
    visiblePersonControls:qa('.hh-person input,.hh-person select').filter(e=>e.checkVisibility()).length,
    controls:ctr.length, submit:R(q('#hhSubmit')), more:R(q('.hh-more')), navY:nav
  };
}"""


def main() -> int:
    try:
        from playwright.sync_api import sync_playwright
    except ImportError:
        print("probe_round212_hehun_known_self SKIP-ENV: playwright 未安装")
        return 2
    try:
        srv, base = start_server()
    except Exception as exc:
        print("probe_round212_hehun_known_self SKIP-ENV:", exc)
        return 2
    failures: list[str] = []
    try:
        with sync_playwright() as pw:
            browser = pw.chromium.launch()
            profile_submit_y = None
            guest_submit_y = None

            for label, vp, theme in (
                ("mobile390", {"width": 390, "height": 844}, ""),
                ("narrow320dark", {"width": 320, "height": 700}, "dark"),
            ):
                ctx = browser.new_context(viewport=vp, is_mobile=True, has_touch=True)
                ctx.add_init_script(seed_profile(theme))
                page = ctx.new_page()
                errors: list[str] = []
                page.on("pageerror", lambda e: errors.append(str(e)))
                page.goto(base + "/?view=hehun", wait_until="domcontentloaded")
                page.wait_for_selector("#hhSubmit", timeout=10000)
                page.wait_for_timeout(1000)
                d = page.evaluate(AUDIT)
                print(label, "round212 collapsed", json.dumps(d, ensure_ascii=False))
                if errors:
                    failures.append(label + " JS 错误：" + " | ".join(errors[:2]))
                if d["ox"] > 0:
                    failures.append(f"{label} 横向溢出：{d['ox']}")
                if not d["det"] or d["det"]["open"] or d["det"]["containsLegend"] != "我":
                    failures.append(f"{label} 我侧未收成摘要：{d['det']}")
                else:
                    if d["det"]["r"]["h"] < 44 or not d["det"]["r"]["vis"]:
                        failures.append(f"{label} 摘要触控/可见性回归：{d['det']}")
                    if d["det"]["text"] != "1995年5月20日 · 女" or \
                            not d["det"]["aria"].startswith("修改我的生日"):
                        failures.append(f"{label} 摘要事实/无障碍标签错：{d['det']}")
                if len(d["people"]) != 2 or d["people"][0]["r"]["vis"] or \
                        not d["people"][1]["r"]["vis"] or d["visiblePersonControls"] != 4:
                    failures.append(f"{label} 已建档仍露出我侧/TA侧异常：{d['people']} {d['visiblePersonControls']}")
                if d["controls"] != 9:
                    failures.append(f"{label} 首层控件数应为9：{d['controls']}")
                if label == "mobile390":
                    profile_submit_y = d["submit"]["y"]
                    if d["submit"]["y"] > 440:
                        failures.append(f"{label} 主 CTA 上移不足：{d['submit']}")
                page.click("#hhSelfCompact summary")
                page.wait_for_timeout(180)
                opened = page.evaluate("""() => ({open:hhSelfCompact.open,
                  vis:hh_a_year.checkVisibility(),focus:document.activeElement.tagName})""")
                if not opened["open"] or not opened["vis"] or opened["focus"] != "SUMMARY":
                    failures.append(f"{label} 点改未展开原字段：{opened}")
                page.fill("#hh_a_year", "1994")
                page.wait_for_timeout(120)
                edited = page.evaluate("""() => ({open:hhSelfCompact.open,
                  text:document.querySelector('.hh-self-data').textContent})""")
                if not edited["open"] or "1994年" not in edited["text"]:
                    failures.append(f"{label} 手改后摘要/展开状态错误：{edited}")
                ctx.close()

            # 首访/无档案：不新增摘要层，仍是原两组八格。
            ctx = browser.new_context(viewport={"width": 390, "height": 844}, is_mobile=True, has_touch=True)
            ctx.add_init_script(seed_guest())
            page = ctx.new_page()
            page.goto(base + "/?view=hehun", wait_until="domcontentloaded")
            page.wait_for_selector("#hhSubmit", timeout=10000)
            page.wait_for_timeout(900)
            g = page.evaluate(AUDIT)
            print("guest390 round212", json.dumps(g, ensure_ascii=False))
            guest_submit_y = g["submit"]["y"]
            if g["det"] is not None or g["visiblePersonControls"] != 8 or g["controls"] != 12:
                failures.append(f"guest 首访表单被误收：det={g['det']} controls={g['controls']} visible={g['visiblePersonControls']}")
            if profile_submit_y is not None and profile_submit_y > guest_submit_y - 45:
                failures.append(f"已建档主 CTA 未显著上移：profile={profile_submit_y} guest={guest_submit_y}")
            ctx.close()

            # 历法口径：收起后用户在选填抽屉把“我”改成农历，隐藏的年月日
            # 语义已经不等同档案，必须立即展开；手动再关也不能把错口径藏起来。
            ctx = browser.new_context(viewport={"width": 390, "height": 844}, is_mobile=True, has_touch=True)
            ctx.add_init_script(seed_profile())
            page = ctx.new_page()
            page.goto(base + "/?view=hehun", wait_until="domcontentloaded")
            page.wait_for_selector("#hhSubmit", timeout=10000)
            page.wait_for_timeout(900)
            if not page.evaluate("() => !!(hhSelfCompact && !hhSelfCompact.open)"):
                failures.append("历法用例前置摘要未收起")
            page.evaluate("document.querySelector('.hh-more').open=true")
            page.select_option("#hh_a_cal", "lunar")
            page.wait_for_timeout(180)
            cal = page.evaluate("""() => ({open:hhSelfCompact.open,
              vis:hh_a_year.checkVisibility(),leapHidden:f_hh_a_leap.hidden})""")
            if not cal["open"] or not cal["vis"] or cal["leapHidden"]:
                failures.append(f"改农历口径未展开我侧/闰月行：{cal}")
            page.evaluate("hhSelfCompact.open=false")
            page.wait_for_timeout(100)
            if not page.evaluate("hhSelfCompact.open"):
                failures.append("农历口径不一致时仍可手动藏起我侧")
            ctx.close()

            # 校验兜底：即使隐藏值异常，错误也必须展开并聚焦原字段。
            ctx = browser.new_context(viewport={"width": 390, "height": 844}, is_mobile=True, has_touch=True)
            ctx.add_init_script(seed_profile())
            page = ctx.new_page()
            page.goto(base + "/?view=hehun", wait_until="domcontentloaded")
            page.wait_for_selector("#hhSubmit", timeout=10000)
            page.wait_for_timeout(900)
            page.evaluate("hh_a_year.value=''; hhSelfCompact.open=false")
            page.click("#hhSubmit")
            page.wait_for_timeout(400)
            val = page.evaluate("""() => ({open:hhSelfCompact.open,
              active:document.activeElement.id,vis:hh_a_year.checkVisibility(),
              err:(document.querySelector('#hh_a_year_err')||{}).textContent||''})""")
            if not val["open"] or val["active"] != "hh_a_year" or not val["vis"] or "出生年" not in val["err"]:
                failures.append(f"隐藏值校验未展开聚焦：{val}")
            ctx.close()

            # 真实提交：收起状态不减少任何 payload 能力。
            ctx = browser.new_context(viewport={"width": 390, "height": 844}, is_mobile=True, has_touch=True)
            ctx.add_init_script(seed_profile())
            page = ctx.new_page()
            page.goto(base + "/?view=hehun", wait_until="domcontentloaded")
            page.wait_for_selector("#hhSubmit", timeout=10000)
            page.wait_for_timeout(900)
            page.fill("#hh_b_year", "1992")
            page.fill("#hh_b_month", "8")
            page.fill("#hh_b_day", "20")
            page.select_option("#hh_b_gender", "男")
            page.click("#hhSubmit")
            page.wait_for_selector("#hhResult .hh-gauge", timeout=15000)
            done = page.evaluate("""() => ({gauge:!!document.querySelector('#hhResult .hh-gauge'),
              partner:JSON.parse(localStorage.getItem('me:partner')||'null')})""")
            if not done["gauge"] or not done["partner"] or done["partner"].get("y") != 1992:
                failures.append(f"收起状态提交/TA落档回归：{done}")
            ctx.close()

            # 邀请链：A=发起人，B=受邀者本人；摘要必须包 B 侧。
            ctx = browser.new_context(viewport={"width": 390, "height": 844}, is_mobile=True, has_touch=True)
            ctx.add_init_script(seed_profile())
            page = ctx.new_page()
            page.goto(base + "/?view=hehun&invite=1&ay=1992&am=8&ad=20&ag=%E7%94%B7", wait_until="domcontentloaded")
            page.wait_for_selector("#hhSubmit", timeout=10000)
            page.wait_for_timeout(1100)
            inv = page.evaluate(AUDIT)
            print("invite390 round212", json.dumps(inv, ensure_ascii=False))
            if not inv["det"] or inv["det"]["containsLegend"] != "TA" or \
                    not inv["people"][0]["r"]["vis"] or inv["people"][1]["r"]["vis"]:
                failures.append(f"邀请链摘要侧错误：{inv}")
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
        print("probe_round212_hehun_known_self FAIL")
        for f in failures:
            print(" -", f)
        return 1
    print("probe_round212_hehun_known_self PASS profile/guest/edit/validation/submit/invite mobile+dark")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
