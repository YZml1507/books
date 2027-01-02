"""probe_round36_xingzuo_hierarchy.py — 第三十六轮星座页层级闸。

用户可见口径：
  1. 星座页不再把本命盘/速配抽屉和 1747px 十二宫网格压在日运主线前。
  2. 日期导航一行 44px；精确年月日收进 disclosure；今天/明天/查一查仍可用。
  3. 十二宫全览默认收起、打开后仍是两列宫卡，卡内三运交互不丢，翻日期保留展开态。
  4. 标题、爱情/事业/财运、抽屉、分享图结构图标走本地 SVG；320px 日期不截掉月日。

退出码：0 全绿；1 有回归；2 环境不可用。
"""
from __future__ import annotations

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
from probes.probe_round29_daily_card import expanded_seed  # noqa: E402


def main() -> int:
    try:
        from playwright.sync_api import sync_playwright
    except ImportError:
        print("probe_round36_xingzuo_hierarchy SKIP-ENV: playwright 未安装")
        return 2
    app_port = next((p for p in range(8785, 8815) if free_port(p)), None)
    if app_port is None:
        print("probe_round36_xingzuo_hierarchy SKIP-ENV: 无空闲端口")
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
            print("probe_round36_xingzuo_hierarchy SKIP-ENV: 服务未就绪")
            return 2
        base = f"http://127.0.0.1:{app_port}"
        with sync_playwright() as pw:
            browser = pw.chromium.launch()
            # 1) 四视口首屏结构：主线前置、网格收纳、触控密度与本地图标。
            for label, vp in (("desktop", {"width": 1280, "height": 800}),
                              ("mobile844", {"width": 390, "height": 844}),
                              ("mobile667", {"width": 390, "height": 667}),
                              ("narrow568", {"width": 320, "height": 568})):
                ctx = browser.new_context(viewport=vp)
                ctx.add_init_script(expanded_seed())
                page = ctx.new_page()
                errors: list[str] = []
                page.on("pageerror", lambda e: errors.append(str(e)))
                page.goto(f"{base}/?view=xingzuo", wait_until="domcontentloaded")
                page.wait_for_selector(".xz-more-signs", timeout=10000)
                page.wait_for_timeout(300)
                data = page.evaluate(r"""() => {
                  const q=s=>document.querySelector(s), qa=s=>Array.from(document.querySelectorAll(s));
                  const R=e=>e?e.getBoundingClientRect():null;
                  const structural=(q('#view-xingzuo h2')?.textContent||'')+
                    qa('.xz-dim-label').map(n=>n.textContent).join('')+
                    qa('#view-xingzuo .pro-drawer>summary').map(n=>n.textContent).join('')+
                    (q('#shareXingzuo')?.textContent||'');
                  return {
                    view:document.body.dataset.view,
                    overflowX:document.documentElement.scrollWidth>document.documentElement.clientWidth,
                    sh:document.documentElement.scrollHeight,
                    resultY:R(q('#xzResult'))?.y||0,resultH:R(q('#xzResult'))?.height||0,
                    detailY:R(q('.xz-detail'))?.y||0,
                    datebarH:R(q('.xz-datebar'))?.height||0,actionsH:R(q('.xz-actions'))?.height||0,
                    quickVisible:q('.xz-actions')?.checkVisibility()||false,
                    quickInPanel:!!q('.xz-actions')?.closest('#xzCustomPanel'),
                    customHidden:q('#xzCustomPanel')?.hidden,
                    gridOpen:q('.xz-more-signs')?.open,gridH:R(q('.xz-more-signs'))?.height||0,
                    gridCount:qa('.xz-card').length,gridCountText:q('.xz-more-count')?.textContent||'',
                    birthY:R(q('#birthDrawer'))?.y||0,shareY:R(q('#shareXingzuo'))?.y||0,
                    heights:['xzPrev','xzDateToggle','xzNext','xzToday','xzTomorrow','xzSubmit'].map(id=>R(document.getElementById(id))?.height||0),
                    h2Use:q('#view-xingzuo h2 use')?.getAttribute('href')||'',
                    dimUses:qa('.xz-dim-label use').map(n=>n.getAttribute('href')),
                    drawerUses:qa('#view-xingzuo .pro-drawer>summary use').map(n=>n.getAttribute('href')),
                    shareUse:q('#shareXingzuo use')?.getAttribute('href')||'',
                    label:q('#xzDateLabel')?.textContent||'',
                    labelScroll:q('#xzDateLabel')?.scrollWidth||0,labelClient:q('#xzDateLabel')?.clientWidth||0,
                    emojiHit:/[\u{1F300}-\u{1FAFF}\u{2600}-\u{27BF}]/u.test(structural)
                  };
                }""")
                print(label, "initial", data)
                if errors:
                    failures.append(f"{label} 页面 JS 错误：{errors}")
                if data["view"] != "xingzuo" or data["overflowX"]:
                    failures.append(f"{label} 星座视图/横向溢出异常：{data}")
                if data["sh"] > 1500 or data["resultY"] > 500:
                    failures.append(f"{label} 星座页仍是长卷或日运未前置：{data}")
                if abs(data["datebarH"] - 44) > .3 or min(data["heights"][:3]) < 39.5:
                    failures.append(f"{label} 日期主导航密度回归：{data}")
                # R83：快捷日期保留但收进精确日期面板，默认首屏不再重复占位。
                if data["quickVisible"] or not data["quickInPanel"] or abs(data["actionsH"]) > .3:
                    failures.append(f"{label} 快捷日期默认收纳层级回归：{data}")
                if not data["customHidden"] or data["gridOpen"] or data["gridH"] > 70:
                    failures.append(f"{label} 精确日期/十二宫未默认收纳：{data}")
                if data["gridCount"] != 12 or data["gridCountText"] != "12宫":
                    failures.append(f"{label} 十二宫内容或数量提示丢失：{data}")
                if not (data["resultY"] < data["shareY"] < data["birthY"]):
                    failures.append(f"{label} 日运/分享/进阶抽屉顺序回归：{data}")
                if data["h2Use"] != "#i-star" or data["dimUses"] != ["#i-heart", "#i-briefcase", "#i-money"] or \
                        data["drawerUses"] != ["#i-user", "#i-heart"] or data["shareUse"] != "#i-download" or data["emojiHit"]:
                    failures.append(f"{label} 星座结构图标本地化回归：{data}")
                if data["labelScroll"] > data["labelClient"]:
                    failures.append(f"{label} 当前日期被截断：{data}")
                ctx.close()

            # 2) 精确日期 disclosure：select 保留，「查一查」后自动收起并查询。
            ctx = browser.new_context(viewport={"width": 390, "height": 844})
            ctx.add_init_script(expanded_seed())
            page = ctx.new_page()
            page.goto(f"{base}/?view=xingzuo", wait_until="domcontentloaded")
            page.wait_for_selector(".xz-more-signs", timeout=10000)
            page.evaluate("() => document.getElementById('xzDateToggle').click()")
            page.wait_for_timeout(80)
            opened = page.evaluate(r"""() => ({
              hidden:document.getElementById('xzCustomPanel').hidden,
              aria:document.getElementById('xzDateToggle').getAttribute('aria-expanded'),
              selectH:Array.from(document.querySelectorAll('.xz-selects select')).map(n=>n.getBoundingClientRect().height),
              quickH:['xzToday','xzTomorrow','xzSubmit'].map(id=>document.getElementById(id).getBoundingClientRect().height)
            })""")
            print("custom_open", opened)
            if opened["hidden"] or opened["aria"] != "true" or min(opened["selectH"] + opened["quickH"]) < 39.5:
                failures.append(f"精确日期 disclosure 展开/触控回归：{opened}")
            page.evaluate("""() => {
              xz_year.value='2025'; xz_year.dispatchEvent(new Event('change',{bubbles:true}));
              xz_month.value='2'; xz_month.dispatchEvent(new Event('change',{bubbles:true}));
              xz_day.value='28'; xz_day.dispatchEvent(new Event('change',{bubbles:true}));
            }""")
            page.evaluate("() => document.getElementById('xzSubmit').click()")
            page.wait_for_timeout(1100)
            queried = page.evaluate(r"""() => ({
              hidden:document.getElementById('xzCustomPanel').hidden,
              aria:document.getElementById('xzDateToggle').getAttribute('aria-expanded'),
              label:document.getElementById('xzDateLabel').textContent,
              result:document.getElementById('xzResult').innerText
            })""")
            print("custom_query", {k: (v[:60] if isinstance(v, str) else v) for k, v in queried.items()})
            if not queried["hidden"] or queried["aria"] != "false" or queried["label"] != "2025年2月28日" or "当日当班" not in queried["result"]:
                failures.append(f"精确日期查询/收起回归：{queried}")

            # 3) 十二宫全览：默认收起但内容不删；打开两列、三运可点，翻日期保留 open。
            page.evaluate("() => document.querySelector('.xz-more-signs summary').click()")
            page.wait_for_timeout(100)
            grid_open = page.evaluate(r"""() => {
              const cards=Array.from(document.querySelectorAll('.xz-card'));
              const a=cards[0]?.getBoundingClientRect(), b=cards[1]?.getBoundingClientRect();
              return {open:document.querySelector('.xz-more-signs').open,count:cards.length,
                x0:a?.x||0,x1:b?.x||0,y0:a?.y||0,y1:b?.y||0,w0:a?.width||0,
                gridH:document.querySelector('.xz-grid')?.getBoundingClientRect().height||0,
                sh:document.documentElement.scrollHeight};
            }""")
            print("grid_open", grid_open)
            if not grid_open["open"] or grid_open["count"] != 12 or grid_open["x1"] <= grid_open["x0"] or abs(grid_open["y1"] - grid_open["y0"]) > 2:
                failures.append(f"十二宫打开后不是两列网格：{grid_open}")
            if grid_open["gridH"] > 2100:
                failures.append(f"十二宫打开后退化为一列长墙：{grid_open}")
            page.evaluate("() => document.querySelector('.xz-card.xz-tap').click()")
            page.wait_for_timeout(80)
            tri = page.evaluate(r"""() => ({
              hidden:document.querySelector('.xz-card.xz-tap .xz-tri')?.hidden,
              aria:document.querySelector('.xz-card.xz-tap')?.getAttribute('aria-expanded'),
              more:document.querySelector('.xz-card.xz-tap .xz-more')?.textContent||''
            })""")
            print("tri", tri)
            if tri["hidden"] or tri["aria"] != "true" or "收起" not in tri["more"]:
                failures.append(f"宫卡三运展开回归：{tri}")
            page.evaluate("() => document.getElementById('xzNext').click()")
            page.wait_for_timeout(1200)
            preserved = page.evaluate(r"""() => ({
              open:document.querySelector('.xz-more-signs')?.open,
              count:document.querySelectorAll('.xz-card').length,
              label:document.getElementById('xzDateLabel').textContent,
              customHidden:document.getElementById('xzCustomPanel').hidden
            })""")
            print("preserve", preserved)
            if not preserved["open"] or preserved["count"] != 12 or not preserved["customHidden"]:
                failures.append(f"翻日期后十二宫展开态/日期面板状态回归：{preserved}")
            page.screenshot(path="/home/ubuntu/repos/r36-probe-grid-open.png", full_page=False)
            ctx.close()
            browser.close()
    finally:
        srv.terminate()
        try:
            srv.wait(timeout=5)
        except subprocess.TimeoutExpired:
            srv.kill()
    if failures:
        print("probe_round36_xingzuo_hierarchy FAIL")
        for f in failures:
            print(" -", f)
        return 1
    print("probe_round36_xingzuo_hierarchy PASS")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
