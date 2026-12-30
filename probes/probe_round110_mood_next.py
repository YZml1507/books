#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""R110 抽卡后心情接续回归。

判据：
1. 未抽卡时不出现心情接续钮；抽卡后且今日未记心情时，按钮在
   `#checkinFx` 奖励上下文内可见，44px 触控，手机端完整落在底部导航前。
2. 点击接续钮不复制第二套心情控件：展开 `#dailyJournal`，以最小滚动
   露出真实 `#moodRow` 的第一枚按钮并聚焦；reduced-motion 用 auto。
3. 选择心情仍写同一个 `mood:<today>` 键，选中态/卡内回执出现，接续钮
   即时退场；跨 tab 同键写入、刷新后都不再重复催促。手账/心情历仍默认收口。
"""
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
    "window.__siv=[];window.__sby=[];"
    "window.__oldScrollBy=window.scrollBy.bind(window);"
    "window.scrollBy=function(o){"
    "if(o&&typeof o.top==='number')window.__sby.push(o);"
    "return window.__oldScrollBy(o);};"
    "window.__oldSiv=Element.prototype.scrollIntoView;"
    "Element.prototype.scrollIntoView=function(o){"
    "window.__siv.push(o===undefined?'default':(typeof o==='object'?{behavior:o.behavior||'auto',block:o.block||'center'}:o));"
    "return window.__oldSiv.apply(this,arguments);};"
)

VPS = [
    ("narrow320", {"width": 320, "height": 568}, "", "no-preference", "smooth"),
    ("mobile390", {"width": 390, "height": 700}, "", "no-preference", "smooth"),
    ("desktop1280", {"width": 1280, "height": 800}, "", "no-preference", "smooth"),
    ("dark390", {"width": 390, "height": 700}, "dark", "no-preference", "smooth"),
    ("reduced320", {"width": 320, "height": 568}, "", "reduce", "auto"),
]

AUDIT = r"""() => {
  const q=s=>document.querySelector(s);
  const R=e=>{if(!e)return null;const r=e.getBoundingClientRect();return{x:+r.x.toFixed(1),y:+r.y.toFixed(1),r:+r.right.toFixed(1),b:+r.bottom.toFixed(1),h:+r.height.toFixed(1),w:+r.width.toFixed(1),vis:e.checkVisibility()}};
  const nav=q('.bottom-nav'), navOn=nav&&getComputedStyle(nav).display!=='none';
  const btn=q('#ckMoodNext'), fx=q('#checkinFx'), mr=q('#moodRow'), mb=q('#moodRow .mood-b');
  return {
    ox:document.documentElement.scrollWidth-document.documentElement.clientWidth,
    scrollY:+window.scrollY.toFixed(1), innerH:window.innerHeight,
    navTop:navOn?+nav.getBoundingClientRect().top.toFixed(1):null,
    btn:btn?{...R(btn),txt:btn.innerText,hidden:btn.hidden,inFx:!!btn.closest('#checkinFx'),aria:btn.getAttribute('aria-label')}:null,
    fx:fx?{...R(fx),txt:fx.innerText}:null,
    djOpen:!!(q('#dailyJournal')&&q('#dailyJournal').open),
    moodInJournal:!!(mr&&mr.closest('#djTodayBody')),
    mood:mr?R(mr):null,
    moodBtn:mb?{...R(mb),focused:document.activeElement===mb,on:mb.classList.contains('on'),pressed:mb.getAttribute('aria-pressed')}:null,
    moodHistoryOpen:!!(q('#moodHistory')&&q('#moodHistory').open),
    ans:(q('#moodAns')||{textContent:'',hidden:true}).textContent,
    ansHidden:!!(q('#moodAns')&&q('#moodAns').hidden),
    siv:window.__siv||[],
    sby:window.__sby||[],
    errors:[]
  };
}"""


def seed(theme="", extra=""):
    js = extra
    if theme:
        js += "localStorage.setItem('uiTheme','%s');" % theme
    return js


def poll(page, expr, timeout_ms=6000):
    deadline = time.time() + timeout_ms / 1000
    while time.time() < deadline:
        try:
            if page.evaluate(expr):
                return True
        except Exception:
            pass
        page.wait_for_timeout(80)
    return False


def open_and_pick(page):
    page.wait_for_selector(".daily-cover.mini", timeout=10000)
    if not poll(page, "!!window.__dailyCoverCleanup"):
        raise RuntimeError("cover bindings not ready")
    page.evaluate("document.querySelector('.daily-cover.mini').click()")
    page.wait_for_selector(".checkin-opt", timeout=10000)


def main() -> int:
    try:
        from playwright.sync_api import sync_playwright
    except ImportError:
        print("probe_round110_mood_next SKIP-ENV: playwright 未安装")
        return 2
    app_port = next((p for p in range(9860, 9895) if free_port(p)), None)
    if app_port is None:
        print("probe_round110_mood_next SKIP-ENV: 无空闲端口")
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
            print("probe_round110_mood_next SKIP-ENV: 服务未就绪")
            return 2
        base = f"http://127.0.0.1:{app_port}"

        with sync_playwright() as pw:
            browser = pw.chromium.launch()
            for label, vp, theme, motion, want_behavior in VPS:
                ctx = browser.new_context(
                    viewport=vp, service_workers="block", reduced_motion=motion,
                    timezone_id="Asia/Shanghai", locale="zh-CN")
                ctx.add_init_script(seed(theme, SEED_MINI))
                page = ctx.new_page()
                errors: list[str] = []
                page.on("pageerror", lambda e: errors.append(str(e)))
                page.goto(base + "/", wait_until="domcontentloaded")
                try:
                    open_and_pick(page)
                except Exception as exc:
                    failures.append(f"{label} 打开礼物/签到准备失败：{exc}")
                    ctx.close()
                    continue
                before = page.evaluate(AUDIT)
                if before["btn"] is not None:
                    failures.append(f"{label} 未抽卡就出现心情接续钮：{before['btn']}")
                if before["djOpen"]:
                    failures.append(f"{label} 未点接续钮手账已被摊开：{before}")
                if not before["moodInJournal"]:
                    failures.append(f"{label} 真实心情行不在手账收纳层：{before}")

                page.evaluate("document.querySelector('.checkin-opt').click()")
                page.wait_for_selector("#ckMoodNext", timeout=10000)
                page.wait_for_timeout(2800 if motion != "reduce" else 1400)
                mid = page.evaluate(AUDIT)
                print(label + "-picked", json.dumps(mid, ensure_ascii=False))
                if errors:
                    failures.append(f"{label} JS错误：{errors[:2]}")
                if mid["ox"] > 0:
                    failures.append(f"{label} 横向溢出 {mid['ox']}")
                btn = mid["btn"]
                if not btn or not btn["vis"] or not btn["inFx"]:
                    failures.append(f"{label} 抽卡后接续钮不在可见奖励区：{btn}")
                else:
                    if btn["h"] < 44 or "顺手记个心情" not in btn["txt"]:
                        failures.append(f"{label} 接续钮触控/文案错误：{btn}")
                    limit = mid["navTop"] if mid["navTop"] is not None else mid["innerH"]
                    if btn["b"] > limit - 2 or btn["y"] < -1:
                        failures.append(f"{label} 接续钮未完整落在底部导航/视口前：btn={btn} limit={limit}")
                if mid["djOpen"]:
                    failures.append(f"{label} 抽卡后手账被自动摊开：{mid}")

                siv_before = len(mid["siv"])
                sby_before = len(mid["sby"])
                page.evaluate("document.getElementById('ckMoodNext').click()")
                page.wait_for_timeout(700 if motion != "reduce" else 220)
                aft = page.evaluate(AUDIT)
                print(label + "-cue", json.dumps(aft, ensure_ascii=False))
                if not aft["djOpen"]:
                    failures.append(f"{label} 点击接续钮未展开手账：{aft}")
                if not aft["mood"] or not aft["mood"]["vis"]:
                    failures.append(f"{label} 点击后真实心情行不可见：{aft['mood']}")
                if not aft["moodBtn"] or not aft["moodBtn"]["focused"]:
                    failures.append(f"{label} 点击后第一枚心情按钮未聚焦：{aft['moodBtn']}")
                elif aft["moodBtn"]["h"] < 44:
                    failures.append(f"{label} 心情按钮触控高度回归：{aft['moodBtn']}")
                else:
                    limit = aft["navTop"] if aft["navTop"] is not None else aft["innerH"]
                    if aft["moodBtn"]["b"] > limit - 2 or aft["moodBtn"]["y"] < -1:
                        failures.append(f"{label} 第一枚心情按钮未被滚动露出：{aft['moodBtn']} limit={limit}")
                new_sby = aft["sby"][sby_before:]
                if not any(x.get("behavior") == want_behavior for x in new_sby if isinstance(x, dict)):
                    failures.append(f"{label} 滚动行为应为{want_behavior}：sby={new_sby} siv={aft['siv'][siv_before:]}")

                page.evaluate("document.querySelector('#moodRow .mood-b').click()")
                page.wait_for_timeout(500)
                done = page.evaluate(AUDIT)
                mood_state = page.evaluate("""() => {
                  const d=new Date();
                  const iso=d.getFullYear()+'-'+String(d.getMonth()+1).padStart(2,'0')+'-'+String(d.getDate()).padStart(2,'0');
                  return {iso, value:localStorage.getItem('mood:'+iso)};
                }""")
                iso = mood_state["iso"]
                mv = mood_state["value"]
                print(label + "-mood", json.dumps(done, ensure_ascii=False), "mood", mv)
                if mv not in {"0", "1", "2", "3"}:
                    failures.append(f"{label} 心情未写同一个mood日期键：{iso}={mv}")
                if not done["moodBtn"] or not done["moodBtn"]["on"] or done["moodBtn"]["pressed"] != "true":
                    failures.append(f"{label} 心情选中态/aria未同步：{done['moodBtn']}")
                if done["ansHidden"] or not done["ans"]:
                    failures.append(f"{label} 心情卡内回执未出现：{done}")
                if done["btn"] and done["btn"]["vis"]:
                    failures.append(f"{label} 记完心情后接续钮仍催促：{done['btn']}")
                ctx.close()

            # 已记今日心情的回访用户：即使今日签已抽，也不重复催促。
            ctx = browser.new_context(
                viewport={"width": 390, "height": 700}, service_workers="block",
                timezone_id="Asia/Shanghai", locale="zh-CN")
            preseed = SEED_MINI + (
                "var _t=new Date(),_iso=_t.getFullYear()+'-'+String(_t.getMonth()+1).padStart(2,'0')+'-'+String(_t.getDate()).padStart(2,'0');"
                "localStorage.setItem('mood:'+_iso,'2');"
            )
            ctx.add_init_script(preseed)
            page = ctx.new_page()
            page.goto(base + "/", wait_until="domcontentloaded")
            open_and_pick(page)
            page.evaluate("document.querySelector('.checkin-opt').click()")
            page.wait_for_timeout(1800)
            pre = page.evaluate(AUDIT)
            print("already-mood", json.dumps(pre, ensure_ascii=False))
            if pre["btn"] is not None:
                failures.append(f"已记心情仍出现接续钮：{pre['btn']}")
            ctx.close()

            # 跨 tab 写入同一个 mood 键也要让接续钮就地退场。
            ctx = browser.new_context(
                viewport={"width": 390, "height": 700}, service_workers="block",
                timezone_id="Asia/Shanghai", locale="zh-CN")
            ctx.add_init_script(SEED_MINI)
            page = ctx.new_page()
            page.goto(base + "/", wait_until="domcontentloaded")
            open_and_pick(page)
            page.evaluate("document.querySelector('.checkin-opt').click()")
            page.wait_for_selector("#ckMoodNext", timeout=10000)
            iso = page.evaluate("""() => {
              const d=new Date();
              return d.getFullYear()+'-'+String(d.getMonth()+1).padStart(2,'0')+'-'+String(d.getDate()).padStart(2,'0');
            }""")
            other = ctx.new_page()
            other.goto(base + "/", wait_until="domcontentloaded")
            other.evaluate("(k) => localStorage.setItem('mood:'+k,'2')", iso)
            if not poll(page, "!!document.getElementById('ckMoodNext')&&document.getElementById('ckMoodNext').hidden", 3000):
                failures.append("跨 tab 记入心情后接续钮未就地退场")
            ctx.close()
            browser.close()

        if failures:
            print("probe_round110_mood_next FAIL")
            for f in failures:
                print("-", f)
            return 1
        print("probe_round110_mood_next PASS")
        return 0
    finally:
        try:
            srv.terminate()
            srv.wait(timeout=5)
        except Exception:
            try:
                srv.kill()
            except Exception:
                pass


if __name__ == "__main__":
    raise SystemExit(main())
