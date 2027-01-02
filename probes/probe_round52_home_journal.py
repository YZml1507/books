"""probe_round52_home_journal.py — 第五十二轮首页回访与今日手账闸。

用户可见口径：
  1. 桌面久归横幅收成一行轻承接，CTA/关闭都是 44px 级命中，不再继承全局按钮 margin；移动端自 R87 起改由标题行零高度小注承接，不再让横幅占位。
  2. 一次性「点第一张卡」toast 退役，不再和横幅叠着盖日卡。
  3. 今日手账内部二级渐进披露：专属提醒、开运分享默认收起但 DOM/功能完整。
  4. lucky/life 动态粒真正归位到对应 section，第一段只保留今日状态主线。
  5. 首页心情 SVG 脸真实可见，不再白线白底或被 `.ui-icon` 基础尺寸盖掉。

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


def main() -> int:
    try:
        from playwright.sync_api import sync_playwright
    except ImportError:
        print("probe_round52_home_journal SKIP-ENV: playwright 未安装")
        return 2
    app_port = next((p for p in range(8760, 8785) if free_port(p)), None)
    if app_port is None:
        print("probe_round52_home_journal SKIP-ENV: 无空闲端口")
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
            print("probe_round52_home_journal SKIP-ENV: 服务未就绪")
            return 2
        base = f"http://127.0.0.1:{app_port}"
        today = dt.date.today().isoformat()
        old_day = (dt.date.today() - dt.timedelta(days=4)).isoformat()
        with sync_playwright() as pw:
            browser = pw.chromium.launch()
            cases = (
                ("desktop", {"width": 1280, "height": 800}, 700),
                ("mobile844", {"width": 390, "height": 844}, 850),
                ("mobile667", {"width": 390, "height": 667}, 850),
                ("narrow568", {"width": 320, "height": 568}, 910),
            )
            for label, vp, journal_limit in cases:
                ctx = browser.new_context(viewport=vp)
                ctx.add_init_script(
                    "localStorage.setItem('xmguest','1');"
                    "localStorage.setItem('welcomed','1');"
                    "localStorage.setItem('me',JSON.stringify({y:1995,m:5,d:20,h:9,g:'女',n:'阿雪'}));"
                    "localStorage.setItem('dailyRevealed:" + today + "','1');"
                    "localStorage.setItem('usage:last','" + old_day + "');"
                )
                page = ctx.new_page()
                errors: list[str] = []
                page.on("pageerror", lambda e: errors.append(str(e)))
                page.goto(base, wait_until="domcontentloaded")
                page.wait_for_function("() => !!window.__lastDaily", timeout=15000)
                page.wait_for_timeout(1800)
                initial = page.evaluate("""() => {
                  const q=s=>document.querySelector(s), qa=s=>[...document.querySelectorAll(s)];
                  const r=e=>e?e.getBoundingClientRect().toJSON():null;
                  const emoji=/\\p{Extended_Pictographic}/u;
                  const ret=q('#returnBanner');
                  const yiji=q('.dm-yiji');
                  const kvs=yiji?[...yiji.querySelectorAll('.dm-kv')].map(n=>({w:n.getBoundingClientRect().width,p:yiji.getBoundingClientRect().width})): [];
                  return {
                    ret:{vis:!!(ret&&ret.checkVisibility()),rect:r(ret),txt:ret?ret.innerText:'',emoji:!!(ret&&emoji.test(ret.innerText)),
                      btns:ret?[...ret.querySelectorAll('button')].map(b=>({id:b.id,w:b.getBoundingClientRect().width,h:b.getBoundingClientRect().height,margin:getComputedStyle(b).marginTop})):[]},
                    note:{vis:!!(q('#iaReturnNote')&&q('#iaReturnNote').checkVisibility()),rect:r(q('#iaReturnNote')),txt:q('#iaReturnNote')?.innerText||''},
                    labelH:r(q('.ia-group[data-group="ask"]>.ia-label'))?.height||0,
                    tipToast:qa('.toast-item').some(n=>n.textContent.includes('日签每天更新')),
                    pairEmoji:!!(q('.dm-pair')&&emoji.test(q('.dm-pair').innerText)),
                    yijiEmoji:!!(yiji&&emoji.test(yiji.innerText)),
                    yijiKvs:kvs,
                    staticSvg:{
                      ret:!!(ret&&ret.querySelector('use[href="#i-leaf"]')),
                      pair:!!(q('.dm-pair')&&q('.dm-pair use[href="#i-leaf"]')&&q('.dm-pair use[href="#i-heart"]')),
                      yiji:!!(yiji&&yiji.querySelector('use[href="#i-check"]')&&yiji.querySelector('use[href="#i-alert"]')),
                      share:!!(q('#shareDaily')&&q('#shareDaily use[href="#i-camera"]')),
                      lucky:!!(q('#shareLucky')&&q('#shareLucky use[href="#i-gem"]')),
                      wap:!!(q('#dailyWap')&&q('#dailyWap use[href="#i-image"]')),
                      swap:!!(q('#wapSwap')&&q('#wapSwap use[href="#i-refresh"]'))
                    },
                    overflowX:document.documentElement.scrollWidth>document.documentElement.clientWidth
                  };
                }""")
                mobile_return_note = vp["width"] <= 560
                if mobile_return_note:
                    if initial["ret"]["vis"]:
                        failures.append(f"{label} 移动端仍用全宽久归横幅占位：{initial['ret']}")
                    if not initial["note"]["vis"] or '小满一直在' not in initial["note"]["txt"]:
                        failures.append(f"{label} 移动端久归小注未出现：{initial['note']}")
                    if initial["labelH"] > 24:
                        failures.append(f"{label} 移动端久归小注撑高标题行：{initial['labelH']}")
                else:
                    if not initial["ret"]["vis"]:
                        failures.append(f"{label} 久归横幅未出现：{initial['ret']}")
                    if initial["note"]["vis"]:
                        failures.append(f"{label} 桌面错误显示移动久归小注：{initial['note']}")
                    rh = initial["ret"]["rect"]["height"] if initial["ret"]["rect"] else 999
                    if rh > 60:
                        failures.append(f"{label} 久归横幅仍虚高 {rh}: {initial['ret']}")
                    if initial["ret"]["emoji"]:
                        failures.append(f"{label} 久归横幅仍依赖系统 emoji：{initial['ret']['txt']}")
                    for b in initial["ret"]["btns"]:
                        if b["w"] < 44 or b["h"] < 44 or b["margin"] != "0px":
                            failures.append(f"{label} 久归横幅按钮触控/间距回归：{b}")
                if initial["tipToast"]:
                    failures.append(f"{label} 一次性日签指路 toast 仍出现")
                if initial["pairEmoji"] or initial["yijiEmoji"]:
                    failures.append(f"{label} 贵人/宜忌首层仍有系统 emoji")
                for k in initial["yijiKvs"]:
                    if k["p"] and k["w"] < k["p"] * .82:
                        failures.append(f"{label} 宜忌仍并排挤成竖列：{k}")
                for k, v in initial["staticSvg"].items():
                    if not v:
                        failures.append(f"{label} 静态高频结构图标未本地化 {k}")
                if initial["overflowX"]:
                    failures.append(f"{label} 回访首屏横向溢出")

                # 打开外层手账，先量二级折叠默认态。DOM click 避免 Playwright 自动滚动。
                page.evaluate("() => { document.querySelector('#dailyJournal').open = true; }")
                page.wait_for_timeout(250)
                closed = page.evaluate("""() => {
                  const q=s=>document.querySelector(s), qa=s=>[...document.querySelectorAll(s)];
                  const r=e=>e?e.getBoundingClientRect().toJSON():null;
                  const face=q('#moodRow .mood-face');
                  const luckyKids=q('#djLuckyBody')?[...q('#djLuckyBody').children].map(n=>n.id||n.className):[];
                  const personalKids=q('#djPersonalBody')?[...q('#djPersonalBody').children].map(n=>n.id||n.className):[];
                  return {
                    journalH:r(q('#dailyJournal')).height,
                    firstH:r(q('#djTodayBody')).height,
                    pfOpen:q('#djPersonalFold').open, lfOpen:q('#djLuckyFold').open,
                    pfSub:q('#djPersonalFold .dj-fold-sub')?.textContent||'', lfSub:q('#djLuckyFold .dj-fold-sub')?.textContent||'',
                    moodFace:face?{w:face.getBoundingClientRect().width,h:face.getBoundingClientRect().height,color:getComputedStyle(face).color,stroke:getComputedStyle(face).stroke,vis:face.checkVisibility()}:null,
                    firstMetaCount:qa('#djTodayBody .daily-meta > .daily-meta-item:not([hidden])').length,
                    luckyInFirst:!!(q('#dailyLucky')&&q('#dailyLucky').closest('#djTodayBody')),
                    luckyKids, personalKids,
                    luckyHost:!!(q('#dailyLucky')&&q('#dailyLucky').closest('#djLuckyBody')),
                    outfitHost:!!(q('#dailyOutfit')&&q('#dailyOutfit').closest('#djLuckyBody')),
                    caiHost:!!(q('#dailyCai')&&q('#dailyCai').closest('#djLuckyBody')),
                    lifeHost:qa('#djPersonalBody > .daily-meta-item:not([hidden])').length,
                    tomorrowHost:!!(q('#dailyTomorrowRow')&&q('#dailyTomorrowRow').closest('#djPersonalBody')),
                    personalDom:!!q('#dailyPersonal'), luckyDom:!!q('#dailyLucky'),
                    dynamicSvg:{
                      sign:!!(q('#dailySignNo')&&q('#dailySignNo use[href="#i-scroll"]')),
                      xz:!!(q('#dxLabel')&&q('#dxLabel use[href="#i-star"]')),
                      lucky:!!(q('#dailyLucky')&&q('#dailyLucky use[href="#i-gem"]')),
                      outfit:!!(q('#dailyOutfit')&&q('#dailyOutfit use[href="#i-hanger"]')),
                      cai:!!(q('#dailyCai')&&q('#dailyCai use[href="#i-compass"]')),
                      tomorrow:!!(q('#dailyTomorrowShare')&&q('#dailyTomorrowShare use[href="#i-camera"]'))
                    },
                    hiddenButDom:{
                      personal:!!q('#dailyPersonal'), tomorrow:!!q('#dailyTomorrow'), lucky:!!q('#dailyLucky'), wap:!!q('#dailyWap')
                    },
                    overflowX:document.documentElement.scrollWidth>document.documentElement.clientWidth
                  };
                }""")
                if closed["journalH"] > journal_limit:
                    failures.append(f"{label} 手账二级收纳后仍过高：{closed['journalH']} > {journal_limit}")
                if closed["pfOpen"] or closed["lfOpen"]:
                    failures.append(f"{label} 二级提醒/开运默认未收起：{closed}")
                if not closed["pfSub"] or not closed["lfSub"]:
                    failures.append(f"{label} 二级折叠缺少信息 scent：{closed}")
                mf = closed["moodFace"]
                if not mf or not mf["vis"] or abs(mf["w"] - 24) > 1 or mf["stroke"] == "rgb(255, 255, 255)":
                    failures.append(f"{label} 首页心情 SVG 脸仍不可读：{mf}")
                if closed["firstMetaCount"] > 3 or closed["luckyInFirst"]:
                    failures.append(f"{label} 第一段仍混入低频开运粒：{closed}")
                if not (closed["luckyHost"] and closed["outfitHost"] and closed["caiHost"]):
                    failures.append(f"{label} lucky 动态粒未归位：{closed['luckyKids']}")
                if closed["lifeHost"] < 1 or not closed["tomorrowHost"]:
                    failures.append(f"{label} life/明日未归入专属提醒：{closed['personalKids']}")
                for k, v in closed["dynamicSvg"].items():
                    if not v:
                        failures.append(f"{label} 动态高频结构图标未本地化 {k}")
                for k, v in closed["hiddenButDom"].items():
                    if not v:
                        failures.append(f"{label} 折叠内容 DOM 缺失 {k}")
                if closed["overflowX"]:
                    failures.append(f"{label} 手账打开后横向溢出")

                # summary 原生键盘路径：Enter 打开专属提醒；开运段用真实 click 路径补齐。
                try:
                    page.locator('#djPersonalFold > summary').first.focus()
                    page.keyboard.press('Enter')
                    page.wait_for_timeout(150)
                except Exception:
                    pass
                if not page.evaluate("document.querySelector('#djPersonalFold').open"):
                    failures.append(f"{label} 专属提醒 summary 键盘 Enter 不可开合")
                page.evaluate("() => { document.querySelector('#djLuckyFold > summary').click(); }")
                page.wait_for_timeout(200)
                opened = page.evaluate("""() => {
                  const q=s=>document.querySelector(s);
                  const vis=s=>{const n=q(s);return !!(n&&n.checkVisibility());};
                  return {pf:q('#djPersonalFold').open,lf:q('#djLuckyFold').open,
                    personal:vis('#dailyPersonal'),tomorrow:vis('#dailyTomorrow'),
                    lucky:vis('#dailyLucky'),outfit:vis('#dailyOutfit'),wap:vis('#dailyWap'),
                    share:vis('#shareDaily'),charm:vis('#shareLucky'),
                    journalH:q('#dailyJournal').getBoundingClientRect().height,
                    overflowX:document.documentElement.scrollWidth>document.documentElement.clientWidth};
                }""")
                for key in ("pf","lf","personal","tomorrow","lucky","outfit","wap","share","charm"):
                    if not opened[key]:
                        failures.append(f"{label} 二级展开后功能不可见 {key}: {opened}")
                if opened["journalH"] <= closed["journalH"]:
                    failures.append(f"{label} 二级展开没有揭示完整内容：{closed['journalH']} -> {opened['journalH']}")
                if opened["overflowX"]:
                    failures.append(f"{label} 二级展开后横向溢出")

                # 桌面 CTA 本身也是承接动作：点「聊聊」当日收起横幅。
                # 移动端 R87 起没有这颗重复 CTA，承接路径是首屏「心里有事」。
                if not mobile_return_note:
                    page.evaluate("() => document.querySelector('#returnChat').click()")
                    page.wait_for_timeout(200)
                    cta = page.evaluate("""() => ({
                      hidden:document.querySelector('#returnBanner').hidden,
                      noteHidden:document.querySelector('#iaReturnNote').hidden,
                      dismissed:localStorage.getItem('returnBannerDismissed'),
                      chatOpen:!!document.querySelector('#recentSidebar.open')
                    })""")
                    if not cta["hidden"] or not cta["noteHidden"] or cta["dismissed"] != today or not cta["chatOpen"]:
                        failures.append(f"{label} 久归 CTA 未承接收起并打开聊天：{cta}")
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
        print("probe_round52_home_journal FAIL")
        for f in failures:
            print(" -", f)
        return 1
    print("probe_round52_home_journal PASS")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
