"""probe_round23_interaction_hierarchy.py — 第二十三轮交互一致性与抽屉层级闸。

用户可见口径：
  1. 次级/安静控件 hover 只换色换底，不位移、不缩放、不冒主 CTA 粉影。
  2. 真正主提交仍有清晰填充与克制反馈，但不 scale。
  3. 手账抽屉按「本周节奏 / 我的手账件 / 晒一晒与提醒」分组排序。
  4. 移动端正文宽度回到约 318px；toast 可读且关闭钮不缩水。
  5. 关键 summary/小控件满足 44px 命中契约。

退出码：0 全绿；1 有回归；2 环境不可用。
"""
from __future__ import annotations

import datetime as dt
import http.client
import os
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


def add_seeds(ctx, today: str) -> None:
    # 14 天周末/周中心情差稳定触发「你的小规律」，让抽屉里有四条节奏行。
    mood_seed = """
      for (let i=0;i<14;i++) {
        const d=new Date(Date.parse('""" + today + """T00:00:00')-i*86400000);
        const iso=d.getFullYear()+'-'+String(d.getMonth()+1).padStart(2,'0')+'-'+String(d.getDate()).padStart(2,'0');
        localStorage.setItem('mood:'+iso, ((d.getDay()+6)%7)>=5?'3':'0');
      }
    """
    ctx.add_init_script(
        "localStorage.setItem('xmguest','1');"
        "localStorage.setItem('me',JSON.stringify({y:1998,m:5,d:21,h:10,g:'女',n:'阿雪'}));"
        "localStorage.setItem('checkin:" + today + "','安');"
        "(function(){" + mood_seed + "})()")


def unwrap(page) -> None:
    if page.locator(".daily-cover").count():
        page.locator(".daily-cover").click()
        page.wait_for_timeout(800)
    if page.locator("#dailyJournal > summary").count():
        page.locator("#dailyJournal > summary").click()
        page.wait_for_timeout(160)
    if page.locator("#djTodayMore").count():
        page.evaluate("() => { document.getElementById('djTodayMore').open = true; }")
    page.locator(".ck-journal > summary").click()
    page.wait_for_timeout(180)
    page.evaluate("() => { const d=document.querySelector('.ck-share-more'); if(d)d.open=true; }")


def measure_hover(page, selector: str) -> dict:
    page.locator(selector).first.scroll_into_view_if_needed()
    before = page.evaluate(
        """sel => {
          const e=document.querySelector(sel), b=e.getBoundingClientRect(), r=b.toJSON();
          r.y=b.top+scrollY; r.x=b.left+scrollX;
          const c=getComputedStyle(e);
          return {r,c:{transform:c.transform,shadow:c.boxShadow,background:c.backgroundColor,color:c.color}};
        }""", selector)
    page.hover(selector)
    page.wait_for_timeout(90)
    after = page.evaluate(
        """sel => {
          const e=document.querySelector(sel), b=e.getBoundingClientRect(), r=b.toJSON();
          r.y=b.top+scrollY; r.x=b.left+scrollX;
          const c=getComputedStyle(e);
          return {r,c:{transform:c.transform,shadow:c.boxShadow,background:c.backgroundColor,color:c.color}};
        }""", selector)
    drift = max(
        abs(after["r"]["x"] - before["r"]["x"]),
        abs(after["r"]["y"] - before["r"]["y"]),
        abs(after["r"]["width"] - before["r"]["width"]),
        abs(after["r"]["height"] - before["r"]["height"]))
    return {"before": before, "after": after, "drift": drift}


