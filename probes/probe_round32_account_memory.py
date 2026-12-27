"""probe_round32_account_memory.py — 第三十二轮我的页隐私清单闸。

用户可见口径：
  1. 「小满记得的」六组清单和记忆卡头使用本地 SVG，不再依赖系统 emoji。
  2. 典型生辰/足迹摘要允许两行完整可读，不再一行省略号截断。
  3. 行展开明细与两段式「忘掉」不回归。
  4. 排盘历史入口和刷新/导出/备份/导入工具条同用本地 SVG 且触控不缩水。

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
        print("probe_round32_account_memory SKIP-ENV: playwright 未安装")
        return 2
    app_port = next((p for p in range(8785, 8815) if free_port(p)), None)
    if app_port is None:
        print("probe_round32_account_memory SKIP-ENV: 无空闲端口")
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
            print("probe_round32_account_memory SKIP-ENV: 服务未就绪")
            return 2
        base = f"http://127.0.0.1:{app_port}"
        expected = {
            "你的档案": "#i-user",
            "在意的人": "#i-heart",
            "心事": "#i-thought",
            "打卡与仪式": "#i-sparkle",
            "聊过的天": "#i-chat",
            "来过的足迹": "#i-footsteps",
        }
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
                page.goto(base, wait_until="domcontentloaded")
                page.wait_for_timeout(1400)
                page.evaluate("() => document.querySelector('[data-bnav=\"account\"]').click()")
                page.wait_for_timeout(450)
                data = page.evaluate("""() => {
                  const qa=s=>Array.from(document.querySelectorAll(s));
                  return {
                    errors:[],
                    view:document.getElementById('view-account')?.classList.contains('active')||false,
                    h2Use:document.querySelector('#view-account h2 use')?.getAttribute('href')||'',
                    headUse:document.querySelector('.mem-card .acct-head use')?.getAttribute('href')||'',
                    linkUse:document.querySelector('#acctHistoryLink use')?.getAttribute('href')||'',
                    overflowX:document.documentElement.scrollWidth>document.documentElement.clientWidth,
                    rows:qa('.mem-row').map(n=>{
                      const sum=n.querySelector('.mem-sum');
                      const del=n.querySelector('.mem-del');
                      return {label:n.querySelector('.mem-label')?.textContent||'',
                        use:n.querySelector('.mem-ico use')?.getAttribute('href')||'',
                        iconText:n.querySelector('.mem-ico')?.textContent||'',
                        sum:n.querySelector('.mem-sum')?.textContent||'',
                        clamped:sum?sum.scrollHeight>sum.getBoundingClientRect().height+2:false,
                        delH:del?del.getBoundingClientRect().height:0,
                        has:n.classList.contains('has')};
                    })
                  };
                }""")
                print(label, 'account', data)
                if errors:
                    failures.append(f"{label} 页面 JS 错误：{errors}")
                if not data["view"] or data["overflowX"]:
                    failures.append(f"{label} 我的页视图/横向溢出异常：{data}")
                if data["h2Use"] != "#i-user" or data["headUse"] != "#i-memory" or data["linkUse"] != "#i-scroll":
                    failures.append(f"{label} 我的页标题/记忆卡/历史入口 SVG 缺一：{data}")
                rows = {r["label"]: r for r in data["rows"]}
                for lab, use in expected.items():
                    row = rows.get(lab)
                    if not row or row["use"] != use or row["iconText"].strip():
                        failures.append(f"{label} 记忆行 {lab} 图标未本地化：{row}")
                prof = rows.get("你的档案", {})
                trk = rows.get("来过的足迹", {})
                # 320px 下标签+忘掉钮后摘要栏过窄，两行也装不下完整生辰；
                # 那里保留两行 clamp 是有意降级。390px 常见机与桌面必须完整。
                if label != "narrow568" and (prof.get("clamped") or trk.get("clamped")):
                    failures.append(f"{label} 典型生辰/足迹摘要仍被 clamp：{prof}/{trk}")
                for lab in ("你的档案", "聊过的天", "来过的足迹"):
                    row = rows.get(lab, {})
                    if row.get("has") and row.get("delH", 0) < 39.5:
                        failures.append(f"{label} {lab} 忘掉触控缩水：{row}")

                interact = page.evaluate("""() => {
                  const row=document.querySelector('.mem-row.has');
                  row.click();
                  const gid=row.dataset.memgroup;
                  const detail=document.querySelector('.mem-detail[data-memd="'+gid+'"]');
                  const expanded=row.getAttribute('aria-expanded');
                  const detailVisible=detail && !detail.hidden;
                  const btn=row.querySelector('.mem-del');
                  const before=btn.textContent;
                  btn.click();
                  return {gid,expanded,detailVisible,before,after:btn.textContent,
                    armed:btn.dataset.armed,rowStill:!!document.querySelector('.mem-row.has')};
                }""")
                print(label, 'interact', interact)
                if interact["expanded"] != "true" or not interact["detailVisible"]:
                    failures.append(f"{label} 记忆行展开明细回归：{interact}")
                if interact["before"] != "忘掉" or interact["after"] != "再点，真忘掉" or interact["armed"] != "1":
                    failures.append(f"{label} 忘掉两段确认回归：{interact}")

                page.evaluate("() => document.getElementById('acctHistoryLink').click()")
                page.wait_for_timeout(450)
                hist = page.evaluate("""() => {
                  const qa=s=>Array.from(document.querySelectorAll(s));
                  return {
                    active:document.getElementById('view-history')?.classList.contains('active')||false,
                    h2Use:document.querySelector('#view-history h2 use')?.getAttribute('href')||'',
                    overflowX:document.documentElement.scrollWidth>document.documentElement.clientWidth,
                    buttons:qa('.ph-toolbar .ghost').map(n=>{
                      const r=n.getBoundingClientRect();
                      return {text:n.textContent.trim(),use:n.querySelector('use')?.getAttribute('href')||'',
                        x:r.x,y:r.y,w:r.width,h:r.height,mt:parseFloat(getComputedStyle(n).marginTop)};
                    })
                  };
                }""")
                print(label, 'history', hist)
                if not hist["active"] or hist["overflowX"] or hist["h2Use"] != "#i-scroll":
                    failures.append(f"{label} 历史视图/标题/横向溢出异常：{hist}")
                want = {"刷新": "#i-refresh", "导出 CSV": "#i-upload", "备份我的数据": "#i-save", "导入备份": "#i-download"}
                bytext = {b["text"]: b for b in hist["buttons"]}
                for text, use in want.items():
                    b = bytext.get(text)
                    if not b or b["use"] != use or b["h"] < 39.5 or b["mt"] != 0:
                        failures.append(f"{label} 历史工具钮 {text} SVG/触控/margin 异常：{b}")
                rects = list(bytext.values())
                overlap = False
                for i in range(len(rects)):
                    for j in range(i + 1, len(rects)):
                        a, b = rects[i], rects[j]
                        if a["x"] < b["x"] + b["w"] and b["x"] < a["x"] + a["w"] and \
                                a["y"] < b["y"] + b["h"] and b["y"] < a["y"] + a["h"]:
                            overlap = True
                if overlap:
                    failures.append(f"{label} 历史工具钮重叠：{hist}")
                if label in ("mobile844", "mobile667"):
                    if abs(bytext["刷新"]["y"] - bytext["导出 CSV"]["y"]) > 1 or \
                            abs(bytext["备份我的数据"]["y"] - bytext["导入备份"]["y"]) > 1:
                        failures.append(f"{label} 历史工具钮未成两两相邻行：{hist}")
                ctx.close()
            browser.close()
    finally:
        srv.terminate()
        try:
            srv.wait(timeout=5)
        except subprocess.TimeoutExpired:
            srv.kill()
    if failures:
        print("probe_round32_account_memory FAIL")
        for f in failures:
            print(" -", f)
        return 1
    print("probe_round32_account_memory PASS")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
