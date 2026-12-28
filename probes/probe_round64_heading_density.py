#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""probe_round64_heading_density.py — 第六十四轮功能页标题区密度回归。

判据：
1. 320px 下核心表单页 h2 不再为无对象角标空留 92px，塔罗/八字/起名/六爻回到 43px 级。
2. 动态兜底仍生效：卡片直接子级出现 .fav-btn 时 h2 恢复 92px，让位消失后回 0。
3. 塔罗结果动作保持 static 流内布局，且任何 .fav-btn 不与同卡 h2 几何重叠。
4. desktop/mobile/narrow/dark 无横向溢出和 JS 错误。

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

CORE_MAX = {
    "renge": 76,
    "tarot": 45,
    "bazi": 45,
    "dream": 45,
    "qiming": 45,
    "liuyao": 45,
    "hehun": 42,
    "account": 45,
    "history": 45,
}
VIEWS = ["renge", "tarot", "bazi", "huangli", "hehun", "xingzuo", "dream", "qiming",
         "liuyao", "oracle", "mochi", "qian", "ansb", "muyu", "account", "history", "read"]


def main() -> int:
    try:
        from playwright.sync_api import sync_playwright
    except ImportError:
        print("probe_round64_heading_density SKIP-ENV: playwright 未安装")
        return 2
    app_port = next((p for p in range(8876, 8905) if free_port(p)), None)
    if app_port is None:
        print("probe_round64_heading_density SKIP-ENV: 无空闲端口")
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
            print("probe_round64_heading_density SKIP-ENV: 服务未就绪")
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
                ctx = browser.new_context(viewport=vp)
                seed = expanded_seed()
                if theme:
                    seed += "\nlocalStorage.setItem('uiTheme','" + theme + "');"
                ctx.add_init_script(seed)
                page = ctx.new_page()
                errors: list[str] = []
                page.on("pageerror", lambda e: errors.append(str(e)))
                for view in VIEWS:
                    page.goto(base + "/?view=" + view, wait_until="domcontentloaded")
                    page.wait_for_timeout(180)
                    d = page.evaluate(r"""(view) => {
                      const h=document.querySelector('#view-'+view+' .card h2');
                      if(!h)return null;
                      return {h:h.getBoundingClientRect().height,pad:getComputedStyle(h).paddingRight,
                        ox:document.documentElement.scrollWidth-document.documentElement.clientWidth};
                    }""", view)
                    if not d:
                        failures.append(f"{label} {view} 缺少首张卡 h2")
                        continue
                    if d["ox"] > 0:
                        failures.append(f"{label} {view} 横向溢出：{d}")
                    if d["pad"] != "0px":
                        failures.append(f"{label} {view} 无角标仍保留右侧空位：{d}")
                    if label == "narrow320" and view in CORE_MAX and d["h"] > CORE_MAX[view]:
                        failures.append(f"{label} {view} 标题区仍过高：{d['h']} > {CORE_MAX[view]}")
                # 动态兜底：只在卡片直接子级真出现角标按钮时恢复 92px。
                page.goto(base + "/?view=tarot", wait_until="domcontentloaded")
                page.wait_for_timeout(220)
                fallback = page.evaluate(r"""() => {
                  const card=document.querySelector('#view-tarot .card'),h=card.querySelector('h2');
                  const before=getComputedStyle(h).paddingRight;
                  const btn=document.createElement('button');btn.className='fav-btn';btn.type='button';btn.textContent='测';
                  card.appendChild(btn);
                  const during=getComputedStyle(h).paddingRight;
                  btn.remove();
                  const after=getComputedStyle(h).paddingRight;
                  return {before,during,after};
                }""")
                if fallback != {"before": "0px", "during": "92px", "after": "0px"}:
                    failures.append(f"{label} 动态角标让位兜底回归：{fallback}")
                # 代表结果页：塔罗分享动作必须是流内 static，且任何分享/收藏钮不压同卡标题。
                page.fill("#tr_question", "这段感情怎么走？")
                page.evaluate("document.querySelector('#tr_seed').value='42'")
                page.click("#trQ3")
                page.wait_for_selector(".tarot-result-card .tr-answer-card", timeout=10000)
                overlap = page.evaluate(r"""() => {
                  const qa=s=>Array.from(document.querySelectorAll(s));
                  const inter=(a,b)=>!(a.right<=b.left||a.left>=b.right||a.bottom<=b.top||a.top>=b.bottom);
                  return qa('#view-tarot .fav-btn').map(btn=>{
                    const card=btn.closest('.card'),h=card?card.querySelector('h2'):null;
                    const br=btn.getBoundingClientRect(),hr=h?h.getBoundingClientRect():null;
                    return {id:btn.id||btn.innerText.trim(),pos:getComputedStyle(btn).position,
                      overlap:!!hr&&inter(br,hr)};
                  });
                }""")
                bad = [x for x in overlap if x["overlap"]]
                if bad or any(x["id"] == "shareTarot" and x["pos"] != "static" for x in overlap):
                    failures.append(f"{label} 塔罗结果按钮压题/定位回归：{overlap}")
                if errors:
                    failures.append(label + " 页面 JS 错误：" + " | ".join(errors[:3]))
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
        print("probe_round64_heading_density FAIL")
        for f in failures:
            print(" -", f)
        return 1
    print("probe_round64_heading_density PASS desktop/mobile/narrow/dark")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
