"""probe_round55_discoverability.py — 第五十五轮功能可发现性回归闸。

用户可见口径：
  1. 手账/签册/提醒/开运/心情历不再是无边框灰字，而是带本地图标、
     明确副标题、边框底色、chevron 与 44px+ 命中的功能展开行。
  2. 「心情历与周复盘」零记录也可见并会教学；有记录时摘要告诉用户
     近 14 天记下了多少天。
  3. summary 展开的是近 14 天预览，「打开心情周记」进入完整 moodweek 页。
  4. 深浅色、桌面/移动/窄屏均无横向溢出和 JS 错误。

退出码：0 全绿；1 有回归；2 环境不可用。
"""
from __future__ import annotations

import http.client
import os
import socket
import subprocess
import sys
import time
from datetime import date

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
for _p in (ROOT, os.path.join(ROOT, "src")):
    if _p not in sys.path:
        sys.path.insert(0, _p)
try:
    sys.stdout.reconfigure(encoding="utf-8")
except Exception:
    pass

TODAY = date.today().isoformat()


def free_port(p: int) -> bool:
    with socket.socket() as s:
        return s.connect_ex(("127.0.0.1", p)) != 0


def seed_script(with_mood: bool, theme: str = "") -> str:
    js = (
        "localStorage.setItem('xmguest','1');"
        "localStorage.setItem('welcomed','1');"
        "localStorage.setItem('me',JSON.stringify({y:1995,m:5,d:20,h:9,g:'女',n:'阿雪'}));"
        f"localStorage.setItem('dailyRevealed:{TODAY}','1');"
    )
    if theme:
        js += f"localStorage.setItem('uiTheme','{theme}');"
    if with_mood:
        js += (
            "for(let i=13;i>=0;i--){const d=new Date();d.setDate(d.getDate()-i);"
            "const k=d.getFullYear()+'-'+String(d.getMonth()+1).padStart(2,'0')+'-'+"
            "String(d.getDate()).padStart(2,'0');localStorage.setItem('mood:'+k,String(i%4));}"
        )
    return js


