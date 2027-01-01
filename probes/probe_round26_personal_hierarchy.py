"""probe_round26_personal_hierarchy.py — 第二十六轮专属提醒层级闸。

用户可见口径：
  1. 「给你的专属提醒」先给今日能量、个人判词、本周走势，不再是文本瀑布。
  2. 古话/通版/年度/生辰等依据仍在，但收进一个明确的「更多今日线索」。
  3. 本周能量图能直接读到峰值分，移动端不靠 title 悬停。
  4. details 有 44px 命中，打开不自动跳滚动，重渲染后保持打开。

退出码：0 全绿；1 有回归；2 环境不可用。
"""
from __future__ import annotations

import datetime as dt
import http.client
import os
import re
import socket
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


def free_port(p: int) -> bool:
    with socket.socket() as s:
        return s.connect_ex(("127.0.0.1", p)) != 0


def main() -> int:
    try:
        from playwright.sync_api import sync_playwright
    except ImportError:
        print("probe_round26_personal_hierarchy SKIP-ENV: playwright 未安装")
        return 2
    app_port = next((p for p in range(8760, 8785) if free_port(p)), None)
    if app_port is None:
        print("probe_round26_personal_hierarchy SKIP-ENV: 无空闲端口")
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
            print("probe_round26_personal_hierarchy SKIP-ENV: 服务未就绪")
            return 2
        base = f"http://127.0.0.1:{app_port}"
        today = dt.date.today().isoformat()
        with sync_playwright() as pw:
            browser = pw.chromium.launch()
            for label, vp in (("desktop", {"width": 1280, "height": 800}),
                              ("mobile844", {"width": 390, "height": 844}),
                              ("mobile667", {"width": 390, "height": 667})):
                ctx = browser.new_context(viewport=vp)
                ctx.add_init_script(
                    "localStorage.setItem('xmguest','1');"
                    "localStorage.setItem('me',JSON.stringify({y:1995,m:5,d:20,h:9,g:'女',n:'阿雪'}));"
                    "localStorage.setItem('dailyRevealed:" + today + "','1');"
                )
                page = ctx.new_page()
                errors: list[str] = []
                page.on("pageerror", lambda e: errors.append(str(e)))
                page.goto(base, wait_until="domcontentloaded")
                page.wait_for_timeout(1400)
                page.evaluate("() => { document.querySelector('#dailyJournal').open = true; document.querySelector('#djPersonalFold').open = true; const c=document.getElementById('djTodayMore'); if(c)c.open=true; }")
                page.wait_for_timeout(250)
                info = page.evaluate("""() => {
                  const q=s=>document.querySelector(s);
                  const n=q('#dailyPersonal');
                  const kids=n?[...n.children].map(x=>x.className||x.tagName):[];
                  const more=q('.dp-more'), summary=q('.dp-more summary');
                  const week=q('.e-week'), note=q('.e-week-note');
                  return {
                    inHost:!!(n&&n.closest('#djPersonalBody')), h:n?n.getBoundingClientRect().height:null,
                    kids, childCount:kids.length,
                    first:kids.slice(0,3),
                    more:!!more, moreOpen:more?more.open:null, count:q('.dp-more-count')?q('.dp-more-count').textContent:'',
                    summaryH:summary?summary.getBoundingClientRect().height:null,
                    summaryText:summary?summary.innerText:'',
                    quote:!!q('.dp-more .dq-line'), quoteData:!!(q('.dp-more .dq-line')&&q('.dp-more .dq-line').dataset.dq),
                    bday:!!q('.dp-more .daily-bday'), generic:!!(n&&n.textContent.includes('今日通用')),
                    year:!!(n&&n.textContent.includes('流年')),
                    week:!!week, aria:week?week.getAttribute('aria-label'):'', note:note?note.innerText:'',
                    maxBar:Math.max(...[...document.querySelectorAll('.e-bar')].map(x=>parseFloat(x.style.height)||0)),
                    mineColor:q('.daily-mine')?getComputedStyle(q('.daily-mine')).color:'',
                    energyColor:q('.dp-energy-line .daily-energy')?getComputedStyle(q('.dp-energy-line .daily-energy')).color:'',
                    tomorrowH:q('#dailyTomorrow')?q('#dailyTomorrow').getBoundingClientRect().height:null,
                    tomorrowX:q('#dailyTomorrow')?q('#dailyTomorrow').getBoundingClientRect().left:null,
                    tomorrowW:q('#dailyTomorrow')?q('#dailyTomorrow').getBoundingClientRect().width:null,
                    shareX:q('#dailyTomorrowShare')?q('#dailyTomorrowShare').getBoundingClientRect().left:null,
                    shareW:q('#dailyTomorrowShare')?q('#dailyTomorrowShare').getBoundingClientRect().width:null,
                    signW:q('#signPeekBtn')?q('#signPeekBtn').getBoundingClientRect().width:null,
                    overflowX:document.documentElement.scrollWidth>document.documentElement.clientWidth
                  };
                }""")
                print(label, info)
                if not info["inHost"]:
                    failures.append(label + " dailyPersonal 不在专属提醒段")
                want_first = ["dp-line dp-energy-line", "dp-line dp-verdict-line", "dp-line dp-week-line"]
                if info["first"] != want_first:
                    failures.append(f"{label} 首层顺序错误：{info['first']}")
                if not info["more"] or info["moreOpen"] is not False:
                    failures.append(f"{label} 更多线索未默认收起：{info}")
                if not re.search(r"[4-9] 条", info["count"]):
                    failures.append(f"{label} 更多线索条数缺失/过少：{info['count']}")
                if not info["summaryH"] or info["summaryH"] < 43.5:
                    failures.append(f"{label} details summary 命中不足：{info['summaryH']}")
                for key in ("quote", "quoteData", "bday", "generic", "year", "week"):
                    if not info[key]:
                        failures.append(f"{label} 次级/图表内容缺失 {key}: {info}")
                if "今天" not in info["aria"] or "最高" not in info["aria"]:
                    failures.append(f"{label} 周能量 aria 不完整：{info['aria']}")
                if not re.search(r"最足（\d+ 分）", info["note"]):
                    failures.append(f"{label} 峰值分未直接可见：{info['note']}")
                if info["maxBar"] < 28:
                    failures.append(f"{label} 周能量柱仍过矮：{info['maxBar']}")
                limit = 230 if label == "desktop" else 285
                if info["h"] is not None and info["h"] > limit:
                    failures.append(f"{label} 首层高度仍虚胖：{info['h']}")
                if info["mineColor"] != "rgb(107, 79, 174)":
                    failures.append(f"{label} 对你章对比色未加深：{info['mineColor']}")
                if info["energyColor"] != "rgb(131, 91, 18)":
                    failures.append(f"{label} 能量章对比色未加深：{info['energyColor']}")
                if info["tomorrowH"] is not None and info["tomorrowH"] < 43.5:
                    failures.append(f"{label} 明日预告触控高不足：{info['tomorrowH']}")
                if label != "desktop" and info["shareW"] is not None and info["tomorrowW"] is not None:
                    if abs(info["shareW"] - info["tomorrowW"]) > 3 or abs((info["shareX"] or 0) - (info["tomorrowX"] or 0)) > 2:
                        failures.append(f"{label} 晒明日穿搭移动端仍孤悬：{info}")
                if info["signW"] is not None and info["signW"] < 43.5:
                    failures.append(f"{label} 解签钮宽度不足：{info['signW']}")
                if info["overflowX"]:
                    failures.append(label + " 出现横向溢出")

                before = page.evaluate("scrollY")
                closed_h = page.locator("#dailyPersonal").bounding_box()["height"]
                page.evaluate("() => document.querySelector('.dp-more summary').click()")
                page.wait_for_timeout(120)
                open_info = page.evaluate("""() => ({
                  open:document.querySelector('.dp-more').open,
                  scrollY,
                  h:document.querySelector('#dailyPersonal').getBoundingClientRect().height,
                  quoteVisible:document.querySelector('.dp-more .dq-line').getBoundingClientRect().height>0,
                  quoteH:document.querySelector('.dp-more .dq-line').getBoundingClientRect().height,
                  quoteHint:getComputedStyle(document.querySelector('.dp-more .dq-line'),'::after').content
                })""")
                if not open_info["open"] or not open_info["quoteVisible"]:
                    failures.append(label + " details 打开后古话不可见")
                if open_info["quoteH"] < 43.5 or "轻触抄走" not in open_info["quoteHint"]:
                    failures.append(f"{label} 古话触控/提示不足：{open_info}")
                if open_info["h"] <= closed_h + 80:
                    failures.append(f"{label} details 打开高度未展开：{closed_h}->{open_info['h']}")
                if abs(open_info["scrollY"] - before) > 2:
                    failures.append(f"{label} details 打开导致页面跳动：{before}->{open_info['scrollY']}")
                # 重新拉取日卡后，用户已打开的详情不得被静默收起。
                page.evaluate("() => loadDaily()")
                page.wait_for_timeout(1200)
                reopened = page.evaluate("() => !!(document.querySelector('.dp-more') && document.querySelector('.dp-more').open)")
                if not reopened:
                    failures.append(label + " loadDaily 重渲染后 details 未保持打开")
                if errors:
                    failures.append(label + " 页面 JS 错误：" + " | ".join(errors[:3]))
                ctx.close()

            # 无档案通版权益引导不被本轮结构误伤。
            ctx = browser.new_context(viewport={"width": 390, "height": 844})
            ctx.add_init_script("localStorage.setItem('xmguest','1');")
            page = ctx.new_page()
            page.goto(base, wait_until="domcontentloaded")
            page.wait_for_timeout(1200)
            guest = page.evaluate("""() => ({
              cta:!!document.querySelector('#dailyPersonalCta'),
              noMore:!document.querySelector('#dailyPersonal .dp-more')
            })""")
            print('guest', guest)
            if not guest["cta"] or not guest["noMore"]:
                failures.append("guest 通版引导异常：" + str(guest))
            ctx.close()

            # 暗色昨日接续条：白底淡字是本轮并行审计的 P0。
            ctx = browser.new_context(viewport={"width": 390, "height": 844})
            yesterday = (dt.date.today() - dt.timedelta(days=1)).isoformat()
            ctx.add_init_script(
                "localStorage.setItem('xmguest','1');"
                "localStorage.setItem('uiTheme','dark');"
                "localStorage.setItem('me',JSON.stringify({y:1995,m:5,d:20,h:9,g:'女',n:'阿雪'}));"
                "localStorage.setItem('dailyRevealed:" + today + "','1');"
                "localStorage.setItem('hlask',JSON.stringify([{q:'适合换工作吗',a:'" + yesterday + "',d:'" + yesterday + "'}]));"
            )
            page = ctx.new_page()
            page.goto(base, wait_until="domcontentloaded")
            page.wait_for_timeout(1400)
            page.evaluate("() => { document.querySelector('#dailyJournal').open = true; document.querySelector('#djPersonalFold').open = true; }")
            page.wait_for_timeout(200)
            dark = page.evaluate("""() => {
              const b=document.querySelector('.daily-recall-btn');
              if (!b) return null;
              const cs=getComputedStyle(b);
              return {visible:!document.querySelector('#dailyRecall').hidden,
                color:cs.color,bg:cs.backgroundColor,h:b.getBoundingClientRect().height};
            }""")
            print('darkRecall', dark)
            if not dark or not dark["visible"]:
                failures.append("dark 昨日接续未渲染")
            else:
                if dark["bg"] != "rgb(43, 37, 41)" or dark["color"] != "rgb(237, 225, 207)":
                    failures.append("dark 昨日接续对比色异常：" + str(dark))
                if dark["h"] < 43.5:
                    failures.append("dark 昨日接续触控高不足：" + str(dark))
            ctx.close()
            browser.close()
    finally:
        srv.terminate()
        try:
            srv.wait(timeout=5)
        except subprocess.TimeoutExpired:
            srv.kill()
    if failures:
        print("probe_round26_personal_hierarchy FAIL")
        for f in failures:
            print(" -", f)
        return 1
    print("probe_round26_personal_hierarchy PASS")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
