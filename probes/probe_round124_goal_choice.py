#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""R124 周目标显式选择回归。

判据：
1. 未选过 `checkin:goal` 时 3/5/7 不得静默默认选中；即使近 7 天已打满
   5 天，也不得显示/触发隐含目标达成。
2. 用户亲手点 3/5/7 才写 `checkin:goal`；已选后可见进度和“先不定”；
   退出只删目标偏好，不清打卡历史。
3. 第 2 次及以后打卡、今日心情已记且未选目标时，奖励区出现轻目标
   接续钮；点击只展开真实目标控件、最小滚动并聚焦，不自动写目标。
4. 心情未记时心情接续优先；首次打卡或已选目标时不出现轻目标催促。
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

BASE_SEED = (
    "localStorage.clear();"
    "localStorage.setItem('xmguest','1');"
    "localStorage.setItem('welcomed','1');"
    "localStorage.setItem('birthdayGifted','1');"
    "localStorage.setItem('me',JSON.stringify({y:1990,m:5,d:15,h:10,g:'f',n:'阿雪'}));"
)

DATE_HELPERS = r"""
function _iso(d){return d.getFullYear()+'-'+String(d.getMonth()+1).padStart(2,'0')+'-'+String(d.getDate()).padStart(2,'0')}
function _shift(n){const d=new Date();d.setDate(d.getDate()+n);return _iso(d)}
"""

AUDIT = r"""() => {
  const q=s=>document.querySelector(s);
  const qa=s=>[...document.querySelectorAll(s)];
  const R=e=>{if(!e)return null;const r=e.getBoundingClientRect();return{x:+r.x.toFixed(1),y:+r.y.toFixed(1),r:+r.right.toFixed(1),b:+r.bottom.toFixed(1),h:+r.height.toFixed(1),w:+r.width.toFixed(1),vis:e.checkVisibility()}};
  const nav=q('.bottom-nav'), navOn=nav&&getComputedStyle(nav).display!=='none';
  const goal=q('.ck-goal'), next=q('#ckGoalNext'), moodNext=q('#ckMoodNext');
  return {
    ox:document.documentElement.scrollWidth-document.documentElement.clientWidth,
    innerH:window.innerHeight,
    navTop:navOn?+nav.getBoundingClientRect().top.toFixed(1):null,
    goalText:goal?goal.textContent:'',
    goalVisible:goal?goal.checkVisibility():false,
    clear:q('.ck-goal-clear')?{...R(q('.ck-goal-clear')),txt:q('.ck-goal-clear').textContent}:null,
    opts:qa('.ck-goal-opt').map(b=>({...R(b),txt:b.textContent,g:b.dataset.g,active:b.classList.contains('active'),pressed:b.getAttribute('aria-pressed'),focused:document.activeElement===b})),
    next:next?{...R(next),txt:next.innerText,inFx:!!next.closest('#checkinFx'),aria:next.getAttribute('aria-label')}:null,
    moodNext:moodNext?{...R(moodNext),txt:moodNext.innerText}:null,
    journalOpen:!!(q('.ck-journal')&&q('.ck-journal').open),
    goalKey:localStorage.getItem('checkin:goal'),
    checkinKeys:Object.keys(localStorage).filter(k=>/^checkin:\d{4}-\d{2}-\d{2}$/.test(k)).length
  };
}"""


def iso_seed(days_values, mood_today=False, goal=None, reveal=True):
    parts = [BASE_SEED, DATE_HELPERS]
    for off, val in days_values.items():
        parts.append(
            "localStorage.setItem('checkin:'+_shift(%s),%s);" %
            (off, json.dumps(val, ensure_ascii=False)))
    if reveal:
        parts.append("localStorage.setItem('dailyRevealed:'+_shift(0),'1');")
    if mood_today:
        parts.append("localStorage.setItem('mood:'+_shift(0),'2');")
    if goal is not None:
        parts.append("localStorage.setItem('checkin:goal',%s);" % json.dumps(str(goal)))
    return "".join(parts)


