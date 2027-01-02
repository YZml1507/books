"""probe_round56_secondlayer_discoverability.py — 第五十六轮二层/条件功能可发现性回归闸。

用户可见口径：
  1. 签册、许愿瓶、烦恼粉碎机、写给未来的自己、心情罐子、穿搭、
     更多今日线索不再是无边框灰字，而是带本地图标、虚线/细边、
     柔底、chevron 或 CTA、44px+ 命中的二层功能行。
  2. 咒语册与心情罐子零数据也可见并教学；「收进咒语册」按钮有文字，
     咒语册胶囊点击能真实进入空册页。
  3. 有数据时入口 scent 仍准确；深浅色、桌面/移动/窄屏无横向溢出和 JS 错误。

退出码：0 全绿；1 有回归；2 环境不可用。
"""
from __future__ import annotations

import http.client
import json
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

# 今日咒语按日期哈希轮换；收藏态 fixture 必须跟着当天咒语走，
# 不能写死池子里某一句（否则跨天后按钮仍是“收进咒语册”）。
from web.services import _day_mantra  # noqa: E402

TODAY = date.today().isoformat()


def free_port(p: int) -> bool:
    with socket.socket() as s:
        return s.connect_ex(("127.0.0.1", p)) != 0


def seed_script(with_data: bool, theme: str = "") -> str:
    js = (
        "localStorage.setItem('xmguest','1');"
        "localStorage.setItem('welcomed','1');"
        "localStorage.setItem('me',JSON.stringify({y:1995,m:5,d:20,h:9,g:'女',n:'阿雪'}));"
        f"localStorage.setItem('dailyRevealed:{TODAY}','1');"
        "localStorage.setItem('wishbottle',JSON.stringify({t:'今年顺利一点',ts:Date.now()-86400000}));"
    )
    if theme:
        js += f"localStorage.setItem('uiTheme','{theme}');"
    if with_data:
        js += (
            "for(let i=13;i>=0;i--){const d=new Date();d.setDate(d.getDate()-i);"
            "const k=d.getFullYear()+'-'+String(d.getMonth()+1).padStart(2,'0')+'-'+"
            "String(d.getDate()).padStart(2,'0');localStorage.setItem('mood:'+k,String(i%4));}"
            "localStorage.setItem('mantraFav',JSON.stringify([{t:" + json.dumps(_day_mantra(TODAY), ensure_ascii=False) + ",d:'" + TODAY + "',ts:Date.now()}]));"
        )
    return js


