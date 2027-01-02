#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""R201 页内带路落点提示回归。

判据：
1. 「顺手记个心情」点击后真实展开手账、滚动到心情行；整行有
   scroll-target-hit、3px 描边与「↓ 心情在这里」伪元素箭头，首枚心情钮
   仍接住焦点；提示约 1.65s 后撤掉。
2. 目标藏在闭合 details 里时，共用助手沿祖先链展开，不允许带到隐形内容。
3. reduced-motion 下不播闪光动画，但仍保留静态落点证据。
4. 主要带路入口（聊天路标/生日/解签/许愿/小惊喜卡/回看）必须接同一个
   _flashScrollTarget，而不是各写各的一次性样式。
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

SEED = """
const d=new Date(),iso=d.getFullYear()+'-'+String(d.getMonth()+1).padStart(2,'0')+'-'+String(d.getDate()).padStart(2,'0');
localStorage.setItem('xmguest','1');
localStorage.setItem('welcomed','1');
localStorage.setItem('birthdayGifted','1');
localStorage.setItem('dailyRevealed:'+iso,'1');
localStorage.setItem('checkin:'+iso,'摸鱼运');
"""

MOOD_STATE = r"""() => {
  const mr=document.getElementById('moodRow');
  if (!mr) return {missing:true};
  const cs=getComputedStyle(mr), af=getComputedStyle(mr,'::after');
  const r=mr.getBoundingClientRect();
  return {
    missing:false,
    journalOpen:!!document.getElementById('dailyJournal')?.open,
    cls:mr.className,
    cue:mr.getAttribute('data-scroll-cue'),
    outlineWidth:cs.outlineWidth,
    outlineStyle:cs.outlineStyle,
    animation:cs.animationName,
    afterContent:af.content,
    afterDisplay:af.display,
    afterBg:af.backgroundColor,
    afterAnimation:af.animationName,
    visible:mr.checkVisibility(),
    rect:{top:+r.top.toFixed(1),bottom:+r.bottom.toFixed(1),height:+r.height.toFixed(1)},
    focusCls:(document.activeElement&&document.activeElement.className)||'',
    focusTag:(document.activeElement&&document.activeElement.tagName)||'',
    ox:document.documentElement.scrollWidth-innerWidth
  };
}"""


def open_seeded(browser, base, width=390, height=700, reduced=False, dark=False):
    ctx = browser.new_context(
        viewport={"width": width, "height": height},
        reduced_motion=("reduce" if reduced else None),
        color_scheme=("dark" if dark else "light"),
        locale="zh-CN", timezone_id="Asia/Shanghai")
    ctx.add_init_script(SEED)
    page = ctx.new_page()
    errors = []
    page.on("pageerror", lambda exc: errors.append(str(exc)))
    page.goto(base + "/", wait_until="load", timeout=25000)
    page.wait_for_selector("#ckMoodNext", timeout=12000)
    return ctx, page, errors


