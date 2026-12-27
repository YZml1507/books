"""probe_round33_leaf_chrome.py — 第三十三轮叶页导航与历史等待态闸。

用户可见口径：
  1. 叶页「返回」是左上 44px 胶囊，不再横贯成输入框；键盘/程序焦点仍清晰。
  2. 返回箭头走本地 SVG，点击仍回首页并把焦点带回首页功能区。
  3. 排盘历史加载中显示列表骨架并标 aria-busy，不再一行字加大空白。
  4. 留档禁用/真正无记录空态有本地插画、清楚说明和可点出口。

退出码：0 全绿；1 有回归；2 环境不可用。
"""
from __future__ import annotations

import http.client
import json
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
        print("probe_round33_leaf_chrome SKIP-ENV: playwright 未安装")
        return 2
    app_port = next((p for p in range(8785, 8815) if free_port(p)), None)
    if app_port is None:
        print("probe_round33_leaf_chrome SKIP-ENV: 无空闲端口")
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
            print("probe_round33_leaf_chrome SKIP-ENV: 服务未就绪")
            return 2
        base = f"http://127.0.0.1:{app_port}"
        with sync_playwright() as pw:
            browser = pw.chromium.launch()
            # 1) 返回胶囊：三类功能叶页 × 四视口。
            for label, vp in (("desktop", {"width": 1280, "height": 800}),
                              ("mobile844", {"width": 390, "height": 844}),
                              ("mobile667", {"width": 390, "height": 667}),
                              ("narrow568", {"width": 320, "height": 568})):
                for view in ("bazi", "tarot", "history"):
                    ctx = browser.new_context(viewport=vp)
                    ctx.add_init_script(expanded_seed())
                    page = ctx.new_page()
                    errors: list[str] = []
                    page.on("pageerror", lambda e: errors.append(str(e)))
                    page.goto(f"{base}/?view={view}", wait_until="domcontentloaded")
                    page.wait_for_timeout(1300)
                    data = page.evaluate("""() => {
                      const n=document.getElementById('viewBack');
                      const r=n?.getBoundingClientRect();
                      const cs=n?getComputedStyle(n):null;
                      const inkProbe=document.createElement('span');
                      inkProbe.style.color='var(--primary-ink)';
                      document.body.appendChild(inkProbe);
                      const ink=getComputedStyle(inkProbe).color;
                      inkProbe.remove();
                      const sub=document.querySelector('.view.active h2 .card-sub');
                      return {view:document.body.dataset.view,
                        errors:[],overflowX:document.documentElement.scrollWidth>document.documentElement.clientWidth,
                        hidden:n?.hidden,w:r?.width,h:r?.height,x:r?.x,y:r?.y,
                        text:n?.innerText||'',raw:n?.textContent||'',use:n?.querySelector('use')?.getAttribute('href')||'',
                        focused:document.activeElement===n,outlineWidth:cs?.outlineWidth||'',outlineColor:cs?.outlineColor||'',
                        primaryInk:ink,subPad:sub?getComputedStyle(sub).paddingLeft:'',
                        subRects:sub?sub.getClientRects().length:0,
                        histPadRight:document.querySelector('#view-history h2')?getComputedStyle(document.querySelector('#view-history h2')).paddingRight:''};
                    }""")
                    print(label, view, "back", data)
                    if errors:
                        failures.append(f"{label}/{view} 页面 JS 错误：{errors}")
                    if data["view"] != view or data["overflowX"] or data["hidden"]:
                        failures.append(f"{label}/{view} 叶页/横向溢出/返回显隐异常：{data}")
                    if data["use"] != "#i-back" or "←" in data["raw"]:
                        failures.append(f"{label}/{view} 返回箭头未本地化：{data}")
                    if data["w"] >= 110 or data["h"] < 39.5:
                        failures.append(f"{label}/{view} 返回胶囊尺寸回归：{data}")
                    if not data["focused"] or float(data["outlineWidth"].replace("px", "")) < 2:
                        failures.append(f"{label}/{view} 返回程序焦点/焦点环回归：{data}")
                    if data["outlineColor"] != data["primaryInk"]:
                        failures.append(f"{label}/{view} 返回焦点环未主题化：{data}")
                    if data["subPad"] != "7px":
                        failures.append(f"{label}/{view} h2 副题间距缺失：{data}")
                    if view == "history":
                        if label in ("desktop", "mobile844", "mobile667") and data["subRects"] != 1:
                            failures.append(f"{label}/{view} 历史副题仍换行：{data}")
                        if data["histPadRight"] != "0px":
                            failures.append(f"{label}/{view} 历史 h2 右侧无效让位未释放：{data}")
                    page.evaluate("() => document.getElementById('viewBack').click()")
                    page.wait_for_timeout(250)
                    backhome = page.evaluate("""() => ({
                      view:document.body.dataset.view,
                      hidden:document.getElementById('viewBack')?.hidden,
                      active:document.activeElement?.id || document.activeElement?.className || ''
                    })""")
                    print(label, view, "backhome", backhome)
                    if backhome["view"] != "home" or not backhome["hidden"] or backhome["active"] != "funcGrid":
                        failures.append(f"{label}/{view} 返回首页/焦点落回功能区回归：{backhome}")
                    ctx.close()

            # 2) 骨架：按住历史 API，加载中必须是三条列表骨架 + aria-busy。
            ctx = browser.new_context(viewport={"width": 390, "height": 844})
            ctx.add_init_script(expanded_seed())
            page = ctx.new_page()
            held = []
            page.route("**/api/paipan/history**", lambda route: held.append(route))
            page.goto(f"{base}/?view=history", wait_until="domcontentloaded")
            page.wait_for_timeout(550)
            skel = page.evaluate("""() => ({
              busy:document.getElementById('historyList')?.getAttribute('aria-busy'),
              rows:document.querySelectorAll('#historyList .ph-skel-row').length,
              chips:document.querySelectorAll('#historyList .ph-skel-chip').length,
              lines:document.querySelectorAll('#historyList .ph-skel-line').length,
              btns:document.querySelectorAll('#historyList .ph-skel-btn').length,
              firstH:document.querySelector('#historyList .ph-skel-row')?.getBoundingClientRect().height || 0,
              text:document.getElementById('historyList')?.innerText || ''
            })""")
            print("skeleton", skel)
            if skel["busy"] != "true" or skel["rows"] != 3 or skel["chips"] != 3 or \
                    skel["lines"] != 6 or skel["btns"] != 6 or skel["firstH"] < 100:
                failures.append(f"历史加载骨架/aria-busy 回归：{skel}")
            for route in held:
                try:
                    route.abort()
                except Exception:
                    pass
            ctx.close()

            # 3) 禁用/空态：结构、插画、SVG 出口、aria-busy 收尾。
            for mode, payload, want_title, want_copy, click_index, want_view in (
                ("disabled", {"disabled": True, "items": [], "total": 0},
                 "这台铺子不替你留档", "命盘照算，只是看过就散", 0, "home"),
                ("empty", {"items": [], "total": 0},
                 "还没有占卜记录", "命盘、桃花、合婚、塔罗、六爻、起名都会收在这里", 1, "taohua"),
            ):
                ctx = browser.new_context(viewport={"width": 390, "height": 844})
                ctx.add_init_script(expanded_seed())
                page = ctx.new_page()
                body = json.dumps(payload, ensure_ascii=False)
                page.route("**/api/paipan/history**", lambda route, _request, body=body: route.fulfill(
                    status=200, content_type="application/json", body=body))
                page.goto(f"{base}/?view=history", wait_until="domcontentloaded")
                page.wait_for_timeout(1000)
                state = page.evaluate("""() => ({
                  busy:document.getElementById('historyList')?.getAttribute('aria-busy'),
                  title:document.querySelector('#historyList .ph-empty-title')?.textContent || '',
                  copy:document.querySelector('#historyList .ph-empty-copy')?.textContent || '',
                  img:document.querySelector('#historyList .ph-empty-img')?.getAttribute('src') || '',
                  actions:Array.from(document.querySelectorAll('#historyList .ph-empty-actions button')).map(n=>({
                    text:n.innerText,use:n.querySelector('use')?.getAttribute('href')||'',view:n.dataset.view,
                    h:n.getBoundingClientRect().height
                  }))
                })""")
                print(mode, "empty-state", state)
                if state["busy"] is not None or state["title"] != want_title or want_copy not in state["copy"]:
                    failures.append(f"{mode} 历史空态标题/说明/aria-busy 回归：{state}")
                if state["img"] != "/static/cream/cream-icon-history.jpg":
                    failures.append(f"{mode} 历史空态插画未本地化：{state}")
                want_actions = [("去抽今日一签", "#i-sparkle", "home"), ("测测桃花", "#i-heart", "taohua")]
                for i, (text, use, view) in enumerate(want_actions):
                    got = state["actions"][i] if i < len(state["actions"]) else {}
                    if got.get("text") != text or got.get("use") != use or got.get("view") != view or got.get("h", 0) < 39.5:
                        failures.append(f"{mode} 历史空态出口 {text} 异常：{got}")
                if len(state["actions"]) > click_index:
                    page.evaluate(
                        "(i) => document.querySelectorAll('#historyList .ph-empty-actions button')[i].click()",
                        click_index)
                    page.wait_for_timeout(300)
                    landed = page.evaluate("() => document.body.dataset.view")
                    if landed != want_view:
                        failures.append(f"{mode} 历史空态出口不可点：{landed} != {want_view}")
                ctx.close()
            browser.close()
    finally:
        srv.terminate()
        try:
            srv.wait(timeout=5)
        except subprocess.TimeoutExpired:
            srv.kill()
    if failures:
        print("probe_round33_leaf_chrome FAIL")
        for f in failures:
            print(" -", f)
        return 1
    print("probe_round33_leaf_chrome PASS")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
