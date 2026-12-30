#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""R126 渐进式账号转化回归。

判据：
1. 首访墙对新客说“欢迎来到小满”，游客路径在账号表单之前且具主行动重量。
2. 游客第一次打卡且今日心情已记时，奖励区出现一次账号保留提示；
   心情未记、非首次打卡、已登录或已关闭时均不出现。
3. “先不了”可逆地尊重用户退出权（写入关闭偏好并不再出现）；
   “留住这份手账”只带路到真实账号控件，不写账号。
4. 320px/桌面无横向溢出，跨 tab 关闭即时同步。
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

DATE_HELPERS = r"""
function _iso(d){return d.getFullYear()+'-'+String(d.getMonth()+1).padStart(2,'0')+'-'+String(d.getDate()).padStart(2,'0')}
function _shift(n){const d=new Date();d.setDate(d.getDate()+n);return _iso(d)}
"""

BASE_PROFILE = (
    "localStorage.setItem('welcomed','1');"
    "localStorage.setItem('birthdayGifted','1');"
    "localStorage.setItem('me',JSON.stringify({y:1990,m:5,d:15,h:10,g:'f',n:'阿雪'}));"
)

AUDIT_WALL = r"""() => {
  const q=s=>document.querySelector(s);
  const R=e=>{if(!e)return null;const r=e.getBoundingClientRect();return{x:+r.x.toFixed(1),y:+r.y.toFixed(1),h:+r.height.toFixed(1),w:+r.width.toFixed(1),vis:e.checkVisibility()}};
  const wall=q('#authWall'), guest=q('#acctGuest'), login=q('#acctTabLogin'), note=q('.acct-choice-note'), go=q('#acctGo');
  const cs=guest?getComputedStyle(guest):null, gs=go?getComputedStyle(go):null;
  return {
    wallVisible:!!(wall&&wall.checkVisibility()),
    title:(q('.auth-hello-title')||{textContent:''}).textContent,
    sub:(q('.auth-hello-sub')||{textContent:''}).textContent,
    guest:guest?{...R(guest),txt:guest.textContent,bg:cs.backgroundImage,color:cs.color,border:cs.borderTopWidth,fontSize:cs.fontSize}:null,
    login:login?{...R(login),txt:login.textContent}:null,
    go:go?{...R(go),txt:go.textContent,bg:gs.backgroundImage,color:gs.color,border:gs.borderTopWidth}:null,
    note:note?{...R(note),txt:note.textContent}:null,
    domGuestBeforeLogin:!!(guest&&login&&(guest.compareDocumentPosition(login)&Node.DOCUMENT_POSITION_FOLLOWING)),
    xmguest:localStorage.getItem('xmguest'),
    ox:document.documentElement.scrollWidth-document.documentElement.clientWidth
  };
}"""

AUDIT_CARE = r"""() => {
  const q=s=>document.querySelector(s);
  const R=e=>{if(!e)return null;const r=e.getBoundingClientRect();return{x:+r.x.toFixed(1),y:+r.y.toFixed(1),b:+r.bottom.toFixed(1),h:+r.height.toFixed(1),w:+r.width.toFixed(1),vis:e.checkVisibility()}};
  const care=q('#ckAcctCare'), go=q('#ckAcctCareGo'), no=q('#ckAcctCareNo');
  const reg=q('#acctTabReg'), login=q('#acctTabLogin');
  return {
    ox:document.documentElement.scrollWidth-document.documentElement.clientWidth,
    care:care?{...R(care),txt:care.textContent,inFx:!!care.closest('#checkinFx')}:null,
    go:go?{...R(go),txt:go.textContent}:null,
    no:no?{...R(no),txt:no.textContent}:null,
    moodNext:!!q('#ckMoodNext'), goalNext:!!q('#ckGoalNext'),
    dismissed:localStorage.getItem('acctCareDismissed'),
    account:localStorage.getItem('xmaccount'),
    accountViewActive:!!(q('#view-account')&&q('#view-account').classList.contains('active')),
    regSelected:reg?reg.getAttribute('aria-selected'):null,
    loginSelected:login?login.getAttribute('aria-selected'):null,
    regFocused:document.activeElement===reg,
    nick:(q('#acctNick')||{value:''}).value,
    birthY:(q('#acctY')||{value:''}).value,
    birthM:(q('#acctM')||{value:''}).value,
    birthD:(q('#acctD')||{value:''}).value,
    birthH:(q('#acctH')||{value:''}).value,
    genderF:(q('#acctGF')||{getAttribute:()=>null}).getAttribute('aria-pressed'),
    xmguest:localStorage.getItem('xmguest')
  };
}"""