def start_server():
    app_port = next((p for p in range(9896, 9935) if free_port(p)), None)
    if app_port is None:
        raise RuntimeError("无空闲端口")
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
    deadline = time.time() + 90
    while time.time() < deadline:
        try:
            c = http.client.HTTPConnection("127.0.0.1", app_port, timeout=3)
            c.request("GET", "/api/health")
            if c.getresponse().status == 200:
                return srv, f"http://127.0.0.1:{app_port}"
        except Exception:
            time.sleep(0.5)
    srv.terminate()
    raise RuntimeError("服务未就绪")


def open_page(browser, base, seed, width=390, height=700, reduced="no-preference"):
    ctx = browser.new_context(
        viewport={"width": width, "height": height}, service_workers="block",
        timezone_id="Asia/Shanghai", locale="zh-CN", reduced_motion=reduced)
    ctx.add_init_script(seed)
    page = ctx.new_page()
    errors = []
    page.on("pageerror", lambda e: errors.append(str(e)))
    page.goto(base + "/", wait_until="domcontentloaded")
    page.wait_for_selector(".ck-goal", state="attached", timeout=10000)
    page.wait_for_timeout(700)
    return ctx, page, errors


def main() -> int:
    try:
        from playwright.sync_api import sync_playwright
    except ImportError:
        print("probe_round124_goal_choice SKIP-ENV: playwright 未安装")
        return 2
    failures = []
    try:
        srv, base = start_server()
    except RuntimeError as exc:
        print("probe_round124_goal_choice SKIP-ENV:", exc)
        return 2
    try:
        with sync_playwright() as pw:
            browser = pw.chromium.launch()

            # 1) 无目标键：即使近 7 天打满 5 天，也不能默认 5 天/假庆祝。
            seed = iso_seed({0: "暴富签", -1: "顺顺签", -2: "甜甜运", -3: "上岸运", -4: "开运蛋"}, mood_today=True)
            ctx, page, errors = open_page(browser, base, seed, width=320, height=568)
            st = page.evaluate(AUDIT)
            print("silent-default", json.dumps(st, ensure_ascii=False))
            if errors:
                failures.append(f"无目标键场景 JS错误：{errors[:2]}")
            if st["ox"] > 0:
                failures.append(f"无目标键 320px 横向溢出 {st['ox']}")
            if any(x["active"] or x["pressed"] != "false" for x in st["opts"]):
                failures.append(f"未选目标却有 active/pressed：{st['opts']}")
            if "未定；选一个，小满帮你记着" not in st["goalText"] or "已达成" in st["goalText"]:
                failures.append(f"未选目标文案/假庆祝错误：{st['goalText']}")
            if st["clear"] is not None:
                failures.append(f"未选目标不该有退出钮：{st['clear']}")
            if st["goalKey"] is not None:
                failures.append(f"未选目标却写入 goalKey：{st['goalKey']}")
            ctx.close()

            # 2) 亲手选择/退出：写偏好、显示进度；退出不清打卡历史。
            ctx, page, errors = open_page(browser, base, seed, width=390, height=700)
            page.click(".ck-journal > summary")
            page.click('.ck-goal-edit')
            page.wait_for_selector('.ck-goal-opts:not([hidden])', timeout=3000)
            page.click('.ck-goal-opt[data-g="5"]')
            page.wait_for_timeout(500)
            st = page.evaluate(AUDIT)
            print("choose-goal", json.dumps(st, ensure_ascii=False))
            if st["goalKey"] != "5":
                failures.append(f"亲手选 5 天未写 goalKey：{st['goalKey']}")
            hit = [x for x in st["opts"] if x["g"] == "5"]
            if not hit or not hit[0]["active"] or hit[0]["pressed"] != "true":
                failures.append(f"选中态/aria 未同步：{st['opts']}")
            if not st["clear"] or "先不定" not in st["clear"]["txt"]:
                failures.append(f"已选目标缺退出钮：{st['clear']}")
            if "5 天 · 已达成" not in st["goalText"]:
                failures.append(f"已选目标进度文案错误：{st['goalText']}")
            before_keys = st["checkinKeys"]
            if st["clear"]:
                page.click('.ck-goal-edit')
                page.wait_for_selector('.ck-goal-opts:not([hidden])', timeout=3000)
                page.click(".ck-goal-clear")
                page.wait_for_timeout(500)
                st2 = page.evaluate(AUDIT)
                print("clear-goal", json.dumps(st2, ensure_ascii=False))
                if st2["goalKey"] != "0":
                    failures.append(f"退出后未记下明确退出偏好：{st2['goalKey']}")
                if any(x["active"] for x in st2["opts"]) or st2["clear"] is not None:
                    failures.append(f"退出后仍有选中/退出钮：{st2}")
                if st2["next"] is not None:
                    failures.append(f"刚退出就在同屏重新催目标：{st2['next']}")
                if st2["checkinKeys"] != before_keys:
                    failures.append(f"退出目标误动打卡历史：{before_keys}->{st2['checkinKeys']}")
            if errors:
                failures.append(f"选择/退出场景 JS错误：{errors[:2]}")
            ctx.close()

            # 3) 第 2 次打卡且心情已记：奖励区给轻目标带路钮；点击不代选。
            # 这颗钮是次级 investment，不强迫首屏露出；Playwright 点击会像
            # 用户一样先把它滚入视口。真正要守住的是 44px、带路后聚焦与
            # 目标按钮落到底部导航前。
            seed_next = iso_seed({0: "暴富签", -1: "顺顺签"}, mood_today=True)
            ctx, page, errors = open_page(browser, base, seed_next, width=320, height=568)
            st = page.evaluate(AUDIT)
            print("goal-next-visible", json.dumps(st, ensure_ascii=False))
            if not st["next"] or not st["next"]["vis"] or not st["next"]["inFx"]:
                failures.append(f"轻目标接续钮未在奖励区可见：{st['next']}")
            else:
                if st["next"]["h"] < 44:
                    failures.append(f"轻目标钮触控高度错误：{st['next']}")
                page.click("#ckGoalNext")
                page.wait_for_timeout(650)
                aft = page.evaluate(AUDIT)
                print("goal-next-click", json.dumps(aft, ensure_ascii=False))
                if not aft["journalOpen"]:
                    failures.append(f"点击后目标抽屉未展开：{aft}")
                focused = next((x for x in aft["opts"] if x["focused"]), None)
                if not focused:
                    failures.append(f"点击后真实目标按钮未聚焦：{aft['opts']}")
                else:
                    limit2 = aft["navTop"] if aft["navTop"] is not None else aft["innerH"]
                    if focused["b"] > limit2 - 2 or focused["y"] < -1:
                        failures.append(f"聚焦后的目标按钮未露出在导航前：{focused} limit={limit2}")
                if aft["goalKey"] is not None:
                    failures.append(f"带路钮误替用户写目标：{aft['goalKey']}")
            if errors:
                failures.append(f"轻目标带路场景 JS错误：{errors[:2]}")
            ctx.close()

            # 4) 优先级：心情未记时先心情；首次打卡/已选目标时不催轻目标。
            seed_mood_first = iso_seed({0: "暴富签", -1: "顺顺签"}, mood_today=False)
            ctx, page, errors = open_page(browser, base, seed_mood_first)
            st = page.evaluate(AUDIT)
            print("mood-priority", json.dumps(st, ensure_ascii=False))
            if st["next"] is not None:
                failures.append(f"心情未记却出现轻目标催促：{st['next']}")
            if not st["moodNext"]:
                failures.append("心情未记时原心情接续钮丢失")
            ctx.close()

            seed_first = iso_seed({0: "暴富签"}, mood_today=True)
            ctx, page, errors = open_page(browser, base, seed_first)
            st = page.evaluate(AUDIT)
            print("first-checkin", json.dumps(st, ensure_ascii=False))
            if st["next"] is not None:
                failures.append(f"首次打卡就出现轻目标催促：{st['next']}")
            ctx.close()

            seed_chosen = iso_seed({0: "暴富签", -1: "顺顺签"}, mood_today=True, goal=3)
            ctx, page, errors = open_page(browser, base, seed_chosen)
            st = page.evaluate(AUDIT)
            print("already-chosen", json.dumps(st, ensure_ascii=False))
            if st["next"] is not None:
                failures.append(f"已选目标仍出现轻目标催促：{st['next']}")
            if not any(x["g"] == "3" and x["active"] for x in st["opts"]):
                failures.append(f"既有 3 天目标未保留选中：{st['opts']}")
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
        print("probe_round124_goal_choice FAIL")
        for f in failures:
            print("-", f)
        return 1
    print("probe_round124_goal_choice PASS")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
