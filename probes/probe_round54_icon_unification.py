"""probe_round54_icon_unification.py — 第五十四轮首页图标统一回归闸。

用户可见口径：
  1. 首页 18 个功能入口统一为圆角徽章 + 本地 SVG 描边图标，不再拼贴混源位图。
  2. 图标语义与功能对应，且保留文字标签；更多玩法展开后全部可见。
  3. 深浅色主题下图标本体与徽章底保持可读对比。
  4. 账号/聊天也用同一图标语言；大插画只留在叙事/空态，不做入口拼贴。

退出码：0 全绿；1 有回归；2 环境不可用。
"""
from __future__ import annotations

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

EXPECTED = {
    "renge": "#i-feat-elements",
    "tarot": "#i-feat-tarot",
    "bazi": "#i-feat-bazi",
    "taohua": "#i-feat-blossom",
    "hehun": "#i-feat-rings",
    "huangli": "#i-feat-huangli",
    "xingzuo": "#i-feat-zodiac",
    "dream": "#i-feat-dream",
    "moodweek": "#i-feat-mood",
    "mantra": "#i-feat-mantra",
    "qiming": "#i-feat-nametag",
    "liuyao": "#i-feat-yao",
    "oracle": "#i-feat-jiao",
    "mochi": "#i-feat-mochi",
    "qian": "#i-feat-qian",
    "ansb": "#i-feat-answer-book",
    "muyu": "#i-feat-muyu",
    "chat": "#i-chat",
}


def free_port(p: int) -> bool:
    with socket.socket() as s:
        return s.connect_ex(("127.0.0.1", p)) != 0