def seed_care(checkins=1, mood=True, guest=True, dismissed=False, account=False):
    # 新 browser context 本来就是空仓；不要在此 clear——init script 会在
    # reload 时重放，若清空会把“已关闭”偏好也擦掉，测不到真实持久性。
    parts = [DATE_HELPERS, BASE_PROFILE]
    if guest:
        parts.append("localStorage.setItem('xmguest','1');")
    if account:
        parts.append("localStorage.setItem('xmaccount',JSON.stringify({n:'阿雪',p:'123456'}));")
    for i in range(checkins):
        parts.append("localStorage.setItem('checkin:'+_shift(%d),'顺顺签');" % -i)
    parts.append("localStorage.setItem('dailyRevealed:'+_shift(0),'1');")
    if mood:
        parts.append("localStorage.setItem('mood:'+_shift(0),'2');")
    if dismissed:
        parts.append("localStorage.setItem('acctCareDismissed','1');")
    return "".join(parts)


def start_server():
    app_port = next((p for p in range(9976, 10015) if free_port(p)), None)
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


def open_page(browser, base, seed, width=320, height=568, wait_care=False):
    ctx = browser.new_context(
        viewport={"width": width, "height": height}, service_workers="block",
        timezone_id="Asia/Shanghai", locale="zh-CN")
    ctx.add_init_script(seed)
    page = ctx.new_page()
    errors = []
    page.on("pageerror", lambda e: errors.append(str(e)))
    page.goto(base + "/", wait_until="domcontentloaded")
    if wait_care:
        page.wait_for_selector("#checkinFx", state="attached", timeout=10000)
    else:
        page.wait_for_selector("#authWall", state="visible", timeout=10000)
    page.wait_for_timeout(800)
    return ctx, page, errors


