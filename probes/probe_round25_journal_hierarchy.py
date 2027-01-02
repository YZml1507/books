"""probe_round25_journal_hierarchy.py — 第二十五轮手账分组闸。

用户可见口径：
  1. 今日手账小卡分成「今天心情与宜忌 / 给你的专属提醒 / 开运小物与分享」。
  2. 心情历默认收起，周记/补记链接不再占两条虚胖整行。
  3. 开运图在横幅里只有一个入口，免责声明落在抽屉最底。
  4. 手账件是缩进列表行，展开才有边界；未来信保持整行 quiet 入口。
  5. 分享墙桌面不再拉成 479px 扁长条，禁用进度不打断可用动作。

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
        print("probe_round25_journal_hierarchy SKIP-ENV: playwright 未安装")
        return 2
    app_port = next((p for p in range(8760, 8785) if free_port(p)), None)
    if app_port is None:
        print("probe_round25_journal_hierarchy SKIP-ENV: 无空闲端口")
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
            print("probe_round25_journal_hierarchy SKIP-ENV: 服务未就绪")
            return 2
        base = f"http://127.0.0.1:{app_port}"
        today = dt.date.today().isoformat()
        yesterday = (dt.date.today() - dt.timedelta(days=1)).isoformat()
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
                    "localStorage.setItem('checkin:" + today + "','安');"
                    "localStorage.setItem('hlask',JSON.stringify([{q:'适合换工作吗',a:'" + yesterday + "',d:'" + yesterday + "'}]));"
                    "for(let i=13;i>=0;i--){const d=new Date();d.setDate(d.getDate()-i);"
                    "const k=d.getFullYear()+'-'+String(d.getMonth()+1).padStart(2,'0')+'-'+String(d.getDate()).padStart(2,'0');"
                    "localStorage.setItem('mood:'+k,String(i%4));}"
                )
                page = ctx.new_page()
                errors: list[str] = []
                page.on("pageerror", lambda e: errors.append(str(e)))
                page.goto(base, wait_until="domcontentloaded")
                page.wait_for_timeout(1300)
                page.evaluate("() => { document.querySelector('#dailyJournal').open = true; document.querySelector('#djMoreFold').open = true; document.querySelector('#djPersonalFold').open = true; document.querySelector('#djLuckyFold').open = true; document.querySelector('.ck-journal').open = true; document.querySelector('.ck-journal-more').open = true; }")
                page.wait_for_timeout(300)
                info = page.evaluate("""() => {
                  const q=s=>document.querySelector(s), qa=s=>[...document.querySelectorAll(s)];
                  const r=e=>e?e.getBoundingClientRect().toJSON():null;
                  const y=e=>e?e.getBoundingClientRect().top+scrollY:null;
                  const x=e=>e?e.getBoundingClientRect().left:null;
                  const inhost=(sel,host)=>{const n=q(sel);return !!(n&&n.closest(host));};
                  const dj=q('#dailyJournal'), body=q('#dailyJournalBody');
                  const kids=body?[...body.children].map(n=>n.className||n.id||n.tagName):[];
                  const mood=q('#moodRow'), mh=q('#moodHistory');
                  const links=qa('.mood-week-link-wrap').map(n=>r(n));
                  const banner=q('#wapBanner'), wap=q('#dailyWap'), ghost=q('.daily-ghost-grid');
                  const shareRow=q('.ck-share-row');
                  const shares=qa('.ck-share-row .checkin-share').map(b=>({id:b.id,dis:b.disabled,x:b.getBoundingClientRect().left,y:b.getBoundingClientRect().top+scrollY,w:b.getBoundingClientRect().width,h:b.getBoundingClientRect().height,fw:getComputedStyle(b).fontWeight}));
                  const label=q('.ck-group-journal');
                  const rows=qa('.ck-group-journal ~ .ck-album, .ck-group-journal ~ .ck-fl').map(n=>({cls:n.className,x:n.getBoundingClientRect().left,w:n.getBoundingClientRect().width,y:n.getBoundingClientRect().top+scrollY}));
                  const fl=q('.ck-fl'), flBtn=q('#flWrite');
                  const wish=q('.ck-wish');
                  if (wish) wish.open=true;
                  const wishOpen=wish?{border:getComputedStyle(wish).borderTopWidth,bg:getComputedStyle(wish).backgroundColor,radius:getComputedStyle(wish).borderTopLeftRadius}:null;
                  const trow=q('.daily-tomorrow-row');
                  return {
                    sections:qa('.dj-section-title').map(n=>n.textContent.trim()),
                    kids, journalH:r(dj).height,
                    moodIn:inhost('#moodRow','#djTodayBody'), metaIn:inhost('#dailyCard .daily-meta','#djTodayBody'),
                    xzIn:inhost('#dailyXingzuo','#djTodayMoreBody'),
                    personalIn:inhost('#dailyPersonal','#djPersonalBody'),
                    recallIn:inhost('#dailyRecall','#djTodayMoreBody'),
                    tomorrowIn:!!(trow&&trow.closest('#djTodayBody')&&q('#dailyTomorrow')&&q('#dailyTomorrow').parentElement===trow&&q('#dailyTomorrowShare')&&q('#dailyTomorrowShare').closest('#djLuckyBody')),
                    bannerIn:inhost('#wapBanner','#djLuckyBody'), wapIn:!!(wap&&wap.closest('#wapBanner')),
                    noOldGo:!q('#wapBannerGo'), ghostIds:ghost?[...ghost.querySelectorAll('button')].map(b=>b.id):[],
                    disclaimerLast:!!(body&&body.lastElementChild&&body.lastElementChild.classList.contains('daily-disclaimer')),
                    moodH:mood?mood.getBoundingClientRect().height:null,
                    moodHist:!!mh, moodHistOpen:mh?mh.open:null, moodHistHidden:mh?mh.hidden:null,
                    linkRows:links.length?Math.max(...links.map(a=>a.top))-Math.min(...links.map(a=>a.top)):0,
                    bannerH:banner?banner.getBoundingClientRect().height:null,
                    shareW:shareRow?shareRow.getBoundingClientRect().width:null,shareH:shareRow?shareRow.getBoundingClientRect().height:null,shares,
                    labelX:x(label), rows, flW:fl?fl.getBoundingClientRect().width:null,
                    flBtnW:flBtn?flBtn.getBoundingClientRect().width:null,
                    albumW:q('.ck-album')?q('.ck-album').getBoundingClientRect().width:null,
                    wishOpen, outfitOrder:(()=>{const n=q('#dailyOutfit');return n?getComputedStyle(n).order:null})(),
                    overflowX:document.documentElement.scrollWidth>document.documentElement.clientWidth
                  };
                }""")
                print(label, info)
                want_sections = ["今天心情与宜忌", "更多手账", "给你的专属提醒", "开运小物与分享"]
                if info["sections"] != want_sections:
                    failures.append(f"{label} 今日手账三段标题错误：{info['sections']}")
                for key in ("moodIn","metaIn","xzIn","personalIn","recallIn","tomorrowIn","bannerIn","wapIn","noOldGo","disclaimerLast"):
                    if not info[key]:
                        failures.append(f"{label} 手账结构归位失败 {key}: {info}")
                if info["ghostIds"] != ["shareDaily", "shareLucky"]:
                    failures.append(f"{label} ghost 区仍有重复/缺失入口：{info['ghostIds']}")
                want_open = label == "desktop"
                if not info["moodHist"] or info["moodHistHidden"] or info["moodHistOpen"] != want_open:
                    failures.append(f"{label} 心情历响应式披露状态错误：{info}")
                if info["moodH"] is not None and info["moodH"] > (260 if label == "desktop" else 210):
                    failures.append(f"{label} 心情行仍虚胖：{info['moodH']}")
                if info["linkRows"] and info["linkRows"] > 8:
                    failures.append(f"{label} 周记/补记链接仍分多行：{info['linkRows']}")
                if info["bannerH"] is not None:
                    limit = 180 if label == "desktop" else 156
                    if info["bannerH"] > limit:
                        failures.append(f"{label} 开运横幅过高：{info['bannerH']}")
                enabled = [b for b in info["shares"] if not b["dis"]]
                disabled = [b for b in info["shares"] if b["dis"]]
                if label == "desktop":
                    wide = [b for b in info["shares"] if b["w"] > 360]
                    if wide:
                        failures.append(f"{label} 分享墙桌面按钮仍过宽：{wide}")
                if enabled and disabled:
                    last_enabled = max(b["y"] for b in enabled)
                    first_disabled = min(b["y"] for b in disabled)
                    if first_disabled < last_enabled - 2:
                        failures.append(f"{label} 禁用分享进度未沉底：{info['shares']}")
                main = next((b for b in info["shares"] if b["id"] == "checkinShare"), None)
                if main and int(main["fw"]) < 700:
                    failures.append(f"{label} 主分享动作无权重：{main}")
                if info["labelX"] is not None and info["rows"]:
                    bad_indent = [r for r in info["rows"] if r["x"] < info["labelX"] + 6]
                    if bad_indent:
                        failures.append(f"{label} 手账件未缩进：{bad_indent}")
                    widths = [r["w"] for r in info["rows"]]
                    if max(widths) - min(widths) > 3:
                        failures.append(f"{label} 手账件行宽不齐：{info['rows']}")
                if info["flBtnW"] is not None and info["flW"] is not None and info["flBtnW"] < info["flW"] * .55:
                    failures.append(f"{label} 未来信入口仍不是整行：{info}")
                if not info["wishOpen"] or float(info["wishOpen"]["border"].replace('px','')) < 1:
                    failures.append(f"{label} 展开手账件无边界：{info['wishOpen']}")
                if info["outfitOrder"] != "9":
                    failures.append(f"{label} 穿搭卡未置尾：{info['outfitOrder']}")
                if info["overflowX"]:
                    failures.append(f"{label} 出现横向溢出")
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
        print("probe_round25_journal_hierarchy FAIL")
        for f in failures:
            print(" -", f)
        return 1
    print("probe_round25_journal_hierarchy PASS")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
