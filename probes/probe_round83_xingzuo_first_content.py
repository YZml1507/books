#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""R83 星座日运移动首屏内容优先回归。

判据：
1. 默认首屏不再出现与左右翻页重复的快捷日期行；今天/明天/查一查仍在精确日期面板内可用。
2. 320×568 下日运正文第一组「爱情」完整落在底部导航前；值宫签语也完整可见。
3. 移动端两枚后方玩法跳链一排不换行且保持 44px 触控；桌面目录说明保留。
4. 精确日期开合、查一查、翻日期回今天、本命盘跳链链路不回退；无横向溢出/JS 错误。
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

AUDIT = r"""() => {
  const q=s=>document.querySelector(s), qa=s=>[...document.querySelectorAll(s)];
  const R=e=>e?e.getBoundingClientRect():null;
  const nav=q('#bottomNav');
  const navY=nav&&getComputedStyle(nav).display!=='none'?nav.getBoundingClientRect().y:innerHeight+9999;
  const pick=s=>{const e=q(s);if(!e)return null;const r=R(e),cs=getComputedStyle(e);return{y:r.y,b:r.bottom,w:r.width,h:r.height,vis:e.checkVisibility(),fs:cs.fontSize,txt:(e.innerText||'').replace(/\s+/g,' ').trim().slice(0,80)}};
  const chips=qa('#view-xingzuo .page-toc-chip').map(e=>{const r=e.getBoundingClientRect();return{t:e.innerText.replace(/\s+/g,''),y:r.y,w:r.width,h:r.height,scroll:e.scrollWidth,client:e.clientWidth}});
  return {
    navY, ox:document.documentElement.scrollWidth-document.documentElement.clientWidth,
    h2:pick('#view-xingzuo h2'), toc:pick('#view-xingzuo .page-toc'), chips,
    labelVis:!!(q('#view-xingzuo .page-toc-label')&&q('#view-xingzuo .page-toc-label').checkVisibility()),
    datebar:pick('.xz-datebar'), quick:pick('.xz-quick'), result:pick('#xzResult'),
    today:pick('.xz-today'), img:pick('.xz-today-img'), palace:pick('.xz-palace-line'),
    note:pick('.xz-palace-note'), detail:pick('.xz-detail'), firstdim:pick('.xz-dim'),
    customHidden:q('#xzCustomPanel').hidden,
    quickParent:q('.xz-quick')?.closest('#xzCustomPanel')?'panel':'outside',
    todayH:q('#xzToday')?.getBoundingClientRect().height||0,
    tomorrowH:q('#xzTomorrow')?.getBoundingClientRect().height||0,
    submitH:q('#xzSubmit')?.getBoundingClientRect().height||0,
    resultText:(q('#xzResult')?.innerText||'').slice(0,180)
  };
}"""