def main() -> int:
    try:
        from playwright.sync_api import sync_playwright
    except ImportError:
        print("probe_round56_secondlayer_discoverability SKIP-ENV: playwright 未安装")
        return 2
    app_port = next((p for p in range(8790, 8815) if free_port(p)), None)
    if app_port is None:
        print("probe_round56_secondlayer_discoverability SKIP-ENV: 无空闲端口")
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
            print("probe_round56_secondlayer_discoverability SKIP-ENV: 服务未就绪")
            return 2
        base = f"http://127.0.0.1:{app_port}"
        audit_js = """() => {
          const q=(s)=>document.querySelector(s);
          const rows=[...document.querySelectorAll(
            '.ck-album>summary,.fl-done>summary,.mood-jar-fold>summary,.dp-more>summary,.outfit-kit>summary,.ck-fl-sum'
          )].map(e=>{
            const r=e.getBoundingClientRect(),cs=getComputedStyle(e),af=getComputedStyle(e,'::after');
            const icon=e.querySelector('.subfeature-icon');
            const ir=icon?icon.getBoundingClientRect():null;
            return {tag:e.tagName,cls:e.parentElement?e.parentElement.className:e.className,
              ownCls:e.className,text:e.innerText,vis:e.checkVisibility(),x:r.x,w:r.width,h:r.height,
              bg:cs.backgroundColor,bw:parseFloat(cs.borderTopWidth),bs:cs.borderTopStyle,
              icon:!!icon,iw:ir&&ir.width,ih:ir&&ir.height,
              chev:{w:parseFloat(af.width),h:parseFloat(af.height)},
              systemEmoji:/[📒🫙🗑️🏮]/.test(e.innerText)};
          });
          const mj=q('#dailyMoodJar'),mjc=mj&&mj.firstElementChild;
          const mb=q('#dailyMantraBook'),mbc=mb&&mb.firstElementChild;
          const fav=q('#mantraFav');
          const jarDetails=q('.mood-jar-fold');
          const dp=q('.dp-more>summary');
          const outfit=q('.outfit-kit>summary');
          const ckAlbum=q('.ck-album');
          return {rows,
            moodJar:{hidden:mj&&mj.hidden,text:mjc&&mjc.innerText,vis:mjc&&mjc.checkVisibility(),
              h:mjc&&mjc.getBoundingClientRect().height,bg:mjc&&getComputedStyle(mjc).backgroundColor,
              icon:mjc&&!!mjc.querySelector('.subfeature-icon')},
            mantraBook:{hidden:mb&&mb.hidden,text:mbc&&mbc.innerText,vis:mbc&&mbc.checkVisibility(),
              h:mbc&&mbc.getBoundingClientRect().height,bg:mbc&&getComputedStyle(mbc).backgroundColor,
              bw:mbc&&parseFloat(getComputedStyle(mbc).borderTopWidth),icon:mbc&&!!mbc.querySelector('svg')},
            fav:{text:fav&&fav.innerText,h:fav&&fav.getBoundingClientRect().height,
              vis:fav&&fav.checkVisibility(),aria:fav&&fav.getAttribute('aria-label')},
            jarDetails:!!jarDetails,dp:!!dp,outfit:!!outfit,
            wishText:(q('.ck-wish>summary')||{innerText:''}).innerText,
            albumOpen:ckAlbum&&ckAlbum.open,
            overflow:document.documentElement.scrollWidth-document.documentElement.clientWidth};
        }"""

        def open_layers(page) -> None:
            page.evaluate("""() => {
              ['dailyJournal','djPersonalFold','djShopFold','djLuckyFold'].forEach(id=>{
                const d=document.getElementById(id); if(d) d.open=true;
              });
              const ck=document.querySelector('.ck-journal'); if(ck) ck.open=true;
            }""")
            page.wait_for_timeout(180)

        def audit(page, label: str, with_data: bool) -> None:
            open_layers(page)
            data = page.evaluate(audit_js)
            if len(data["rows"]) < 6:
                failures.append(f"{label} 二层功能行数量不足：{len(data['rows'])} {data['rows']}")
            for row in data["rows"]:
                if not row["vis"] or row["h"] < 44 or row["bw"] < 1:
                    failures.append(f"{label} 二层行不可见/命中/边框不足：{row}")
                if row["bg"] in ("rgba(0, 0, 0, 0)", "transparent"):
                    failures.append(f"{label} 二层行仍是无底色裸文字：{row}")
                if not row["icon"] or abs((row["iw"] or 0) - 24) > 1.5:
                    failures.append(f"{label} 二层行本地 24px 图标缺失：{row}")
                if row["systemEmoji"]:
                    failures.append(f"{label} 二层行仍依赖系统 emoji：{row}")
                if row["tag"] == "SUMMARY" and ((row["chev"]["w"] or 0) < 5 or (row["chev"]["h"] or 0) < 5):
                    failures.append(f"{label} 二层 details 行缺少 chevron：{row}")
            mj = data["moodJar"]
            if mj["hidden"] or not mj["vis"] or not mj["icon"] or (mj["h"] or 0) < 44:
                failures.append(f"{label} 心情罐子入口不可见/缺图标/命中不足：{mj}")
            if with_data:
                if not data["jarDetails"]:
                    failures.append(f"{label} 已解锁后心情罐子 details 未出现：{data}")
            elif "点一个心情开始攒" not in (mj["text"] or ""):
                failures.append(f"{label} 零记录心情罐子缺少教学 scent：{mj}")
            mb = data["mantraBook"]
            if mb["hidden"] or not mb["vis"] or not mb["icon"] or (mb["h"] or 0) < 44 or (mb["bw"] or 0) < 1:
                failures.append(f"{label} 咒语册入口不可见/图标/命中/边框不足：{mb}")
            if with_data:
                if "已攒 1 句" not in (mb["text"] or ""):
                    failures.append(f"{label} 有收藏时咒语册 scent 错误：{mb}")
            elif "收来的好句子放这里" not in (mb["text"] or ""):
                failures.append(f"{label} 零收藏咒语册缺少教学 scent：{mb}")
            fav = data["fav"]
            want_fav = "已在咒语册" if with_data else "收进咒语册"
            if want_fav not in (fav["text"] or "") or (fav["h"] or 0) < 44:
                failures.append(f"{label} 今日咒语收藏钮仍无明确文字/命中不足：{fav}")
            if "愿望躺了 1 天" not in data["wishText"]:
                failures.append(f"{label} 许愿瓶动态 scent 未保留：{data['wishText']}")
            if not data["dp"] or not data["outfit"]:
                failures.append(f"{label} 更多今日线索/今日穿搭 details 缺失：{data}")
            if data["overflow"] > 0:
                failures.append(f"{label} 横向溢出 {data['overflow']}")
            return data

        with sync_playwright() as pw:
            browser = pw.chromium.launch()
            for label, vp, with_data in (
                ("desktop1280-data", {"width": 1280, "height": 800}, True),
                ("mobile390-empty", {"width": 390, "height": 844}, False),
                ("narrow320-empty", {"width": 320, "height": 568}, False),
            ):
                ctx = browser.new_context(viewport=vp)
                ctx.add_init_script(seed_script(with_data))
                page = ctx.new_page()
                errors: list[str] = []
                page.on("pageerror", lambda e: errors.append(str(e)))
                page.goto(base + "/", wait_until="domcontentloaded")
                page.wait_for_timeout(1500)
                audit(page, label, with_data)

                # 键盘开合签册：二层 details 也必须可读屏/键盘操作。
                page.evaluate("() => { const a=document.getElementById('checkinAlbum').closest('.ck-album'); a.open=false; }")
                page.evaluate("() => { const a=document.getElementById('checkinAlbum').closest('.ck-album'); a.querySelector('summary').focus(); }")
                page.keyboard.press("Enter")
                page.wait_for_timeout(140)
                if not page.evaluate("document.getElementById('checkinAlbum').closest('.ck-album').open"):
                    failures.append(f"{label} 键盘 Enter 不能展开签册")

                # 咒语册胶囊真实进入完整空册/收藏册页，而不是只当说明文字。
                page.evaluate("document.querySelector('.mantra-book-link').click()")
                page.wait_for_timeout(240)
                nav = page.evaluate("""() => ({
                  view:document.body.dataset.view,
                  title:(document.querySelector('#view-mantra h2')||{textContent:''}).textContent,
                  visible:(document.querySelector('#view-mantra')||{checkVisibility:()=>false}).checkVisibility(),
                  cells:document.querySelectorAll('#mantraBookBody .mb-cell').length
                })""")
                if nav["view"] != "mantra" or "咒语册" not in nav["title"] or not nav["visible"]:
                    failures.append(f"{label} 咒语册胶囊未进入完整册页：{nav}")
                if with_data and nav["cells"] < 1:
                    failures.append(f"{label} 有收藏时册页没有内容格：{nav}")
                if errors:
                    failures.append(label + " 页面 JS 错误：" + " | ".join(errors[:3]))
                ctx.close()

            # 深色主题：二层行不能退回透明裸文字，空态教学仍可见。
            ctx = browser.new_context(viewport={"width": 390, "height": 844})
            ctx.add_init_script(seed_script(False, "dark"))
            page = ctx.new_page()
            errors = []
            page.on("pageerror", lambda e: errors.append(str(e)))
            page.goto(base + "/", wait_until="domcontentloaded")
            page.wait_for_timeout(1500)
            audit(page, "mobile390-dark-empty", False)
            if page.evaluate("document.documentElement.getAttribute('data-theme')") != "dark":
                failures.append("深色主题未生效，无法验证 R56 暗色二层行")
            if errors:
                failures.append("深色页面 JS 错误：" + " | ".join(errors[:3]))
            ctx.close()
            browser.close()

        if failures:
            print("probe_round56_secondlayer_discoverability FAIL")
            for f in failures[:40]:
                print("-", f)
            return 1
        print("probe_round56_secondlayer_discoverability PASS")
        return 0
    finally:
        srv.terminate()
        try:
            srv.wait(timeout=5)
        except subprocess.TimeoutExpired:
            srv.kill()


if __name__ == "__main__":
    raise SystemExit(main())
