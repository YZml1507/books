"""probe_round39_hehun_hierarchy.py — 第三十九轮八字合婚层级闸。

用户可见口径：
  1. 有已存 CP 时，问句与「合一下」先于测过的 CP/今日合拍出现。
  2. 双人必填行不横溢，性别控件有足够宽度，主控件约 44px。
  3. 结果先看配对/生日提示/小熊/合拍指数，干支坐标不回 hero 前。
  4. 无昵称时人物块显示「你 / TA」，不再用甲乙当用户名下场。
  5. 标题、生日回显、聊聊/分享/存这对/邀请、坐标、日更合拍、明星抽屉走本地 SVG。
  6. 明星抽屉仍可展开出候选，四视口无横向溢出。
"""
from __future__ import annotations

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
from probes.probe_round29_daily_card import expanded_seed  # noqa: E402

VPS = (("desktop", {"width": 1280, "height": 800}),
       ("mobile844", {"width": 390, "height": 844}),
       ("mobile667", {"width": 390, "height": 667}),
       ("narrow568", {"width": 320, "height": 568}))
REF = "1995|5|20|9|女|1992|8|20||男|阿雪|||||"


def seed_with_cp() -> str:
    fav = json.dumps([{
        "id": 3901, "type": "hehun", "ref_id": REF,
        "title": "阿雪 × TA",
    }], ensure_ascii=False)
    return expanded_seed() + "\n" + (
        "localStorage.setItem('favorites_mirror_v1'," + json.dumps(fav) + ");"
    )