def main() -> int:
    try:
        from playwright.sync_api import sync_playwright
    except ImportError:
        print("probe_round83_xingzuo_first_content SKIP-ENV: playwright 未安装")
        return 2
    app_port = next((p for p in range(9520, 9555) if free_port(p)), None)
    if app_port is None:
        print("probe_round83_xingzuo_first_content SKIP-ENV: 无空闲端口")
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
            print("probe_round83_xingzuo_first_content SKIP-ENV: 服务未就绪")
            return 2
        base = f"http://127.0.0.1:{app_port}"

        with sync_playwright() as pw:
            browser = pw.chromium.launch()
            for label, vp, theme in (
                ("desktop1280", {"width": 1280, "height": 800}, ""),
                ("mobile390", {"width": 390, "height": 844}, ""),
                ("narrow320", {"width": 320, "height": 568}, ""),
                ("mobile390-dark", {"width": 390, "height": 844}, "dark"),
            ):
                ctx = browser.new_context(viewport=vp, service_workers="block")
                seed = "localStorage.setItem('xmguest','1');"
                if theme:
                    seed += "localStorage.setItem('uiTheme','%s');" % theme
                ctx.add_init_script(seed)
                page = ctx.new_page()
                errors: list[str] = []
                page.on("pageerror", lambda e: errors.append(str(e)))
                page.goto(base + "/?view=xingzuo", wait_until="domcontentloaded")
                page.wait_for_selector(".xz-detail", timeout=10000)
                page.wait_for_timeout(900)
                d = page.evaluate(AUDIT)
                print(label, d)
                if d["ox"] > 0:
                    failures.append(f"{label} 横向溢出 {d['ox']}")
                if d["quickParent"] != "panel" or not d["customHidden"] or d["quick"]["vis"]:
                    failures.append(f"{label} 快捷日期未收进精确日期面板：{d['quickParent']} quick={d['quick']} hidden={d['customHidden']}")
                if d["result"]["y"] > 330:
                    failures.append(f"{label} 日运结果起始位置仍过低：{d['result']}")
                if d["note"]["b"] > d["navY"] or d["firstdim"]["b"] > d["navY"]:
                    failures.append(f"{label} 签语/爱情首组未完整进首屏：nav={d['navY']} note={d['note']} firstdim={d['firstdim']}")
                if min(c["h"] for c in d["chips"]) < 39.5 or len({round(c["y"]) for c in d["chips"]}) != 1:
                    failures.append(f"{label} 玩法目录触控/一排回归：{d['chips']}")
                if any(c["scroll"] > c["client"] + 1 for c in d["chips"]):
                    failures.append(f"{label} 玩法目录文字裁切/换行：{d['chips']}")
                if label.startswith("desktop"):
                    if not d["labelVis"] or d["img"]["w"] < 60:
                        failures.append(f"{label} 桌面目录说明/值宫图被误压缩：label={d['labelVis']} img={d['img']}")
                else:
                    if d["labelVis"] or d["toc"]["h"] > 62 or d["img"]["w"] > 53:
                        failures.append(f"{label} 移动目录/值宫密度未生效：label={d['labelVis']} toc={d['toc']} img={d['img']}")
                if label == "narrow320" and d["h2"]["h"] > 44:
                    failures.append(f"{label} 标题仍在 320px 换行：{d['h2']}")
                if "爱情" not in d["resultText"] or "事业" not in d["resultText"]:
                    failures.append(f"{label} 日运正文缺失：{d['resultText']}")
                if errors:
                    failures.append(f"{label} 页面 JS 错误：" + " | ".join(errors[:3]))
                ctx.close()

            # 用户路径：打开日期面板后三枚快捷/提交仍可见可用，精确查询后自动收起。
            ctx = browser.new_context(viewport={"width": 390, "height": 844}, service_workers="block")
            ctx.add_init_script("localStorage.setItem('xmguest','1');")
            page = ctx.new_page()
            errors = []
            page.on("pageerror", lambda e: errors.append(str(e)))
            page.goto(base + "/?view=xingzuo", wait_until="domcontentloaded")
            page.wait_for_selector(".xz-detail", timeout=10000)
            page.click("#xzDateToggle")
            page.wait_for_timeout(120)
            opened = page.evaluate(AUDIT)
            print("custom_open", {k: opened[k] for k in ("customHidden", "quick", "todayH", "tomorrowH", "submitH", "quickParent")})
            if opened["customHidden"] or not opened["quick"]["vis"] or min(opened["todayH"], opened["tomorrowH"], opened["submitH"]) < 39.5:
                failures.append(f"日期面板快捷控制展开回归：{opened}")
            page.evaluate("""() => {
              xz_year.value='2025'; xz_year.dispatchEvent(new Event('change',{bubbles:true}));
              xz_month.value='2'; xz_month.dispatchEvent(new Event('change',{bubbles:true}));
              xz_day.value='28'; xz_day.dispatchEvent(new Event('change',{bubbles:true}));
            }""")
            page.click("#xzSubmit")
            page.wait_for_timeout(1300)
            exact = page.evaluate(r"""() => ({
              hidden:document.getElementById('xzCustomPanel').hidden,
              label:document.getElementById('xzDateLabel').textContent,
              result:document.getElementById('xzResult').innerText.slice(0,80),
              scrollY
            })""")
            print("custom_exact", exact)
            if not exact["hidden"] or exact["label"] != "2025年2月28日" or "当日当班" not in exact["result"]:
                failures.append(f"精确日期查询/自动收起回归：{exact}")

            # 翻日后打开面板点「今天」仍能回到当日；本命盘跳链仍打开目标抽屉。
            before = page.evaluate("document.getElementById('xzDateLabel').textContent")
            page.click("#xzNext")
            page.wait_for_timeout(1100)
            shifted = page.evaluate("document.getElementById('xzDateLabel').textContent")
            page.click("#xzDateToggle")
            page.click("#xzToday")
            page.wait_for_timeout(1100)
            back = page.evaluate("document.getElementById('xzDateLabel').textContent")
            print("today_roundtrip", {"before": before, "shifted": shifted, "back": back})
            if shifted == before or back == shifted:
                failures.append(f"翻日/回今天链路回归：{before}->{shifted}->{back}")
            page.click("#view-xingzuo [data-toc-target='birthDrawer']")
            page.wait_for_timeout(500)
            toc = page.evaluate(r"""() => ({
              open:document.getElementById('birthDrawer').open,
              active:document.activeElement && document.activeElement.id,
              ox:document.documentElement.scrollWidth-document.documentElement.clientWidth
            })""")
            print("toc_birth", toc)
            if not toc["open"] or toc["ox"] > 0:
                failures.append(f"本命盘目录链路回归：{toc}")
            if errors:
                failures.append("交互路径 JS 错误：" + " | ".join(errors[:3]))
            ctx.close()
            browser.close()
    finally:
        srv.terminate()
        try:
            srv.wait(timeout=5)
        except subprocess.TimeoutExpired:
            srv.kill()

    if failures:
        print("probe_round83_xingzuo_first_content FAIL")
        for f in failures:
            print(" -", f)
        return 1
    print("probe_round83_xingzuo_first_content PASS desktop/mobile/narrow/dark/interactions")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