def main() -> int:
    try:
        from playwright.sync_api import sync_playwright
    except ImportError:
        print("probe_round54_icon_unification SKIP-ENV: playwright 未安装")
        return 2
    app_port = next((p for p in range(8790, 8815) if free_port(p)), None)
    if app_port is None:
        print("probe_round54_icon_unification SKIP-ENV: 无空闲端口")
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
            print("probe_round54_icon_unification SKIP-ENV: 服务未就绪")
            return 2
        base = f"http://127.0.0.1:{app_port}"
        collect_js = """() => {
          const cards=[...document.querySelectorAll('#funcGrid > .func-card')];
          function rgbParts(s){
            if(!s) return null;
            let m=s.match(/^rgba?\\(([^)]+)\\)$/);
            if(m) return m[1].split(',').slice(0,3).map(Number);
            m=s.match(/^color\\(srgb\\s+([\\d.]+)\\s+([\\d.]+)\\s+([\\d.]+)/);
            if(m) return [Number(m[1]),Number(m[2]),Number(m[3])].map(v=>Math.round(v*255));
            return null;
          }
          function lum(rgb){
            const a=rgb.map(v=>{v/=255;return v<=.04045?v/12.92:Math.pow((v+.055)/1.055,2.4)});
            return .2126*a[0]+.7152*a[1]+.0722*a[2];
          }
          function contrast(f,b){
            const x=lum(f),y=lum(b);return (Math.max(x,y)+.05)/(Math.min(x,y)+.05);
          }
          return cards.map(c=>{
            const b=c.querySelector(':scope > .func-icon-badge');
            const use=b&&b.querySelector('use');
            const cs=b?getComputedStyle(b):null;
            const r=b?b.getBoundingClientRect():null;
            const sr=b?b.querySelector('svg').getBoundingClientRect():null;
            const fg=cs?rgbParts(cs.color):null,bg=cs?rgbParts(cs.backgroundColor):null;
            return {view:c.dataset.view,vis:c.checkVisibility(),badge:!!b,
              img:!!c.querySelector(':scope > .func-icon-img'),
              href:use?use.getAttribute('href'):null,
              symbol:use?!!document.querySelector(use.getAttribute('href')):false,
              color:cs&&cs.color,bg:cs&&cs.backgroundColor,border:cs&&cs.borderTopColor,
              contrast:(fg&&bg)?contrast(fg,bg):0,
              w:r&&r.width,h:r&&r.height,sw:sr&&sr.width,sh:sr&&sr.height,
              more:c.classList.contains('func-more'),
              label:(c.querySelector('.func-name')||{}).textContent||''};
          });
        }"""
        with sync_playwright() as pw:
            browser = pw.chromium.launch()
            for label, vp, expect_w, expect_sw in (
                ("desktop1280", {"width": 1280, "height": 800}, 56, 30),
                # R79：移动入口改 52px 紧凑行，徽章随行高收敛。
                ("mobile390", {"width": 390, "height": 844}, 32, 19),
                ("narrow320", {"width": 320, "height": 568}, 32, 19),
            ):
                ctx = browser.new_context(viewport=vp)
                ctx.add_init_script(
                    "localStorage.setItem('xmguest','1');"
                    "localStorage.setItem('welcomed','1');")
                page = ctx.new_page()
                errors: list[str] = []
                page.on("pageerror", lambda e: errors.append(str(e)))
                page.goto(base + "/", wait_until="domcontentloaded")
                page.wait_for_timeout(1500)
                before = page.evaluate(collect_js)
                if len(before) != 18:
                    failures.append(f"{label} 首页功能卡数量异常：{len(before)}")
                if sum(1 for x in before if x["vis"]) != 5:
                    failures.append(f"{label} 首层可见入口不是 5 个：{[x for x in before if x['vis']]}")
                bad_map = {x["view"]: x["href"] for x in before if x["href"] != EXPECTED.get(x["view"])}
                if bad_map:
                    failures.append(f"{label} 功能入口图标映射错误：{bad_map}")
                if any((not x["badge"]) or x["img"] or not x["symbol"] or not x["label"] for x in before):
                    failures.append(f"{label} 图标徽章/位图退出/符号引用/文字标签不完整：{before}")
                page.evaluate("document.getElementById('funcMoreBtn').click()")
                page.wait_for_timeout(260)
                data = page.evaluate(collect_js)
                if sum(1 for x in data if x["vis"]) != 18:
                    failures.append(f"{label} 展开更多玩法后可见入口不是 18 个：{sum(1 for x in data if x['vis'])}")
                for x in data:
                    short_primary = vp["width"] <= 560 and vp["height"] <= 640 and not x["more"]
                    exp_w = 28 if short_primary else expect_w
                    if abs(x["w"] - exp_w) > 1 or abs(x["h"] - exp_w) > 1:
                        failures.append(f"{label} {x['view']} 徽章尺寸异常：{x['w']}x{x['h']} expect={exp_w}")
                    if abs(x["sw"] - expect_sw) > 1 or abs(x["sh"] - expect_sw) > 1:
                        failures.append(f"{label} {x['view']} SVG 尺寸异常：{x['sw']}x{x['sh']}")
                    if x["contrast"] < 4.5:
                        failures.append(f"{label} {x['view']} 图标/徽章底对比度不足：{x['contrast']:.2f}")
                colors = {x["color"] for x in data}
                bgs = {x["bg"] for x in data}
                if len(colors) != 1:
                    failures.append(f"{label} 图标描边色未统一：{colors}")
                if len(bgs) < 13:
                    failures.append(f"{label} 功能分色徽章底丢失：{len(bgs)}")
                overflow_x = page.evaluate(
                    "document.documentElement.scrollWidth - document.documentElement.clientWidth")
                if overflow_x > 0:
                    failures.append(f"{label} 首页横向溢出 {overflow_x}")
                if errors:
                    failures.append(label + " 页面 JS 错误：" + " | ".join(errors[:3]))
                ctx.close()

            # 深色主题：同一徽章体系不洗白、不发灰，图标本体仍满足正文级对比。
            ctx = browser.new_context(viewport={"width": 390, "height": 844})
            ctx.add_init_script(
                "localStorage.setItem('xmguest','1');localStorage.setItem('welcomed','1');"
                "localStorage.setItem('uiTheme','dark');")
            page = ctx.new_page()
            page.goto(base + "/", wait_until="domcontentloaded")
            page.wait_for_timeout(1500)
            page.evaluate("document.getElementById('funcMoreBtn').click()")
            page.wait_for_timeout(220)
            dark = page.evaluate(collect_js)
            if page.evaluate("document.documentElement.getAttribute('data-theme')") != "dark":
                failures.append("深色主题未生效，无法验证 R54 暗色徽章")
            if any(x["contrast"] < 4.5 for x in dark):
                failures.append("深色主题存在低对比图标：" +
                    str([(x["view"], round(x["contrast"], 2)) for x in dark if x["contrast"] < 4.5]))
            if len({x["bg"] for x in dark}) < 13:
                failures.append("深色主题功能分色徽章底丢失")

            deco = page.evaluate("""() => {
              const host=document.createElement('div');
              host.style.cssText='position:fixed;left:-999px;top:0;width:360px';
              host.innerHTML=renderDecoration('bazi')+renderDecoration('taohua');
              document.body.appendChild(host);
              const badges=[...host.querySelectorAll('.deco-icon-badge')].map(b=>{
                const r=b.getBoundingClientRect(),sr=b.querySelector('svg').getBoundingClientRect();
                return {w:r.width,h:r.height,sw:sr.width,sh:sr.height,
                  use:b.querySelector('use').getAttribute('href')};
              });
              const out={badges,img:!!host.querySelector('.deco-icon-img'),
                count:host.querySelectorAll('.deco-icon-badge').length};
              host.remove();return out;
            }""")
            if deco["count"] != 2 or deco["img"]:
                failures.append("结果页装饰条仍走混源位图或徽章缺失：" + str(deco))
            if [x["use"] for x in deco["badges"]] != ["#i-feat-bazi", "#i-feat-blossom"]:
                failures.append("结果页装饰图标语义映射错误：" + str(deco["badges"]))
            if any(abs(x["w"] - 44) > 1 or abs(x["sw"] - 24) > 1 for x in deco["badges"]):
                failures.append("结果页装饰徽章/SVG 尺寸异常：" + str(deco["badges"]))

            sw_src = page.evaluate("fetch('/static/sw.js').then(r=>r.text())")
            stale_icons = [n for n in (
                "bazi", "liuyao", "huangli", "tarot", "qiming",
                "hehun", "taohua", "xingzuo", "mochi")
                if f"cream-icon-{n}.jpg" in sw_src]
            if stale_icons:
                failures.append("SW 仍预缓存已退出入口的混源功能位图：" + str(stale_icons))
            ctx.close()
            browser.close()
    finally:
        srv.terminate()
        try:
            srv.wait(timeout=5)
        except subprocess.TimeoutExpired:
            srv.kill()
    if failures:
        print("probe_round54_icon_unification FAIL")
        for f in failures:
            print(" -", f)
        return 1
    print("probe_round54_icon_unification PASS")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
