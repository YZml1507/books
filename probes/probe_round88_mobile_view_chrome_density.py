#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""R88 移动端功能页首屏 chrome 密度回归。

判据：
1. ≤839px 且底部导航存在时，active view 首张直接子卡片不再继承 20px
   列表 margin-top；320×568 首卡约 y88，返回钮底到首卡顶仍保留 12px。
2. 840px 起桌面不做这轮压缩，首卡仍约 y108；返回钮触控保持 44px。
3. 答案之书/解梦/八字/账号等主行动整体上移，不能再贴到底部导航。
4. 合婚/默契挑战既有 ID 级 10px 密度覆盖不被通用规则吞掉；oracle 后续
   卡片间距仍保留。
"""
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

from probes.probe_round27_chat_hierarchy import free_port  # noqa: E402

VIEWS = (
    "bazi", "liuyao", "huangli", "qiming", "taohua", "dream", "tarot",
    "renge", "xingzuo", "account", "history", "moodweek", "mantra",
    "qian", "ansb", "muyu",
)
KEY_CTAS = {
    "ansb": ".ansb-flip",
    "dream": "#dmSubmit",
    "bazi": "#submit",
    "liuyao": "#lySubmit",
    "qiming": "#qmSubmit",
    "account": "#acctGo",
}


def seed(theme=""):
    lines = [
        "localStorage.setItem('xmguest','1');",
        "localStorage.setItem('welcomed','1');",
        "localStorage.setItem('birthdayGifted','1');",
    ]
    if theme:
        lines.append("localStorage.setItem('uiTheme','%s');" % theme)
    return "\n".join(lines)


def main() -> int:
    try:
        from playwright.sync_api import sync_playwright
    except ImportError:
        print("probe_round88_mobile_view_chrome_density SKIP-ENV: playwright 未安装")
        return 2
    app_port = next((p for p in range(9476, 9515) if free_port(p)), None)
    if app_port is None:
        print("probe_round88_mobile_view_chrome_density SKIP-ENV: 无空闲端口")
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
            print("probe_round88_mobile_view_chrome_density SKIP-ENV: 服务未就绪")
            return 2
        base = f"http://127.0.0.1:{app_port}"
        audit = r"""(sel) => {
          const q=s=>document.querySelector(s);
          const R=e=>{if(!e)return null;const r=e.getBoundingClientRect(),cs=getComputedStyle(e);
            return {x:r.x,y:r.y,b:r.bottom,r:r.right,h:r.height,w:r.width,vis:e.checkVisibility(),mt:cs.marginTop,mb:cs.marginBottom,disp:cs.display};};
          return {ox:document.documentElement.scrollWidth-document.documentElement.clientWidth,
            back:R(q('.view-back')), card:R(q('.view.active>.card')), nav:R(q('#bottomNav')), cta:(sel?R(q(sel)):null),
            firstSq:R(q('#sqCard')), oracleToc:R(q('#view-oracle .page-toc'))};
        }"""
        with sync_playwright() as pw:
            browser = pw.chromium.launch()
            cases = (
                ("mobile320", {"width": 320, "height": 568}, ""),
                ("mobile390", {"width": 390, "height": 844}, ""),
                ("mobile560", {"width": 560, "height": 700}, ""),
                ("nav-edge839", {"width": 839, "height": 700}, ""),
                ("desktop-edge840", {"width": 840, "height": 700}, ""),
                ("narrow320-dark", {"width": 320, "height": 568}, "dark"),
            )
            for label, vp, theme in cases:
                for view in VIEWS:
                    ctx = browser.new_context(viewport=vp, service_workers="block")
                    ctx.add_init_script(seed(theme))
                    page = ctx.new_page()
                    errors: list[str] = []
                    page.on("pageerror", lambda e: errors.append(str(e)))
                    page.goto(base + f"/?view={view}", wait_until="domcontentloaded")
                    page.wait_for_timeout(950)
                    sel = KEY_CTAS.get(view, "")
                    d = page.evaluate(audit, sel)
                    mobile_nav = vp["width"] <= 839
                    if d["ox"] > 0:
                        failures.append(f"{label}/{view} 横向溢出 {d['ox']}")
                    if not d["back"] or d["back"]["h"] < 44:
                        failures.append(f"{label}/{view} 返回钮触控回归：{d['back']}")
                    if not d["card"]:
                        failures.append(f"{label}/{view} 首卡缺失")
                    else:
                        expected_y = 88 if mobile_nav else 108
                        if abs(d["card"]["y"] - expected_y) > 2.5:
                            failures.append(f"{label}/{view} 首卡纵向位置偏离：expected~{expected_y}, got {d['card']}")
                        want_gap = 12 if mobile_nav else 32
                        if d["back"] and abs((d["card"]["y"] - d["back"]["b"]) - want_gap) > 2.5:
                            failures.append(f"{label}/{view} 返回钮到首卡间距异常：back={d['back']} card={d['card']} want_gap={want_gap}")
                    if mobile_nav:
                        if not d["nav"] or d["nav"]["h"] < 50:
                            failures.append(f"{label}/{view} 底部导航缺失：{d['nav']}")
                        if view in KEY_CTAS:
                            if not d["cta"] or not d["cta"]["vis"]:
                                failures.append(f"{label}/{view} 主行动不可见：{d['cta']}")
                            else:
                                # 关键回归：不能再像 R88 前答案之书那样只剩约 10px。
                                if d["nav"] and d["cta"]["b"] > d["nav"]["y"] - 18:
                                    failures.append(f"{label}/{view} 主行动仍贴近底部导航：cta={d['cta']} nav={d['nav']}")
                                if d["cta"]["h"] < 44:
                                    failures.append(f"{label}/{view} 主行动触控高度回归：{d['cta']}")
                    else:
                        if d["nav"] and d["nav"]["vis"]:
                            failures.append(f"{label}/{view} 桌面边界误显底部导航：{d['nav']}")
                    if errors:
                        failures.append(f"{label}/{view} 页面 JS 错误：" + " | ".join(errors[:2]))
                    ctx.close()

                # 特例：hehun/mochi 的 ID 级既有 10px 密度规则应继续优先；
                # R211 后 oracle 短页目录退役，第二张卡间距不被通用首卡规则吞掉。
                for view, expected_y in (("hehun", 98), ("mochi", 98)):
                    ctx = browser.new_context(viewport=vp, service_workers="block")
                    ctx.add_init_script(seed(theme))
                    page = ctx.new_page()
                    errors = []
                    page.on("pageerror", lambda e: errors.append(str(e)))
                    page.goto(base + f"/?view={view}", wait_until="domcontentloaded")
                    page.wait_for_timeout(950)
                    d = page.evaluate(audit, "")
                    # hehun 的既有 10px 覆盖只存在于 ≤340px；390+ 仍应吃 R88
                    # 通用首卡清零。mochi 的 ID 级 10px 覆盖则全宽保留。
                    if mobile_nav:
                        if view == "hehun":
                            want = 98 if vp["width"] <= 340 else 88
                        else:
                            want = expected_y
                        if abs(d["card"]["y"] - want) > 2.5:
                            failures.append(f"{label}/{view} 既有ID级密度覆盖被吞：{d['card']} expected~{want}")
                    if errors:
                        failures.append(f"{label}/{view} 页面 JS 错误：" + " | ".join(errors[:2]))
                    ctx.close()
                ctx = browser.new_context(viewport=vp, service_workers="block")
                ctx.add_init_script(seed(theme))
                page = ctx.new_page()
                errors = []
                page.on("pageerror", lambda e: errors.append(str(e)))
                page.goto(base + "/?view=oracle", wait_until="domcontentloaded")
                page.wait_for_timeout(950)
                o = page.evaluate(r"""() => {
                  const q=s=>document.querySelector(s);const R=e=>{if(!e)return null;const r=e.getBoundingClientRect(),cs=getComputedStyle(e);return {y:r.y,b:r.bottom,h:r.height,mt:cs.marginTop,vis:e.checkVisibility()};};
                  return {ox:document.documentElement.scrollWidth-document.documentElement.clientWidth,toc:R(q('#view-oracle .page-toc')),first:R(q('#view-oracle>.card')),sq:R(q('#sqCard')),submit:R(q('#orSubmit')),nav:R(q('#bottomNav'))};
                }""")
                if o["ox"] > 0:
                    failures.append(f"{label}/oracle 横向溢出 {o['ox']}")
                if o["toc"] or not o["first"] or not o["first"]["vis"]:
                    failures.append(f"{label}/oracle 短页目录未退役或首卡不可见：{o}")
                _oracle_expected_y = 88 if mobile_nav else 108
                if o["first"] and abs(o["first"]["y"] - _oracle_expected_y) > 2.5:
                    failures.append(f"{label}/oracle 首卡未回到内容优先位置：{o['first']} expected~{_oracle_expected_y}")
                if o["sq"] and abs(float(o["sq"]["mt"].replace('px','')) - 20) > 1:
                    failures.append(f"{label}/oracle 后续卡片间距被误清：{o['sq']}")
                if mobile_nav and o["submit"] and o["nav"] and o["submit"]["b"] >= o["nav"]["y"]:
                    failures.append(f"{label}/oracle 主按钮跌到底部导航后：submit={o['submit']} nav={o['nav']}")
                if errors:
                    failures.append(f"{label}/oracle 页面 JS 错误：" + " | ".join(errors[:2]))
                ctx.close()
            browser.close()
    finally:
        srv.terminate()
        try:
            srv.wait(timeout=5)
        except subprocess.TimeoutExpired:
            srv.kill()

    if failures:
        print("probe_round88_mobile_view_chrome_density FAIL")
        for f in failures[:80]:
            print(" -", f)
        if len(failures) > 80:
            print(f" - ... 另有 {len(failures)-80} 条")
        return 1
    print("probe_round88_mobile_view_chrome_density PASS mobile/boundary/desktop-edge/dark/cross-view")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
