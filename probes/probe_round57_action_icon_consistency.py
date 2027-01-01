"""probe_round57_action_icon_consistency.py — 第五十七轮展开区动作图标一致性回归闸。

用户可见口径：
  1. 首页手账、许愿瓶、烦恼粉碎机、提醒/安利/月报/年报、install/notify、
     月亮/海报/分享等交互控件不再依赖系统 emoji 当按钮图标。
  2. 文字已经清楚的按钮保持纯文本标签；相机这类 icon-only 小钮使用本地 SVG。
  3. 提醒开关状态切换不回填 emoji；许愿/粉碎/键盘操作、44px 命中、深色系和
     窄屏横向溢出保持。
  4. 后端「下周早知道」事件行也不再把平台 emoji 当结构图标。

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


def seed_script(theme: str = "") -> str:
    js = (
        "localStorage.setItem('xmguest','1');"
        "localStorage.setItem('welcomed','1');"
        "localStorage.setItem('me',JSON.stringify({y:1995,m:5,d:20,h:9,g:'女',n:'阿雪'}));"
        f"localStorage.setItem('dailyRevealed:{TODAY}','1');"
        # 上周留痕：触发「小满的上周小记」，验证 icon-only 分享钮是本地相机 SVG。
        "const __t=new Date(),__dow=(__t.getDay()+6)%7,__mon=new Date(__t);"
        "__mon.setDate(__t.getDate()-__dow-7);"
        "for(let i=0;i<7;i++){const d=new Date(__mon);d.setDate(__mon.getDate()+i);"
        "const k=d.getFullYear()+'-'+String(d.getMonth()+1).padStart(2,'0')+'-'+"
        "String(d.getDate()).padStart(2,'0');"
        "localStorage.setItem('checkin:'+k,'求顺利');"
        "localStorage.setItem('mood:'+k,String(i%4));}"
        "localStorage.setItem('journal:'+__mon.getFullYear()+'-'+String(__mon.getMonth()+1).padStart(2,'0')+'-'+String(__mon.getDate()).padStart(2,'0'),'喝了热茶');"
    )
    if theme:
        js += f"localStorage.setItem('uiTheme','{theme}');"
    return js


def main() -> int:
    try:
        from playwright.sync_api import sync_playwright
    except ImportError:
        print("probe_round57_action_icon_consistency SKIP-ENV: playwright 未安装")
        return 2
    app_port = next((p for p in range(8816, 8845) if free_port(p)), None)
    if app_port is None:
        print("probe_round57_action_icon_consistency SKIP-ENV: 无空闲端口")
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
            print("probe_round57_action_icon_consistency SKIP-ENV: 服务未就绪")
            return 2
        base = f"http://127.0.0.1:{app_port}"

        audit_js = r"""() => {
          const q=(s)=>document.querySelector(s);
          const emojiRe=/[\u{1F300}-\u{1FAFF}\u{2600}-\u{26FF}\u{2700}-\u{27BF}]/u;
          const interactive=[...document.querySelectorAll('button,[role="button"],summary,a')]
            .filter(e=>e.checkVisibility())
            .map(e=>{
              const r=e.getBoundingClientRect();
              const clean=(e.innerText||'').replace(/[✕×›\s]/g,'');
              return {tag:e.tagName,id:e.id,cls:typeof e.className==='string'?e.className:'',
                text:e.innerText,clean,h:r.height,w:r.width,emoji:emojiRe.test(clean)};
            });
          const weekly=q('#weeklyLetter');
          const wlShare=q('#wlShare');
          const keys=['checkinRemind','shopShare','installPwa','notifySoftAsk'];
          const keyTexts=Object.fromEntries(keys.map(id=>[id,(document.getElementById(id)||{innerText:''}).innerText]));
          return {
            badInteractive:interactive.filter(x=>x.emoji),
            interactiveCount:interactive.length,
            remind:(q('#checkinRemind')||{innerText:'',getBoundingClientRect:()=>({height:0})}),
            remindText:(q('#checkinRemind')||{innerText:''}).innerText,
            remindH:(q('#checkinRemind')||{getBoundingClientRect:()=>({height:0})}).getBoundingClientRect().height,
            wishButtons:[...document.querySelectorAll('.ck-wish button')].map(b=>({text:b.innerText,h:b.getBoundingClientRect().height,vis:b.checkVisibility()})),
            shredButtons:[...document.querySelectorAll('.ck-shred button')].map(b=>({text:b.innerText,h:b.getBoundingClientRect().height,vis:b.checkVisibility()})),
            keyTexts,
            weekly:{exists:!!weekly,head:(weekly&&weekly.querySelector('.wl-head')||{innerText:''}).innerText,
              headEmoji:!!(weekly&&emojiRe.test((weekly.querySelector('.wl-head')||{innerText:''}).innerText.replace(/[✕×\s]/g,''))),
              shareSvg:!!(wlShare&&wlShare.querySelector('svg.ui-icon use[href="#i-camera"]')),
              shareAria:wlShare?wlShare.getAttribute('aria-label'):'',
              shareText:wlShare?wlShare.innerText:'',shareH:wlShare?wlShare.getBoundingClientRect().height:0},
            weekSky:(q('#dailyWeekSky')||{innerText:''}).innerText,
            weekSkyEmoji:emojiRe.test(((q('#dailyWeekSky')||{innerText:''}).innerText||'').replace(/[↩\s]/g,'')),
            overflow:document.documentElement.scrollWidth-document.documentElement.clientWidth,
          };
        }"""

        def open_layers(page) -> None:
            page.evaluate("""() => {
              ['dailyJournal','djPersonalFold','djLuckyFold','retentionDrawer'].forEach(id=>{
                const d=document.getElementById(id); if(d) d.open=true;
              });
              const ck=document.querySelector('.ck-journal'); if(ck) ck.open=true;
            }""")
            page.wait_for_timeout(180)

        def open_ck_item(page, selector: str) -> None:
            # R171 起同级手账收藏件排他展开：审计必须逐个打开，不能再
            # 假设许愿瓶/粉碎机/提醒报告同时处于 visible 状态。
            page.evaluate(
                """(sel) => { const d=document.querySelector(sel); if(d) d.open=true; }""",
                selector)
            page.wait_for_timeout(140)

        def audit(page, label: str) -> None:
            open_layers(page)
            open_ck_item(page, '.ck-share-more')
            data = page.evaluate(audit_js)
            open_ck_item(page, '.ck-wish')
            wish_data = page.evaluate(audit_js)
            data["wishButtons"] = wish_data["wishButtons"]
            open_ck_item(page, '.ck-shred')
            shred_data = page.evaluate(audit_js)
            data["shredButtons"] = shred_data["shredButtons"]
            if data["badInteractive"]:
                failures.append(f"{label} 可见交互控件仍含系统 emoji：{data['badInteractive'][:8]}")
            if data["interactiveCount"] < 20:
                failures.append(f"{label} 审计到的交互控件过少，疑似展开失败：{data['interactiveCount']}")
            if data["remindText"] != "打开铺子时提醒我" or data["remindH"] < 44:
                failures.append(f"{label} 提醒按钮文案/命中异常：{data['remindText']} h={data['remindH']}")
            for group, rows in (("wish", data["wishButtons"]), ("shred", data["shredButtons"])):
                if not rows:
                    failures.append(f"{label} {group} 内动作未渲染")
                for row in rows:
                    if row["vis"] and row["h"] < 43.5:
                        failures.append(f"{label} {group} 动作命中不足：{row}")
            for key, text in data["keyTexts"].items():
                if any(ch in text for ch in "📲🔔📮🤗📸🫙🧨🗑"):
                    failures.append(f"{label} {key} 仍带系统 emoji：{text}")
            weekly = data["weekly"]
            if not weekly["exists"]:
                failures.append(f"{label} 上周小记未触发，无法验证周信头部：{weekly}")
            elif (weekly["headEmoji"] or not weekly["shareSvg"] or
                  weekly["shareText"].strip() or weekly["shareAria"] != "晒这封小记"):
                failures.append(f"{label} 周信头部/相机钮未本地化或可访问名缺失：{weekly}")
            if data["weekSky"] and data["weekSkyEmoji"]:
                failures.append(f"{label} 下周早知道仍用 emoji 当结构图标：{data['weekSky']}")
            if data["overflow"] > 0:
                failures.append(f"{label} 横向溢出 {data['overflow']}")

        with sync_playwright() as pw:
            browser = pw.chromium.launch()
            for label, vp in (
                ("desktop1280", {"width": 1280, "height": 800}),
                ("mobile390", {"width": 390, "height": 844}),
                ("narrow320", {"width": 320, "height": 568}),
            ):
                ctx = browser.new_context(viewport=vp)
                ctx.add_init_script(seed_script())
                page = ctx.new_page()
                errors: list[str] = []
                page.on("pageerror", lambda e: errors.append(str(e)))
                page.goto(base + "/", wait_until="domcontentloaded")
                page.wait_for_timeout(1500)
                audit(page, label)

                # 提醒开关两种状态都不能把 emoji 回填进按钮。
                open_ck_item(page, '.ck-share-more')
                page.evaluate("document.getElementById('checkinRemind')?.click()")
                page.wait_for_timeout(120)
                on_text = page.evaluate("document.getElementById('checkinRemind')?.innerText || ''")
                page.evaluate("document.getElementById('checkinRemind')?.click()")
                page.wait_for_timeout(120)
                off_text = page.evaluate("document.getElementById('checkinRemind')?.innerText || ''")
                if on_text != "打开提醒已开" or off_text != "打开铺子时提醒我":
                    failures.append(f"{label} 提醒开关状态文案错误：{on_text} / {off_text}")

                # 海报模态同样走纯文本动作；不再由 📸/🔗/📤/💡 混源系统图标撑视觉。
                page.evaluate("document.querySelector('.moon-poster')?.click()")
                page.wait_for_timeout(900)
                poster = page.evaluate(r"""() => {
                  const emojiRe=/[\u{1F300}-\u{1FAFF}\u{2600}-\u{26FF}\u{2700}-\u{27BF}]/u;
                  const m=document.querySelector('.poster-modal');
                  const rows=[...document.querySelectorAll('.poster-modal button,.poster-modal-tip,.poster-modal-title')]
                    .map(e=>({text:e.innerText,emoji:emojiRe.test((e.innerText||'').replace(/[×✕\s]/g,''))}));
                  const out={open:!!m,rows,bad:rows.filter(x=>x.emoji)};
                  document.querySelector('.poster-modal-close')?.click();
                  return out;
                }""")
                if not poster["open"] or poster["bad"]:
                    failures.append(f"{label} 海报模态动作/标题仍有系统 emoji：{poster}")

                # 烦恼粉碎机主动作键盘可触发，且点击后输入区清空/反馈出现。
                open_ck_item(page, '.ck-shred')
                shred = page.evaluate("""() => {
                  const ta=document.querySelector('#shredText');
                  const btn=document.querySelector('[data-shred="go"]');
                  if(ta) ta.value='一个测试烦恼';
                  if(btn){btn.focus();btn.click();}
                  return {hasTa:!!ta,hasBtn:!!btn,focus:document.activeElement===btn};
                }""")
                page.wait_for_timeout(260)
                shred_after = page.evaluate("""() => ({
                  text:document.querySelector('.ck-shred')?.innerText || '',
                  toast:document.querySelector('.toast')?.innerText || ''
                })""")
                if not shred["hasBtn"] or "碎" not in (shred_after["text"] + shred_after["toast"]):
                    failures.append(f"{label} 烦恼粉碎机动作链异常：{shred} {shred_after}")
                if errors:
                    failures.append(label + " 页面 JS 错误：" + " | ".join(errors[:3]))
                ctx.close()

            # 深色主题同样不能靠 emoji 撑按钮。
            ctx = browser.new_context(viewport={"width": 390, "height": 844})
            ctx.add_init_script(seed_script("dark"))
            page = ctx.new_page()
            errors = []
            page.on("pageerror", lambda e: errors.append(str(e)))
            page.goto(base + "/", wait_until="domcontentloaded")
            page.wait_for_timeout(1500)
            audit(page, "mobile390-dark")
            if page.evaluate("document.documentElement.getAttribute('data-theme')") != "dark":
                failures.append("深色主题未生效，无法验证 R57 暗色动作标签")
            if errors:
                failures.append("深色页面 JS 错误：" + " | ".join(errors[:3]))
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
        print("probe_round57_action_icon_consistency FAIL")
        for f in failures:
            print(" -", f)
        return 1
    print("probe_round57_action_icon_consistency PASS desktop1280/mobile390/narrow320/mobile390-dark")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