def main() -> int:
    try:
        from playwright.sync_api import sync_playwright
    except ImportError:
        print("probe_round39_hehun_hierarchy SKIP-ENV: playwright 未安装")
        return 2
    app_port = next((p for p in range(8785, 8815) if free_port(p)), None)
    if app_port is None:
        print("probe_round39_hehun_hierarchy SKIP-ENV: 无空闲端口")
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
            print("probe_round39_hehun_hierarchy SKIP-ENV: 服务未就绪")
            return 2
        base = f"http://127.0.0.1:{app_port}"
        with sync_playwright() as pw:
            browser = pw.chromium.launch()

            # 1) 四视口表单主线：选填抽屉/合一下先于留存模块，性别有宽度，无横溢。
            for label, vp in VPS:
                ctx = browser.new_context(viewport=vp)
                ctx.add_init_script(seed_with_cp())
                ctx.route("**/api/user/prefs*", lambda route: route.fulfill(
                    status=200, content_type="application/json",
                    body=json.dumps({"favorites": []}, ensure_ascii=False)))
                page = ctx.new_page()
                errors: list[str] = []
                page.on("pageerror", lambda e: errors.append(str(e)))
                page.goto(f"{base}/?view=hehun", wait_until="domcontentloaded")
                page.wait_for_selector("#hhSubmit", timeout=10000)
                page.wait_for_timeout(1100)
                form = page.evaluate(r"""() => {
                  /* R212：本段量的是点改后的完整编辑态；收起态几何由
                   * probe_round212_hehun_known_self 专门钉住。 */
                  const sd0=document.querySelector('#hhSelfCompact'); if(sd0) sd0.open=true;
                  const q=s=>document.querySelector(s);
                  const R=n=>{if(!n)return null;const r=n.getBoundingClientRect();return {y:r.y,h:r.height,w:r.width,mt:getComputedStyle(n).marginTop,hidden:n.hidden};};
                  return {
                    ox:document.documentElement.scrollWidth-document.documentElement.clientWidth,
                    h2use:q('#view-hehun h2 use')?.getAttribute('href')||'',
                    celebUse:q('#celebDrawer summary use')?.getAttribute('href')||'',
                    more:R(q('.hh-more')), qInside:!!q('.hh-more #hh_question'),
                    qVisible:q('#hh_question')?.checkVisibility()||false,
                    submit:R(q('#hhSubmit')), save:R(q('#hhSavePartner')),
                    fav:R(q('#hhFavRow')), daily:R(q('#hhDailyBox')), celeb:R(q('#celebDrawer')),
                    drawerText:q('.hh-more summary')?.innerText.trim()||'',
                    aw:q('#hh_a_gender')?.getBoundingClientRect().width||0,
                    bw:q('#hh_b_gender')?.getBoundingClientRect().width||0,
                    dailyUse:q('.hh-daily-title use')?.getAttribute('href')||'',
                    shareUse:q('.hh-daily-share use')?.getAttribute('href')||'',
                    shareH:q('.hh-daily-share')?.getBoundingClientRect().height||0,
                    vh:innerHeight
                  };
                }""")
                print(label, "hehun form", form)
                if errors:
                    failures.append(f"{label} 合婚表单 JS 错误：{errors}")
                if form["ox"] > 0 or form["h2use"] != "#i-heart" or \
                        form["celebUse"] != "#i-sparkle":
                    failures.append(f"{label} 合婚标题/明星抽屉/横溢回归：{form}")
                if not form["more"] or not form["submit"] or not form["fav"] or not form["daily"] or \
                        not form["qInside"] or form["qVisible"] or \
                        not (form["more"]["y"] < form["submit"]["y"] and form["submit"]["y"] < form["fav"]["y"] < form["daily"]["y"]):
                    failures.append(f"{label} 合婚主任务顺序回归：{form}")
                if form["drawerText"] != "选填：问题/时辰/昵称":
                    failures.append(f"{label} 合婚选填抽屉文案回归：{form}")
                page.evaluate("document.querySelector('.hh-more').open=true")
                open_form = page.evaluate(r"""() => {
                  const q=s=>document.querySelector(s), R=n=>n?n.getBoundingClientRect():null;
                  return {q:R(q('#hh_question')), hour:R(q('#hh_a_hour')),
                    qVisible:q('#hh_question')?.checkVisibility()||false};
                }""")
                if not open_form["qVisible"] or not open_form["q"] or not open_form["hour"] or \
                        not (open_form["q"]["y"] < open_form["hour"]["y"]) or open_form["q"]["height"] < 43.0:
                    failures.append(f"{label} 合婚选填问句展开顺序/触控回归：{open_form}")
                if label == "mobile844" and form["submit"]["y"] + form["submit"]["h"] > form["vh"]:
                    failures.append(f"{label} 合婚主 CTA 仍掉出首屏：{form}")
                if form["submit"]["h"] < 43.0 or form["submit"]["mt"] not in ("8px", "10px"):
                    failures.append(f"{label} 合婚主 CTA 触控回归：{form}")
                if label != "narrow568" and (form["aw"] < 90 or form["bw"] < 90):
                    failures.append(f"{label} 合婚性别控件宽度回归：{form}")
                if form["dailyUse"] != "#i-heart" or form["shareUse"] != "#i-download" or \
                        form["shareH"] < 43.0:
                    failures.append(f"{label} 今日合拍本地图标/触控回归：{form}")
                ctx.close()

            # 2) 结果层级与本地图标：hero 先于坐标，技术细节仍在 DOM。
            for label, vp in VPS:
                ctx = browser.new_context(viewport=vp)
                ctx.add_init_script(seed_with_cp())
                ctx.route("**/api/user/prefs*", lambda route: route.fulfill(
                    status=200, content_type="application/json",
                    body=json.dumps({"favorites": []}, ensure_ascii=False)))
                page = ctx.new_page()
                errors = []
                page.on("pageerror", lambda e: errors.append(str(e)))
                page.goto(f"{base}/?view=hehun", wait_until="domcontentloaded")
                page.wait_for_selector("#hhSubmit", timeout=10000)
                page.evaluate("""() => {
                  document.querySelector('#hh_a_name').value='';
                  document.querySelector('#hh_b_name').value='';
                }""")
                page.fill('#hh_b_year', '1992')
                page.fill('#hh_b_month', '8')
                page.fill('#hh_b_day', '20')
                # R212：已建档我侧收成摘要；结果层级用例按“改”路径展开。
                page.evaluate("() => { const d = document.getElementById('hhSelfCompact'); if (d) d.open = true; }")
                page.select_option('#hh_a_gender', '女')
                page.select_option('#hh_b_gender', '男')
                page.evaluate("document.querySelector('#hhSubmit').click()")
                page.wait_for_selector("#hhResult .hh-gauge", timeout=15000)
                page.wait_for_timeout(180)
                res = page.evaluate(r"""() => {
                  const q=s=>document.querySelector(s),qa=s=>Array.from(document.querySelectorAll(s));
                  const y=s=>q(s)?q(s).getBoundingClientRect().y:-1;
                  const txt=q('#hhResult')?.innerText||'';
                  return {
                    ox:document.documentElement.scrollWidth-document.documentElement.clientWidth,
                    heroY:y('.hh-hero'), gaugeY:y('.hh-gauge'), warmY:y('.warm-wrap'),
                    coordY:y('.hh-coord'), techY:y('.paipan-fold'), actionY:y('#hhResult .result-actions'),
                    bearW:q('.hh-bear')?.getBoundingClientRect().width||0,
                    h2use:q('#hhResult h2 use')?.getAttribute('href')||'',
                    citeUse:q('#hhResult .hit-cite use')?.getAttribute('href')||'',
                    coordUse:q('.hh-coord summary use')?.getAttribute('href')||'',
                    dayunUse:q('.hh-dayun-fold summary use')?.getAttribute('href')||'',
                    actUses:qa('#hhResult .result-actions use').map(n=>n.getAttribute('href')),
                    heads:qa('.hh-side-block h3').map(n=>n.innerText.trim()),
                    headUses:qa('.hh-side-block h3 use').map(n=>n.getAttribute('href')),
                    badEmoji:/[💕📸🔗📐📅📝💞✨]/u.test(txt),
                    score:q('.hh-g-num strong')?.textContent||'',
                    actions:qa('#hhResult .result-actions button').map(b=>({h:b.getBoundingClientRect().height,mt:getComputedStyle(b).marginTop}))
                  };
                }""")
                print(label, "hehun result", res)
                if errors:
                    failures.append(f"{label} 合婚结果 JS 错误：{errors}")
                if res["ox"] > 0 or res["badEmoji"]:
                    failures.append(f"{label} 合婚结果横溢/结构 emoji 回归：{res}")
                if not (0 < res["heroY"] < res["warmY"] < res["coordY"]) or \
                        not (res["heroY"] < res["gaugeY"]):
                    failures.append(f"{label} 合婚结果 hero/判词/坐标顺序回归：{res}")
                if res["coordY"] < 0 or res["techY"] < 0 or res["coordY"] > res["techY"]:
                    failures.append(f"{label} 合婚坐标/技术细节顺序回归：{res}")
                if res["h2use"] != "#i-heart" or res["citeUse"] != "#i-calendar" or \
                        res["coordUse"] != "#i-compass" or \
                        res["actUses"][:4] != ["#i-chat", "#i-download", "#i-heart", "#i-link"]:
                    failures.append(f"{label} 合婚结果本地 SVG 回归：{res}")
                if res["dayunUse"] not in ("", "#i-calendar"):
                    failures.append(f"{label} 合婚大运图标回归：{res}")
                if res["heads"] != ["你", "TA"] or res["headUses"] != ["#i-user", "#i-user"]:
                    failures.append(f"{label} 合婚人物块兜底回归：{res}")
                if not res["score"].isdigit() or len(res["actions"]) != 4 or \
                        any(a["h"] < 43.0 or a["mt"] != "0px" for a in res["actions"]):
                    failures.append(f"{label} 合婚分数/动作触控回归：{res}")
                if label == "desktop":
                    if res["bearW"] > 201:
                        failures.append(f"{label} 合婚桌面小熊过大：{res}")
                elif res["bearW"] > 169:
                    failures.append(f"{label} 合婚移动小熊未紧凑：{res}")
                ctx.close()

            # 3) 明星抽屉真实展开仍出候选，不被本轮重排破坏。
            ctx = browser.new_context(viewport={"width": 390, "height": 844})
            ctx.add_init_script(seed_with_cp())
            page = ctx.new_page()
            errors = []
            page.on("pageerror", lambda e: errors.append(str(e)))
            page.goto(f"{base}/?view=hehun", wait_until="domcontentloaded")
            page.wait_for_selector("#celebDrawer", timeout=10000)
            page.evaluate("document.querySelector('#celebDrawer').open=true")
            page.wait_for_selector(".celeb-chip", timeout=8000)
            cn = page.locator(".celeb-chip").count()
            print("hehun celeb count", cn)
            if errors or cn < 10:
                failures.append(f"明星合盘抽屉候选回归：count={cn} errors={errors}")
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
        print("probe_round39_hehun_hierarchy FAIL")
        for f in failures:
            print(" -", f)
        return 1
    print("probe_round39_hehun_hierarchy PASS")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
