"""probe_round28_visual_details.py — 第二十八轮第一眼字体与可点性细节闸。

用户可见口径：
  1. ZCOOL KuaiLe 只有 Regular/400，品牌与卡片标题不得再被浏览器假加粗。
  2. 首页四签背面用本地小熊圆章，不把 🐻 交给系统 emoji 字体。
  3. 聊天工具详情是低强调虚线收纳行；事后跟进是一行可点语境卡。
  4. 聊天正文 15px/1.65 后，移动矮屏输入框仍可见。

退出码：0 全绿；1 有回归；2 环境不可用。
"""
from __future__ import annotations

import datetime as dt
import http.client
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

from probes.probe_round27_chat_hierarchy import free_port, rich_seed  # noqa: E402


def seed() -> str:
    today = dt.date.today().isoformat()
    return rich_seed(with_event=True) + "\n" + (
        "localStorage.setItem('dailyRevealed:" + today + "','1');"
    )


def main() -> int:
    try:
        from playwright.sync_api import sync_playwright
    except ImportError:
        print("probe_round28_visual_details SKIP-ENV: playwright 未安装")
        return 2
    app_port = next((p for p in range(8785, 8815) if free_port(p)), None)
    if app_port is None:
        print("probe_round28_visual_details SKIP-ENV: 无空闲端口")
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
            print("probe_round28_visual_details SKIP-ENV: 服务未就绪")
            return 2
        base = f"http://127.0.0.1:{app_port}"
        with sync_playwright() as pw:
            browser = pw.chromium.launch()
            for label, vp in (("desktop", {"width": 1280, "height": 800}),
                              ("mobile844", {"width": 390, "height": 844}),
                              ("mobile667", {"width": 390, "height": 667})):
                ctx = browser.new_context(viewport=vp)
                ctx.add_init_script(seed())
                page = ctx.new_page()
                errors: list[str] = []
                page.on("pageerror", lambda e: errors.append(str(e)))
                page.goto(base, wait_until="domcontentloaded")
                page.wait_for_timeout(1400)
                visual = page.evaluate("""async () => {
                  await document.fonts.ready;
                  const q=s=>document.querySelector(s);
                  const cs=n=>n?getComputedStyle(n):null;
                  const back=q('.checkin-opt.ck-back');
                  const aft=back?getComputedStyle(back,'::after'):null;
                  const bef=back?getComputedStyle(back,'::before'):null;
                  const br=back?back.getBoundingClientRect():null;
                  return {
                    brandWeight:cs(q('.brand-title'))?getComputedStyle(q('.brand-title')).fontWeight:'missing',
                    brandFont:getComputedStyle(q('.brand-title')).fontFamily,
                    h2Weight:q('.card h2')?getComputedStyle(q('.card h2')).fontWeight:'missing',
                    sideWeight:getComputedStyle(q('.side-brand')).fontWeight,
                    sideFont:getComputedStyle(q('.side-brand')).fontFamily,
                    backCount:document.querySelectorAll('.checkin-opt.ck-back').length,
                    backH:br?br.height:0,backW:br?br.width:0,
                    afterContent:aft?aft.content:'missing',afterBg:aft?aft.backgroundImage:'',
                    afterW:aft?aft.width:'',afterH:aft?aft.height:'',
                    beforeBg:bef?bef.backgroundImage:'',
                    overflowX:document.documentElement.scrollWidth>document.documentElement.clientWidth
                  };
                }""")
                print(label, visual)
                if visual["brandWeight"] != "400" or "ZCOOL KuaiLe" not in visual["brandFont"]:
                    failures.append(f"{label} 品牌快乐体字重/字体异常：{visual}")
                if visual["h2Weight"] != "400":
                    failures.append(f"{label} 卡片标题仍假加粗：{visual}")
                if visual["sideWeight"] != "400" or "ZCOOL KuaiLe" not in visual["sideFont"]:
                    failures.append(f"{label} 侧栏品牌快乐体异常：{visual}")
                if visual["backCount"] < 4 or visual["backH"] < 43.5:
                    failures.append(f"{label} 四签背面缺失或触控不足：{visual}")
                if "🐻" in visual["afterContent"] or "avatar-xiaoman-cream" not in visual["afterBg"]:
                    failures.append(f"{label} 牌背仍依赖 emoji/未用本地小熊：{visual}")
                if "repeating-linear-gradient" not in visual["beforeBg"]:
                    failures.append(f"{label} 牌背暖纹底层丢失：{visual}")
                if visual["overflowX"]:
                    failures.append(f"{label} 首页横向溢出：{visual}")

                page.evaluate("""() => {
                  const sel=innerWidth<700?'[data-bnav="chat"]':'.func-chat';
                  document.querySelector(sel).click();
                }""")
                page.wait_for_timeout(450)
                chat = page.evaluate("""() => {
                  const q=s=>document.querySelector(s);
                  const tools=q('#chatTools'), sum=tools?tools.querySelector('summary'):null;
                  const fol=q('.chat-empty-follow'), txt=q('.cef-text');
                  const fr=fol?fol.getBoundingClientRect():null;
                  return {
                    toolsBorder:tools?getComputedStyle(tools).borderTopStyle:'',
                    toolsBg:tools?getComputedStyle(tools).backgroundColor:'',
                    summaryColor:sum?getComputedStyle(sum).color:'',
                    summaryWeight:sum?getComputedStyle(sum).fontWeight:'',
                    summaryText:sum?sum.querySelector('.chat-tools-label').textContent:'',
                    chev:!!(sum&&sum.querySelector('.chat-tools-chev')),
                    chevOpenTransform:'',
                    followText:fol?fol.textContent:'',followH:fr?fr.height:0,
                    followTitle:fol?fol.title:'',followAria:fol?fol.getAttribute('aria-label'):'',
                    followHasBell:fol?fol.textContent.includes('🔔'):true,
                    followWhite:txt?getComputedStyle(txt).whiteSpace:'',
                    followOverflow:txt?getComputedStyle(txt).overflow:'',
                    followChev:!!q('.cef-chev'),dot:!!q('.cef-dot')
                  };
                }""")
                print(label + ' chatEmpty', chat)
                if chat["toolsBorder"] != "dashed" or not chat["chev"]:
                    failures.append(f"{label} 工具详情未降为低强调收纳行：{chat}")
                if chat["summaryText"] != "小满记得 3 个话题 · 小工具" or "睡眠质量和人生方" in chat["summaryText"]:
                    failures.append(f"{label} 工具摘要仍半截截断话题：{chat}")
                if chat["followH"] < 43.5 or chat["followH"] > 48 or chat["followHasBell"] or not chat["dot"] or not chat["followChev"]:
                    failures.append(f"{label} 跟进行高度/结构异常：{chat}")
                if chat["followWhite"] != "nowrap" or chat["followOverflow"] != "hidden":
                    failures.append(f"{label} 跟进行未单行省略：{chat}")
                if "明天面试" not in chat["followTitle"] or "接着聊" not in chat["followAria"]:
                    failures.append(f"{label} 跟进完整语境未保留：{chat}")

                # 收纳箭头展开后真实旋转；语境卡点击仍预填完整话题。
                page.evaluate("() => { document.querySelector('#chatTools').open = true; }")
                page.wait_for_timeout(80)
                chev_open = page.evaluate("() => getComputedStyle(document.querySelector('.chat-tools-chev')).transform")
                page.evaluate("() => { document.querySelector('#chatTools').open = false; }")
                if chev_open in ("none", ""):
                    failures.append(f"{label} 工具箭头展开态未旋转：{chev_open}")
                page.evaluate("() => document.querySelector('.chat-empty-follow').click()")
                page.wait_for_timeout(80)
                prefill = page.evaluate("() => document.querySelector('#chatInput').value")
                if "上次说「明天面试」这事" not in prefill:
                    failures.append(f"{label} 跟进点击未预填完整语境：{prefill}")
                page.evaluate("""() => {
                  const i=document.querySelector('#chatInput'); i.value=''; _draftSaveField(i);
                }""")

                page.evaluate("() => { chatBubble('me','我想问问最近工作'); chatBubble('ai','可以先看节奏，再看选择。'); }")
                page.wait_for_timeout(180)
                bubble = page.evaluate("""() => {
                  const q=s=>document.querySelector(s), b=q('.chat-bubble');
                  const cs=b?getComputedStyle(b):null;
                  return {fontSize:cs?cs.fontSize:'missing',lineHeight:cs?cs.lineHeight:'',
                    inputBottom:q('#chatInput')?q('#chatInput').getBoundingClientRect().bottom:9999,
                    inputVisible:q('#chatInput')?q('#chatInput').getBoundingClientRect().bottom<=innerHeight:false,
                    overflowX:document.documentElement.scrollWidth>document.documentElement.clientWidth};
                }""")
                print(label + ' bubble', bubble)
                if bubble["fontSize"] != "15px":
                    failures.append(f"{label} 聊天气泡字号未升级：{bubble}")
                try:
                    lh = float(bubble["lineHeight"].replace("px", ""))
                except Exception:
                    lh = 0.0
                if not (24.0 <= lh <= 25.5) or not bubble["inputVisible"] or bubble["overflowX"]:
                    failures.append(f"{label} 气泡行高/输入框/横向尺寸异常：{bubble}")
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
        print("probe_round28_visual_details FAIL")
        for f in failures:
            print(" -", f)
        return 1
    print("probe_round28_visual_details PASS")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