def main() -> int:
    try:
        from playwright.sync_api import sync_playwright
    except ImportError:
        print("probe_round126_progressive_account SKIP-ENV: playwright 未安装")
        return 2
    failures = []
    try:
        srv, base = start_server()
    except RuntimeError as exc:
        print("probe_round126_progressive_account SKIP-ENV:", exc)
        return 2
    try:
        with sync_playwright() as pw:
            browser = pw.chromium.launch()

            # 1) 首访墙：不是“欢迎回铺子”；游客路径在账号表单之前且是主行动。
            ctx, page, errors = open_page(browser, base, "localStorage.clear();", width=320, height=568)
            st = page.evaluate(AUDIT_WALL)
            print("first-wall", json.dumps(st, ensure_ascii=False))
            if errors:
                failures.append(f"首访墙 JS错误：{errors[:2]}")
            if not st["wallVisible"]:
                failures.append("首访墙未显示")
            if st["title"] != "欢迎来到小满" or "先逛逛也可以" not in st["sub"]:
                failures.append(f"首访欢迎文案错误：{st['title']} / {st['sub']}")
            if "欢迎回铺子" in st["title"]:
                failures.append("首访仍说欢迎回铺子")
            if not st["domGuestBeforeLogin"] or not st["guest"] or not st["login"] or st["guest"]["y"] >= st["login"]["y"]:
                failures.append(f"游客路径未先于账号表单：{st}")
            if not st["guest"] or "gradient" not in st["guest"]["bg"] or float(st["guest"]["h"]) < 44:
                failures.append(f"游客路径主行动重量/触控不足：{st['guest']}")
            if not st["go"] or "gradient" in st["go"]["bg"]:
                failures.append(f"账号提交在墙内仍抢主行动层级：{st['go']}")
            if not st["note"] or "换手机" not in st["note"]["txt"]:
                failures.append(f"账号收益说明缺失：{st['note']}")
            if st["ox"] > 0:
                failures.append(f"首访墙 320px 横向溢出 {st['ox']}")
            page.click("#acctGuest")
            page.wait_for_timeout(500)
            st2 = page.evaluate(AUDIT_WALL)
            print("guest-enter", json.dumps(st2, ensure_ascii=False))
            if st2["xmguest"] != "1" or st2["wallVisible"]:
                failures.append(f"游客进入失败：{st2}")
            ctx.close()

            # 2) 游客首次打卡+心情已记：奖励区出现账号保留提示，且无其他 investment CTA。
            seed = seed_care(checkins=1, mood=True, guest=True)
            ctx, page, errors = open_page(browser, base, seed, width=320, height=568, wait_care=True)
            st = page.evaluate(AUDIT_CARE)
            print("care-visible", json.dumps(st, ensure_ascii=False))
            if errors:
                failures.append(f"账号提示可见场景 JS错误：{errors[:2]}")
            if not st["care"] or not st["care"]["vis"] or not st["care"]["inFx"]:
                failures.append(f"首次打卡后账号保留提示未在奖励区出现：{st['care']}")
            if st["care"] and ("换手机" not in st["care"]["txt"] or "这台设备" not in st["care"]["txt"]):
                failures.append(f"账号保留收益/边界文案错误：{st['care']['txt']}")
            if not st["go"] or not st["no"] or st["go"]["h"] < 43.5 or st["no"]["h"] < 43.5:
                failures.append(f"账号提示动作触控高度不足：go={st['go']} no={st['no']}")
            if st["moodNext"] or st["goalNext"]:
                failures.append(f"账号提示与心情/目标 CTA 同时出现：{st}")
            if st["ox"] > 0:
                failures.append(f"账号提示 320px 横向溢出 {st['ox']}")

            # 2b) 真实顺序补偿：首次打卡时心情未记，先出现心情接续；
            # 用户记完心情的同一帧，奖励区应立刻换成账号保留提示。
            seed_late_mood = seed_care(checkins=1, mood=False, guest=True)
            ctx_late, page_late, errors_late = open_page(browser, base, seed_late_mood, width=390, height=700, wait_care=True)
            pre = page_late.evaluate(AUDIT_CARE)
            if not pre["moodNext"] or pre["care"] is not None:
                failures.append(f"心情未记前置状态错误：{pre}")
            page_late.click("#ckMoodNext")
            page_late.wait_for_timeout(500)
            page_late.click("#moodRow .mood-b")
            page_late.wait_for_timeout(700)
            st_late = page_late.evaluate(AUDIT_CARE)
            print("care-after-late-mood", json.dumps(st_late, ensure_ascii=False))
            if errors_late:
                failures.append(f"后补心情场景 JS错误：{errors_late[:2]}")
            if not st_late["care"] or not st_late["care"]["vis"]:
                failures.append(f"后补心情后账号提示未即时出现：{st_late}")
            if st_late["moodNext"]:
                failures.append(f"后补心情后心情催促仍未退场：{st_late}")
            ctx_late.close()

            # 3) 先不了：写关闭偏好，重载不再出现；另一 tab 同步退场。
            other = ctx.new_page()
            other.goto(base + "/", wait_until="domcontentloaded")
            other.wait_for_selector("#ckAcctCare", state="visible", timeout=10000)
            page.click("#ckAcctCareNo")
            page.wait_for_timeout(500)
            st = page.evaluate(AUDIT_CARE)
            other_state = other.evaluate(AUDIT_CARE)
            print("care-dismiss", json.dumps({"main": st, "other": other_state}, ensure_ascii=False))
            if st["dismissed"] != "1" or st["care"] is not None:
                failures.append(f"先不了未关闭提示：{st}")
            if other_state["care"] is not None:
                failures.append(f"跨 tab 提示未同步退场：{other_state['care']}")
            page.reload(wait_until="domcontentloaded")
            page.wait_for_timeout(900)
            st_reload = page.evaluate(AUDIT_CARE)
            if st_reload["care"] is not None:
                failures.append(f"关闭后重载仍出现：{st_reload['care']}")
            ctx.close()

            # 4) 留住这份手账：只带路到账号视图并选注册分段，不写账号。
            ctx, page, errors = open_page(browser, base, seed, width=390, height=700, wait_care=True)
            page.click("#ckAcctCareGo")
            page.wait_for_timeout(900)
            st = page.evaluate(AUDIT_CARE)
            print("care-go", json.dumps(st, ensure_ascii=False))
            if errors:
                failures.append(f"账号带路场景 JS错误：{errors[:2]}")
            if st["dismissed"] != "1":
                failures.append(f"点击留住未记下不再追问：{st['dismissed']}")
            if not st["accountViewActive"]:
                failures.append(f"点击后未进入账号视图：{st}")
            if st["regSelected"] != "true" or not st["regFocused"]:
                failures.append(f"注册分段未选中/聚焦：{st}")
            if st["account"] is not None:
                failures.append(f"带路动作误写账号：{st['account']}")
            if st["nick"] != "阿雪" or st["birthY"] != "1990" or st["birthM"] != "5" or st["birthD"] != "15" or st["birthH"] != "10" or st["genderF"] != "true":
                failures.append(f"既有小档案未预填进注册表：{st}")
            ctx.close()

            # 5) 负例：心情未记优先心情；第二次打卡、已登录、已关闭均不出现账号提示。
            cases = [
                ("mood-first", seed_care(checkins=1, mood=False, guest=True), lambda st: (not st["moodNext"]) or st["care"] is not None),
                ("second-checkin", seed_care(checkins=2, mood=True, guest=True), lambda st: st["care"] is not None or not st["goalNext"]),
                ("logged-in", seed_care(checkins=1, mood=True, guest=True, account=True), lambda st: st["care"] is not None),
                ("already-dismissed", seed_care(checkins=1, mood=True, guest=True, dismissed=True), lambda st: st["care"] is not None),
            ]
            for name, cseed, bad in cases:
                ctx, page, errors = open_page(browser, base, cseed, width=390, height=700, wait_care=True)
                st = page.evaluate(AUDIT_CARE)
                print(name, json.dumps(st, ensure_ascii=False))
                if errors:
                    failures.append(f"{name} JS错误：{errors[:2]}")
                if bad(st):
                    failures.append(f"{name} 账号提示优先级/门禁错误：{st}")
                ctx.close()

            # 6) 桌面深色下首访墙无溢出且结构保留。
            ctx = browser.new_context(viewport={"width": 1280, "height": 800}, service_workers="block", timezone_id="Asia/Shanghai", locale="zh-CN", color_scheme="dark")
            ctx.add_init_script("localStorage.clear();")
            page = ctx.new_page()
            page.goto(base + "/", wait_until="domcontentloaded")
            page.wait_for_selector("#authWall", state="visible", timeout=10000)
            page.wait_for_timeout(700)
            st = page.evaluate(AUDIT_WALL)
            print("desktop-dark-wall", json.dumps(st, ensure_ascii=False))
            if st["ox"] > 0 or not st["domGuestBeforeLogin"]:
                failures.append(f"桌面深色首访墙布局错误：{st}")
            ctx.close()
            browser.close()
    finally:
        try:
            srv.terminate()
            srv.wait(timeout=8)
        except Exception:
            try:
                srv.kill()
            except Exception:
                pass

    if failures:
        print("probe_round126_progressive_account FAIL")
        for f in failures:
            print("-", f)
        return 1
    print("probe_round126_progressive_account PASS")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