def main() -> int:
    try:
        from playwright.sync_api import sync_playwright
    except ImportError:
        print("probe_round55_discoverability SKIP-ENV: playwright 未安装")
        return 2
    app_port = next((p for p in range(8790, 8815) if free_port(p)), None)
    if app_port is None:
        print("probe_round55_discoverability SKIP-ENV: 无空闲端口")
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
            print("probe_round55_discoverability SKIP-ENV: 服务未就绪")
            return 2
        base = f"http://127.0.0.1:{app_port}"
        audit_js = """() => {
          const rows=[...document.querySelectorAll(
            '.ck-journal>summary,.daily-journal>summary,.dj-fold>summary,.mood-history>summary'
          )].map(e=>{
            const r=e.getBoundingClientRect(),cs=getComputedStyle(e),af=getComputedStyle(e,'::after');
            const icon=e.querySelector('.disclosure-icon');
            const ir=icon?icon.getBoundingClientRect():null;
            return {cls:e.parentElement.className,id:e.parentElement.id,
              text:e.innerText,vis:e.checkVisibility(),x:r.x,w:r.width,h:r.height,
              bg:cs.backgroundColor,bw:parseFloat(cs.borderTopWidth),
              br:parseFloat(cs.borderTopLeftRadius),icon:!!icon,iw:ir&&ir.width,ih:ir&&ir.height,
              chev:{w:parseFloat(af.width),h:parseFloat(af.height)},
              focusOutline:cs.outlineStyle};
          });
          const mh=document.getElementById('moodHistory');
          const sub=document.getElementById('moodHistorySub');
          const link=document.querySelector('.mood-week-link');
          const bf=document.querySelector('.mood-backfill');
          const br=bf?bf.getBoundingClientRect():null;
          const bc=bf?getComputedStyle(bf):null;
          const lr=link?link.getBoundingClientRect():null;
          const lc=link?getComputedStyle(link):null;
          return {rows,
            mood:{open:mh&&mh.open,hidden:mh&&mh.hidden,empty:mh&&mh.classList.contains('is-empty'),
              sub:sub&&sub.textContent,dots:mh?mh.querySelectorAll('.mood-dot:not(.mood-dot-empty)').length:0,
              note:mh&&mh.querySelector('.mood-empty-note')?mh.querySelector('.mood-empty-note').textContent:''},
            link:!!link,linkText:link&&link.innerText,lw:lr&&lr.width,lh:lr&&lr.height,
            linkBg:lc&&lc.backgroundColor,linkBw:lc&&parseFloat(lc.borderTopWidth),
            backfill:!!bf,bh:br&&br.height,bBg:bc&&bc.backgroundColor,
            bBw:bc&&parseFloat(bc.borderTopWidth),
            overflow:document.documentElement.scrollWidth-document.documentElement.clientWidth,
            oldText:document.body.innerText.includes('看看这周的你')};
        }"""

        def audit(page, label: str, expect_empty: bool, expect_open: bool) -> None:
            page.evaluate("""() => {
              document.querySelector('#dailyJournal').open=true;
              const p=document.getElementById('djPersonalFold'); if(p)p.open=true;
            }""")
            page.wait_for_timeout(120)
            data = page.evaluate(audit_js)
            if len(data["rows"]) != 7:
                failures.append(f"{label} 功能展开行数量异常：{data['rows']}")
            for row in data["rows"]:
                if not row["vis"] or row["h"] < 44 or row["bw"] < 1 or row["br"] < 10:
                    failures.append(f"{label} 展开行不可见/命中/边框/圆角不足：{row}")
                if row["bg"] in ("rgba(0, 0, 0, 0)", "transparent"):
                    failures.append(f"{label} 展开行仍是无底色裸文字：{row}")
                if not row["icon"] or abs((row["iw"] or 0) - 28) > 1 or abs((row["ih"] or 0) - 28) > 1:
                    failures.append(f"{label} 展开行本地图标缺失或尺寸异常：{row}")
                if (row["chev"]["w"] or 0) < 5 or (row["chev"]["h"] or 0) < 5:
                    failures.append(f"{label} 展开行缺少可见 chevron：{row}")
            mood = data["mood"]
            # R170：周记/补记入口收在心情历内部。先记录默认披露态，
            # 再按真实用户路径展开后测量胶囊样式。
            if not mood["open"]:
                page.evaluate("document.querySelector('#moodHistory').open=true")
                page.wait_for_timeout(80)
                expanded0 = page.evaluate(audit_js)
                for key in ("link", "linkText", "lw", "lh", "linkBg", "linkBw",
                            "backfill", "bh", "bBg", "bBw"):
                    data[key] = expanded0[key]
            if mood["hidden"]:
                failures.append(f"{label} 心情历仍被整行隐藏：{mood}")
            if bool(mood["empty"]) != expect_empty:
                failures.append(f"{label} 心情历空态标记错误：{mood}")
            if mood["open"] != expect_open:
                failures.append(f"{label} 心情历默认披露状态错误：{mood}")
            if expect_empty:
                if "先点上面一个心情" not in mood["sub"]:
                    failures.append(f"{label} 零记录 scent 未教学：{mood}")
            else:
                if "近 14 天记下 14 天" not in mood["sub"]:
                    failures.append(f"{label} 有记录 scent 未给出数量：{mood}")
            if not data["link"] or data["linkText"] != "打开心情周记":
                failures.append(f"{label} 完整心情周记入口命名错误：{data['linkText']}")
            if data["oldText"]:
                failures.append(f"{label} 旧的弱语义入口文案仍存在")
            if (data["lh"] or 0) < 40 or (data["linkBw"] or 0) < 1 or \
                    data["linkBg"] in ("rgba(0, 0, 0, 0)", "transparent"):
                failures.append(f"{label} 心情周记入口仍是裸文本链：{data}")
            if expect_empty:
                if not data["backfill"] or (data["bh"] or 0) < 40 or \
                        (data["bBw"] or 0) < 1 or data["bBg"] in ("rgba(0, 0, 0, 0)", "transparent"):
                    failures.append(f"{label} 补记昨天仍不是明确动作胶囊：{data}")
            elif data["backfill"]:
                failures.append(f"{label} 昨天已记录仍出现补记入口：{data}")
            if data["overflow"] > 0:
                failures.append(f"{label} 横向溢出 {data['overflow']}")
            return data

        with sync_playwright() as pw:
            browser = pw.chromium.launch()
            for label, vp, with_mood, expect_open in (
                ("desktop1280-mood", {"width": 1280, "height": 800}, True, True),
                ("mobile390-mood", {"width": 390, "height": 844}, True, False),
                ("narrow320-empty", {"width": 320, "height": 568}, False, False),
            ):
                ctx = browser.new_context(viewport=vp)
                ctx.add_init_script(seed_script(with_mood))
                page = ctx.new_page()
                errors: list[str] = []
                page.on("pageerror", lambda e: errors.append(str(e)))
                page.goto(base + "/", wait_until="domcontentloaded")
                page.wait_for_timeout(1500)
                audit(page, label, not with_mood, expect_open)

                # 键盘开合 summary；窄屏/移动默认关闭，桌面先关再开验证同一契约。
                page.evaluate("document.querySelector('#moodHistory').open=false")
                page.focus("#moodHistory > summary")
                page.keyboard.press("Enter")
                page.wait_for_timeout(160)
                open_after_key = page.evaluate("document.querySelector('#moodHistory').open")
                if not open_after_key:
                    failures.append(f"{label} 键盘 Enter 不能展开心情历")
                expanded = page.evaluate(audit_js)
                if with_mood and expanded["mood"]["dots"] != 14:
                    failures.append(f"{label} 展开后 14 天色点不完整：{expanded['mood']}")
                if not with_mood and "记 2 天后" not in expanded["mood"]["note"]:
                    failures.append(f"{label} 零记录展开后缺少教学空态：{expanded['mood']}")

                # 完整心情周记入口必须真实切到 moodweek，而不是只展开预览。
                page.evaluate("document.querySelector('.mood-week-link').click()")
                page.wait_for_timeout(240)
                nav = page.evaluate("""() => ({
                  view:document.body.dataset.view,
                  visible:document.querySelector('[data-view-panel="moodweek"],#view-moodweek,#moodweek')?.checkVisibility() || false,
                  text:(document.querySelector('#view-moodweek h2')||{textContent:''}).textContent.includes('心情周记')
                })""")
                if nav["view"] != "moodweek" or not nav["text"]:
                    failures.append(f"{label} 打开心情周记未进入完整 moodweek：{nav}")
                if errors:
                    failures.append(label + " 页面 JS 错误：" + " | ".join(errors[:3]))
                ctx.close()

            # 深色主题：功能行不能退回透明裸文字，图标仍要可读。
            ctx = browser.new_context(viewport={"width": 390, "height": 844})
            ctx.add_init_script(seed_script(False, "dark"))
            page = ctx.new_page()
            errors = []
            page.on("pageerror", lambda e: errors.append(str(e)))
            page.goto(base + "/", wait_until="domcontentloaded")
            page.wait_for_timeout(1500)
            audit(page, "mobile390-dark-empty", True, False)
            if page.evaluate("document.documentElement.getAttribute('data-theme')") != "dark":
                failures.append("深色主题未生效，无法验证 R55 暗色功能行")
            if errors:
                failures.append("深色页面 JS 错误：" + " | ".join(errors[:3]))
            ctx.close()
            browser.close()

        if failures:
            print("probe_round55_discoverability FAIL")
            for f in failures[:40]:
                print("-", f)
            return 1
        print("probe_round55_discoverability PASS")
        return 0
    finally:
        srv.terminate()
        try:
            srv.wait(timeout=5)
        except subprocess.TimeoutExpired:
            srv.kill()


if __name__ == "__main__":
    raise SystemExit(main())
