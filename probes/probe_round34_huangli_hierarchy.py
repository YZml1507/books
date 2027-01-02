"""probe_round34_huangli_hierarchy.py — 第三十四轮黄历阅读层级闸。

用户可见口径：
  1. 黄历标题不再给「分享图」预留 92px；分享图回到结果尾部且仍 44px。
  2. 标题/宜忌/金句/节日/星座 CTA/尾钩/周览用本地 SVG，不靠系统 emoji。
  3. 冲煞、历注、时辰、老话等低频细节收在一个默认关闭的「老黄历细节」。
  4. 打开后十二时辰是可见网格：支名 + 时钟范围 + 吉/凶，不靠 title 猜。
  5. 原位翻日时细节展开状态、问一嘴输入不丢，分享图不重复。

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
        print("probe_round34_huangli_hierarchy SKIP-ENV: playwright 未安装")
        return 2
    app_port = next((p for p in range(8785, 8815) if free_port(p)), None)
    if app_port is None:
        print("probe_round34_huangli_hierarchy SKIP-ENV: 无空闲端口")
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
            print("probe_round34_huangli_hierarchy SKIP-ENV: 服务未就绪")
            return 2
        base = f"http://127.0.0.1:{app_port}"
        with sync_playwright() as pw:
            browser = pw.chromium.launch()
            for label, vp in (("desktop", {"width": 1280, "height": 800}),
                              ("mobile844", {"width": 390, "height": 844}),
                              ("mobile667", {"width": 390, "height": 667}),
                              ("narrow568", {"width": 320, "height": 568})):
                ctx = browser.new_context(viewport=vp)
                ctx.add_init_script(expanded_seed())
                page = ctx.new_page()
                errors: list[str] = []
                page.on("pageerror", lambda e: errors.append(str(e)))
                page.goto(f"{base}/?view=huangli", wait_until="domcontentloaded")
                page.wait_for_selector("#hlResult .hl-more", timeout=12000)
                page.wait_for_timeout(350)
                data = page.evaluate(r"""() => {
                  const q=s=>document.querySelector(s), qa=s=>Array.from(document.querySelectorAll(s));
                  const share=document.getElementById('shareHuangli');
                  const sr=share?.getBoundingClientRect();
                  const more=q('.hl-more');
                  const labels=qa('.hl-detail-label').map(n=>n.textContent.trim());
                  const emoji=/[\u{1F300}-\u{1FAFF}\u{2600}-\u{27BF}]/u;
                  const structural={
                    h2:q('#view-huangli h2')?.textContent||'',yi:q('.hl-yi-t')?.textContent||'',
                    ji:q('.hl-ji-t')?.textContent||'',quote:q('.hl-csmsg')?.textContent||'',
                    cta:q('.cross-ref-cta .thread-view')?.textContent||'',tail:q('.tail-hook')?.textContent||'',
                    week:q('.hl-week-title')?.textContent||'',share:share?.textContent||''};
                  return {
                    view:document.body.dataset.view,
                    overflowX:document.documentElement.scrollWidth>document.documentElement.clientWidth,
                    h2Pad:getComputedStyle(q('#view-huangli h2')).paddingRight,
                    subLines:q('#view-huangli h2 .card-sub')?.getClientRects().length||0,
                    share:share?{pos:getComputedStyle(share).position,y:sr.y,h:sr.height,w:sr.width,
                      parent:share.parentElement.className,use:share.querySelector('use')?.getAttribute('href')||''}:null,
                    uses:{h2:q('#view-huangli h2 use')?.getAttribute('href')||'',yi:q('.hl-yi-t use')?.getAttribute('href')||'',
                      ji:q('.hl-ji-t use')?.getAttribute('href')||'',quote:q('.hl-csmsg use')?.getAttribute('href')||'',
                      cta:q('.cross-ref-cta .thread-view use')?.getAttribute('href')||'',tail:q('.tail-hook use')?.getAttribute('href')||'',
                      week:q('.hl-week-title use')?.getAttribute('href')||'',more:q('.hl-more summary use')?.getAttribute('href')||''},
                    emojiHits:Object.entries(structural).filter(([,v])=>emoji.test(v)).map(([k])=>k),
                    more:more?{open:more.open,h:more.getBoundingClientRect().height,count:q('.hl-more-count')?.textContent||''}:null,
                    labels,rows:qa('.hl-detail-row').length,
                    bareRows:qa('#hlResult > .hl-detail-row').length,
                    hourCount:qa('.hl-hour').length,
                    dupShare:qa('#shareHuangli').length
                  };
                }""")
                print(label, "closed", data)
                if errors:
                    failures.append(f"{label} 页面 JS 错误：{errors}")
                if data["view"] != "huangli" or data["overflowX"]:
                    failures.append(f"{label} 黄历视图/横向溢出异常：{data}")
                if data["h2Pad"] != "0px":
                    failures.append(f"{label} 黄历 h2 右侧无效让位未释放：{data}")
                if label in ("desktop", "mobile844", "mobile667") and data["subLines"] != 1:
                    failures.append(f"{label} 黄历副题仍被挤换行：{data}")
                sh = data["share"] or {}
                if sh.get("pos") != "static" or sh.get("h", 0) < 39.5 or \
                        "hl-result-actions" not in sh.get("parent", "") or sh.get("use") != "#i-download":
                    failures.append(f"{label} 分享图未归位/触控回归：{sh}")
                want_uses = {"h2": "#i-moon", "yi": "#i-check", "ji": "#i-error",
                             "quote": "#i-sparkle", "cta": "#i-sparkle", "tail": "#i-moon",
                             "week": "#i-calendar", "more": "#i-scroll"}
                for key, use in want_uses.items():
                    if data["uses"].get(key) != use:
                        failures.append(f"{label} {key} 未使用本地 SVG {use}：{data['uses']}")
                if data["emojiHits"]:
                    failures.append(f"{label} 结构文本仍含系统 emoji：{data['emojiHits']}")
                mo = data["more"] or {}
                if mo.get("open") or mo.get("h", 999) >= 100 or mo.get("count") != f"{data['rows']}条":
                    failures.append(f"{label} 老黄历细节默认折叠/计数回归：{mo}")
                for core in ("冲煞", "时辰", "老话"):
                    if core not in data["labels"]:
                        failures.append(f"{label} 低频细节缺 {core}：{data['labels']}")
                if data["rows"] < 3 or data["bareRows"] or data["hourCount"] != 12 or data["dupShare"] != 1:
                    failures.append(f"{label} 细节行/时辰/分享唯一性回归：{data}")

                page.evaluate("() => { document.querySelector('.hl-more').open = true; }")
                page.wait_for_timeout(180)
                opened = page.evaluate(r"""() => {
                  const q=s=>document.querySelector(s), qa=s=>Array.from(document.querySelectorAll(s));
                  const grid=q('.hl-hours-grid');
                  const hours=qa('.hl-hour');
                  return {open:q('.hl-more')?.open,moreH:q('.hl-more')?.getBoundingClientRect().height||0,
                    cols:grid?getComputedStyle(grid).gridTemplateColumns.split(' ').length:0,
                    hourW:hours[0]?.getBoundingClientRect().width||0,hourH:hours[0]?.getBoundingClientRect().height||0,
                    firstText:hours[0]?.innerText||'',visible:hours.filter(n=>/吉|凶/.test(n.innerText)&&/\d/.test(n.innerText)).length,
                    labels:qa('.hl-detail-label').map(n=>n.textContent.trim()).join('|'),
                    overflowX:document.documentElement.scrollWidth>document.documentElement.clientWidth};
                }""")
                print(label, "open", opened)
                want_cols = 12 if label == "desktop" else 6
                if not opened["open"] or opened["cols"] != want_cols or opened["visible"] != 12 or opened["hourH"] < 45:
                    failures.append(f"{label} 时辰网格/可见文字回归：{opened}")
                if opened["overflowX"]:
                    failures.append(f"{label} 打开细节后横向溢出：{opened}")
                ctx.close()

            # 原位翻日：details 展开状态、问一嘴输入、分享图唯一性都必须留住。
            ctx = browser.new_context(viewport={"width": 390, "height": 844})
            ctx.add_init_script(expanded_seed())
            page = ctx.new_page()
            page.goto(f"{base}/?view=huangli", wait_until="domcontentloaded")
            page.wait_for_selector("#hlResult .hl-more", timeout=12000)
            before = page.evaluate("""() => {
              document.querySelector('.hl-more').open = true;
              document.getElementById('hlAskInput').value = '搬家';
              return document.getElementById('hlResult').dataset.shownDate || '';
            }""")
            page.evaluate("() => document.querySelector('.hl-chip[data-hloffset=\"1\"]').click()")
            page.wait_for_timeout(1500)
            after = page.evaluate("""() => ({
              date:document.getElementById('hlResult').dataset.shownDate || '',
              open:document.querySelector('.hl-more')?.open,
              rows:document.querySelectorAll('.hl-detail-row').length,
              input:document.getElementById('hlAskInput')?.value || '',
              shareCount:document.querySelectorAll('#shareHuangli').length,
              sharePos:getComputedStyle(document.getElementById('shareHuangli')).position
            })""")
            print("refresh", before, after)
            if not before or after["date"] == before or not after["open"] or after["input"] != "搬家" or \
                    after["rows"] < 3 or after["shareCount"] != 1 or after["sharePos"] != "static":
                failures.append(f"原位翻日状态保持回归：before={before} after={after}")
            ctx.close()
            browser.close()
    finally:
        srv.terminate()
        try:
            srv.wait(timeout=5)
        except subprocess.TimeoutExpired:
            srv.kill()
    if failures:
        print("probe_round34_huangli_hierarchy FAIL")
        for f in failures:
            print(" -", f)
        return 1
    print("probe_round34_huangli_hierarchy PASS")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