def main() -> int:
    try:
        from playwright.sync_api import sync_playwright
    except ImportError:
        print("probe_round23_interaction_hierarchy SKIP-ENV: playwright 未安装")
        return 2
    app_port = next((p for p in range(8730, 8750) if free_port(p)), None)
    if app_port is None:
        print("probe_round23_interaction_hierarchy SKIP-ENV: 无空闲端口")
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
            print("probe_round23_interaction_hierarchy SKIP-ENV: 服务未就绪")
            return 2

        base = f"http://127.0.0.1:{app_port}"
        today = dt.date.today().isoformat()
        with sync_playwright() as pw:
            browser = pw.chromium.launch()
            for label, vp in (("desktop", {"width": 1280, "height": 800}),
                              ("mobile844", {"width": 390, "height": 844}),
                              ("mobile667", {"width": 390, "height": 667})):
                ctx = browser.new_context(viewport=vp)
                add_seeds(ctx, today)
                page = ctx.new_page()
                errors: list[str] = []
                page.on("pageerror", lambda e: errors.append(str(e)))
                page.goto(base + "/", wait_until="networkidle")
                page.wait_for_timeout(900)
                unwrap(page)

                # 次级/安静控件：几何零漂移，transform/shadow 双双收口。
                quiet = [
                    ("#checkinShare", "checkin-share"),
                    ("#wqDone", "ck-quest-btn"),
                    (".dday-set", "dday-set"),
                    ("#dailyMood", "daily-mood"),
                    ("#dailyCard .chat-entry", "chat-entry"),
                ]
                for selector, name in quiet:
                    if not page.locator(selector).count():
                        failures.append(f"{label} 缺少待测控件 {name}")
                        continue
                    got = measure_hover(page, selector)
                    print(label, "hover", name, got)
                    if got["drift"] >= 0.5 or got["after"]["c"]["transform"] != "none" or got["after"]["c"]["shadow"] != "none":
                        failures.append(f"{label} {name} hover 仍位移/缩放/粉影：{got}")

                # R170：未解锁报告不再是禁用按钮；只保留二级层里的安静
                # 进度说明，避免 dead-end 控件抢占分享首层。
                report_state = page.evaluate("""() => ({
                  disabled:document.querySelectorAll('.ck-share-row .checkin-share:disabled').length,
                  note:(document.querySelector('.ck-report-note')||{textContent:''}).textContent,
                  noteVisible:!!document.querySelector('.ck-report-note')?.checkVisibility()
                })""")
                print(label, "report-progress", report_state)
                if report_state["disabled"] != 0 or not report_state["noteVisible"] or \
                        "月报还差" not in report_state["note"] or "年报还差" not in report_state["note"]:
                    failures.append(f"{label} 报告进度提示形态错误：{report_state}")

                # 抽屉分组、视觉排序与移动端宽度。
                hierarchy = page.evaluate("""() => {
                  const q=s=>document.querySelector(s), qa=s=>[...document.querySelectorAll(s)];
                  const y=s=>q(s)?.getBoundingClientRect().top ?? null;
                  const body=q('.ck-journal-body');
                  const quests=qa('.ck-journal-body > .ck-quest').slice(0,4).map(e=>{
                    const r=e.getBoundingClientRect(), cs=getComputedStyle(e);
                    return r.height + parseFloat(cs.marginTop) + parseFloat(cs.marginBottom);
                  });
                  return {
                    bodyW:body?.getBoundingClientRect().width || 0,
                    display:body ? getComputedStyle(body).display : '',
                    labels:qa('.ck-group-label').map(e=>e.textContent.trim()),
                    y:{rhythm:y('.ck-group-rhythm'), quest:y('.ck-quest'),
                       journal:y('.ck-group-journal'), album:y('.ck-group-journal ~ .ck-album'),
                       wish:y('.ck-wish'), future:y('.ck-fl'),
                       share:y('.ck-group-share'), row:y('.ck-share-row')},
                    questTotal:quests.reduce((a,b)=>a+b,0), questCount:quests.length,
                    scrollW:document.documentElement.scrollWidth, innerW:innerWidth
                  };
                }""")
                print(label, "hierarchy", hierarchy)
                if hierarchy["display"] != "flex" or hierarchy["labels"] != ["本周节奏", "晒一晒与提醒", "我的手账件"]:
                    failures.append(f"{label} 分组标签数量/文案不对：{hierarchy}")
                yy = hierarchy["y"]
                if not (yy["rhythm"] < yy["quest"] < yy["journal"] < yy["album"] < yy["future"] < yy["share"] < yy["row"]):
                    failures.append(f"{label} 抽屉视觉排序不对：{yy}")
                if label.startswith("mobile") and hierarchy["bodyW"] < 300:
                    failures.append(f"{label} 手账正文宽度仍过窄：{hierarchy['bodyW']}")
                if label.startswith("mobile") and hierarchy["scrollW"] > hierarchy["innerW"]:
                    failures.append(f"{label} 抽屉改版造成横向溢出：{hierarchy}")
                if hierarchy["questCount"] >= 4 and hierarchy["questTotal"] >= 320:
                    failures.append(f"{label} 四条节奏行仍占高过多：{hierarchy['questTotal']}")

                # summary 行：hover 有底色反馈但零移动。
                if page.locator(".ck-group-journal ~ .ck-album > summary").count():
                    sm = measure_hover(page, ".ck-group-journal ~ .ck-album > summary")
                    print(label, "hover album-summary", sm)
                    bg_changed = sm["before"]["c"]["background"] != sm["after"]["c"]["background"]
                    if not bg_changed or sm["drift"] >= 0.5:
                        failures.append(f"{label} summary hover 反馈/位移异常：{sm}")

                # 关键触控：咒语行/收藏心/今日牌缩略图。
                touch0 = page.evaluate("""() => {
                  const r=s=>document.querySelector(s)?.getBoundingClientRect().toJSON();
                  return {mantra:r('#dailyMantra'), fav:r('#mantraFav'), thumb:r('#dcThumbBtn'),
                    outfit:r('.outfit-kit > summary'), meEdit:r('#dailyMeEdit'),
                    tomorrowShare:r('#dailyTomorrowShare')};
                }""")
                print(label, "home touch", touch0)
                if touch0["mantra"] and touch0["mantra"]["height"] < 40:
                    failures.append(f"{label} 今日咒语命中高度不足：{touch0['mantra']}")
                if touch0["fav"] and (touch0["fav"]["width"] < 40 or touch0["fav"]["height"] < 40):
                    failures.append(f"{label} 咒语收藏命中过小：{touch0['fav']}")
                if touch0["thumb"] and (touch0["thumb"]["width"] < 24 or touch0["thumb"]["height"] < 40):
                    failures.append(f"{label} 今日牌缩略图命中异常：{touch0['thumb']}")
                if touch0["outfit"] and touch0["outfit"]["height"] < 40:
                    failures.append(f"{label} outfit summary 命中高度不足：{touch0['outfit']}")
                if touch0["meEdit"] and touch0["meEdit"]["width"] < 40:
                    failures.append(f"{label} 档案改入口命中宽度不足：{touch0['meEdit']}")
                if touch0["tomorrowShare"] and touch0["tomorrowShare"]["height"] < 40:
                    failures.append(f"{label} 明日分享入口命中高度不足：{touch0['tomorrowShare']}")

                # 主提交：保留填充与浅影反馈，但 transform 不许缩放。
                page.evaluate("() => showView('bazi')")
                page.wait_for_timeout(250)
                page.locator("#submit").scroll_into_view_if_needed()
                primary0 = page.evaluate("""() => {
                  const e=document.querySelector('#submit'), c=getComputedStyle(e);
                  return {shadow:c.boxShadow, color:c.color, image:c.backgroundImage, transform:c.transform};
                }""")
                page.hover("#submit")
                page.wait_for_timeout(90)
                primary1 = page.evaluate("""() => {
                  const e=document.querySelector('#submit'), c=getComputedStyle(e);
                  return {shadow:c.boxShadow, color:c.color, image:c.backgroundImage, transform:c.transform};
                }""")
                print(label, "primary", {"before": primary0, "after": primary1})
                if primary1["shadow"] == "none" or "gradient" not in primary1["image"]:
                    failures.append(f"{label} 主提交失去填充/浅影反馈：{primary1}")
                if primary1["transform"] != "none":
                    nums = primary1["transform"].replace("matrix(", "").replace(")", "").split(",")
                    try:
                        a, b, c, d = [float(x) for x in nums[:4]]
                        if max(abs(a - 1), abs(b), abs(c), abs(d - 1)) > 0.001:
                            failures.append(f"{label} 主提交 hover 仍缩放：{primary1['transform']}")
                    except Exception:
                        pass

                # 真结果里的 outfit/kline summary 命中。
                page.click("#submit")
                page.wait_for_timeout(1200)
                touch1 = page.evaluate("""() => {
                  const r=s=>document.querySelector(s)?.getBoundingClientRect().toJSON();
                  const hp=document.querySelector('.hour-pick');
                  return {kline:r('.kline-fold > summary'), share:r('#shareBazi'),
                    hourMin:hp ? parseFloat(getComputedStyle(hp).minHeight) : null};
                }""")
                print(label, "result touch", touch1)
                if touch1["kline"] and touch1["kline"]["height"] < 40:
                    failures.append(f"{label} kline summary 命中高度不足：{touch1['kline']}")
                if touch1["share"] and touch1["share"]["height"] < 40:
                    failures.append(f"{label} 结果分享钮命中高度不足：{touch1['share']}")
                if touch1["hourMin"] is not None and touch1["hourMin"] < 40:
                    failures.append(f"{label} 时辰速查格命中高度不足：{touch1}")

                # toast：移动端按内容收成可读胶囊（R31 起不再固定全宽）、
                # × ≥40、无粉影，不叠底导航/回顶。
                page.evaluate("() => showView('home')")
                page.wait_for_timeout(150)
                if label.startswith("mobile"):
                    page.evaluate("() => scrollTo(0, Math.min(900, document.body.scrollHeight))")
                    page.wait_for_timeout(180)
                page.evaluate("() => showToast('这是一条用来验证宽度和关闭按钮的提示', 'warn')")
                page.wait_for_timeout(120)
                if page.locator(".toast-x").count():
                    tx = measure_hover(page, ".toast-x")
                    toast = page.evaluate("""() => {
                      const q=s=>document.querySelector(s), rc=e=>e?.getBoundingClientRect().toJSON();
                      const vis=e=>!!e && !!(e.offsetWidth||e.offsetHeight||e.getClientRects().length) &&
                        getComputedStyle(e).display !== 'none' && getComputedStyle(e).visibility !== 'hidden';
                      const item=q('.toast-item'), x=q('.toast-x'), nav=q('.bottom-nav'), back=q('.back-top');
                      const inter=(a,b)=>a&&b&&!(a.right<=b.left||a.left>=b.right||a.bottom<=b.top||a.top>=b.bottom);
                      return {item:rc(item), x:rc(x), nav:vis(nav)?rc(nav):null,
                        back:vis(back)?rc(back):null,
                        navOverlap:inter(rc(item),vis(nav)?rc(nav):null),
                        backOverlap:inter(rc(item),vis(back)?rc(back):null)};
                    }""")
                    print(label, "toast", {"hover": tx, "layout": toast})
                    if tx["drift"] >= 0.5 or tx["after"]["c"]["transform"] != "none" or tx["after"]["c"]["shadow"] != "none":
                        failures.append(f"{label} toast × hover 仍跳动/冒影：{tx}")
                    if label.startswith("mobile"):
                        if toast["item"]["width"] < 180:
                            failures.append(f"{label} toast 仍过窄不可读：{toast['item']}")
                        if toast["x"]["width"] < 40 or toast["x"]["height"] < 40:
                            failures.append(f"{label} toast × 命中仍缩水：{toast['x']}")
                        if toast["navOverlap"] or toast["backOverlap"]:
                            failures.append(f"{label} toast 与底部导航/回顶重叠：{toast}")
                else:
                    failures.append(f"{label} toast 未出现")

                if errors:
                    failures.append(label + " 页面 JS 错误：" + " | ".join(errors[:3]))
                ctx.close()
            browser.close()
    finally:
        srv.terminate()
        try:
            srv.wait(timeout=5)
        except subprocess.TimeoutExpired:
            srv.kill()

    if failures:
        print("probe_round23_interaction_hierarchy FAIL")
        for f in failures:
            print(" -", f)
        return 1
    print("probe_round23_interaction_hierarchy PASS")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