def main() -> int:
    failures = []
    app_src = open(os.path.join(ROOT, "web/static/app.js"), encoding="utf-8").read()
    css_src = open(os.path.join(ROOT, "web/static/styles.css"), encoding="utf-8").read()
    static_needles = [
        "function _flashScrollTarget(target, cue, hostSel, ensureVisible)",
        "host.closest ? host.closest('details') : null",
        "_flashScrollTarget(_mr110, '↓ 心情在这里', null, true)",
        "_flashScrollTarget(_mr, '↓ 心情在这里', null, true)",
        "_flashScrollTarget(_ask, '↓ 生日填在这里')",
        "_flashScrollTarget(_tgt, '↓ 在这里')",
        "_flashScrollTarget(sc, '↓ 解签在这里')",
        "_flashScrollTarget(w, '↓ 许愿瓶在这里')",
        "_flashScrollTarget(host, '↓ 回看在这里')",
    ]
    for needle in static_needles:
        if needle not in app_src:
            failures.append(f"静态接线索引缺失：{needle}")
    for needle in [
            ".scroll-target-hit", ".scroll-target-cue-in::after",
            "content:attr(data-scroll-cue)",
            "@keyframes scrollTargetGlow", "prefers-reduced-motion:reduce"]:
        if needle not in css_src:
            failures.append(f"落点提示 CSS 缺失：{needle}")
    if app_src.count("_flashScrollTarget(") < 12:
        failures.append("带路入口覆盖不足：_flashScrollTarget 调用少于 12 处")

    srv = None
    try:
        from playwright.sync_api import sync_playwright
        srv, base = start_server()
        with sync_playwright() as pw:
            browser = pw.chromium.launch()

            for label, width, dark in [("mobile390", 390, False), ("narrow320dark", 320, True)]:
                ctx, page, errors = open_seeded(browser, base, width=width, dark=dark)
                page.click("#ckMoodNext")
                page.wait_for_timeout(550)
                st = page.evaluate(MOOD_STATE)
                print(label, json.dumps(st, ensure_ascii=False))
                if errors:
                    failures.append(f"{label} JS错误：{errors[:2]}")
                if st.get("missing") or not st["journalOpen"] or not st["visible"]:
                    failures.append(f"{label} 心情行未真实展开/可见：{st}")
                if "scroll-target-hit" not in st["cls"] or st["cue"] != "↓ 心情在这里":
                    failures.append(f"{label} 落点提示类/箭头缺失：{st}")
                if st["outlineWidth"] != "3px" or st["outlineStyle"] != "solid":
                    failures.append(f"{label} 落点描边不可见：{st}")
                if "心情在这里" not in st["afterContent"] or st["afterDisplay"] == "none":
                    failures.append(f"{label} 伪元素箭头未渲染：{st}")
                if "mood-b" not in st["focusCls"]:
                    failures.append(f"{label} 焦点未交给心情钮：{st}")
                if st["ox"] != 0:
                    failures.append(f"{label} 横向溢出：{st['ox']}")
                # 箭头在目标上方 31px；目标若被滚到视口顶，标签也必须仍在屏内。
                if st["rect"]["top"] - 31 < -2:
                    failures.append(f"{label} 箭头落点被裁出视口：{st['rect']}")
                page.wait_for_timeout(1500)
                later = page.evaluate("() => document.getElementById('moodRow')?.className || ''")
                geom = page.evaluate("""() => {
                  const b=document.querySelector('#moodRow .mood-b');
                  const nav=document.querySelector('.bottom-nav');
                  if (!b || !nav) return {missing:true};
                  const br=b.getBoundingClientRect(), nr=nav.getBoundingClientRect();
                  return {missing:false, buttonBottom:+br.bottom.toFixed(1), navTop:+nr.top.toFixed(1)};
                }""")
                print(label + "-later", later, json.dumps(geom, ensure_ascii=False))
                if "scroll-target-hit" in later or "scroll-target-pos" in later:
                    failures.append(f"{label} 落点提示未按时撤掉：{later}")
                if geom.get("missing") or geom["buttonBottom"] >= geom["navTop"] - 2:
                    failures.append(f"{label} 首枚心情钮最终仍未完整露出：{geom}")
                ctx.close()

            # 隐藏 details 目标：助手自己沿祖先链展开，不许把用户送到隐形内容。
            ctx, page, errors = open_seeded(browser, base)
            hidden = page.evaluate("""() => {
              const w=document.querySelector('#dailyCheckin .ck-wish');
              if (!w) return {missing:true};
              const journal=document.querySelector('#dailyCheckin .ck-journal');
              const before={journal:!!journal?.open,wish:w.open};
              _flashScrollTarget(w,'↓ 许愿瓶在这里');
              return {missing:false,before,
                after:{journal:!!journal?.open,wish:w.open,cls:w.className,cue:w.getAttribute('data-scroll-cue'),visible:w.checkVisibility()}};
            }""")
            print("hidden-details", json.dumps(hidden, ensure_ascii=False))
            if hidden.get("missing"):
                failures.append("许愿瓶目标缺失，无法验证 details 展开")
            elif not (hidden["after"]["journal"] and hidden["after"]["wish"] and
                      hidden["after"]["visible"] and "scroll-target-hit" in hidden["after"]["cls"]):
                failures.append(f"闭合 details 目标未展开/未标记：{hidden}")
            clipped = page.evaluate("""() => {
              const host=document.getElementById('dailyCard');
              if (!host) return {missing:true};
              _flashScrollTarget(host,'↓ 打卡在这里');
              const af=getComputedStyle(host,'::after');
              return {missing:false,cls:host.className,overflow:getComputedStyle(host).overflow,
                top:af.top,content:af.content};
            }""")
            print("clipped-host", json.dumps(clipped, ensure_ascii=False))
            if clipped.get("missing") or "scroll-target-cue-in" not in clipped["cls"] or clipped["top"] != "6px":
                failures.append(f"overflow:hidden 卡片箭头仍会被裁掉：{clipped}")
            ctx.close()

            # reduced-motion：动画关闭，落点证据仍出现。
            ctx, page, errors = open_seeded(browser, base, reduced=True)
            page.click("#ckMoodNext")
            page.wait_for_timeout(350)
            st = page.evaluate(MOOD_STATE)
            print("reduced-motion", json.dumps(st, ensure_ascii=False))
            if "scroll-target-hit" not in st["cls"] or st["animation"] != "none" or st["afterAnimation"] != "none":
                failures.append(f"reduced-motion 未禁用闪光动画或落点缺失：{st}")
            ctx.close()
            browser.close()
    except Exception as exc:
        failures.append(f"浏览器验证异常：{exc!r}")
    finally:
        if srv is not None:
            try:
                srv.terminate()
                srv.wait(timeout=5)
            except Exception:
                try:
                    srv.kill()
                except Exception:
                    pass

    if failures:
        print("probe_round201_scroll_target_cue FAIL")
        for f in failures:
            print("-", f)
        return 1
    print("probe_round201_scroll_target_cue PASS")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
