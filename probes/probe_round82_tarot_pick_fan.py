#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""R82 塔罗「自己抽」响应式牌背扇回归。

判据：
1. 桌面不再把内容区机械三等分：≥900px 默认 9 张牌背一行，面板/确认钮完整落进视口。
2. 平板 6 列、手机 4 列；打开面板自动滚入视口，窄屏完整选择区也在一屏内。
3. 牌背保持 2:3、触控宽度不小于 44px，无横向溢出、无页面 JS 错误。
4. 点选顺序徽章和 `就开这几张` 成局链路不回退；高级凯尔特 18 张候选也不撑破宽度。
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

VPS = (
    ("desktop1280", {"width": 1280, "height": 800}, 9, ""),
    ("laptop1366", {"width": 1366, "height": 768}, 9, ""),
    ("tablet768", {"width": 768, "height": 1024}, 6, ""),
    ("mobile390", {"width": 390, "height": 844}, 4, ""),
    ("narrow320", {"width": 320, "height": 568}, 4, ""),
    ("mobile390-dark", {"width": 390, "height": 844}, 4, "dark"),
)

AUDIT = r"""() => {
  const R=s=>{const e=document.querySelector(s);if(!e)return null;const r=e.getBoundingClientRect();return{y:r.y,b:r.bottom,w:r.width,h:r.height,vis:e.checkVisibility()}};
  const backs=[...document.querySelectorAll('#trPickFan .tr-back')].map(e=>{const r=e.getBoundingClientRect();return{x:r.x,y:r.y,b:r.bottom,w:r.width,h:r.height,on:e.classList.contains('on'),order:e.dataset.order||''}});
  const rows=[];backs.forEach(c=>{let row=rows.find(r=>Math.abs(r.y-c.y)<8);if(!row){row={y:c.y,cs:[]};rows.push(row)}row.cs.push(c)});
  const rowInfo=rows.map(r=>({y:r.y,n:r.cs.length}));
  return {
    vh:innerHeight,scrollY,ox:document.documentElement.scrollWidth-document.documentElement.clientWidth,
    panel:R('#trPickPanel'),fan:R('#trPickFan'),hint:R('#trPickHint'),go:R('#trPickGo'),
    backs,rows:rowInfo,cols:rowInfo[0]?rowInfo[0].n:0,
    fanCols:getComputedStyle(document.getElementById('trPickFan')).gridTemplateColumns.split(' ').length,
    goDisabled:document.getElementById('trPickGo').disabled,
    theme:document.documentElement.dataset.theme||''
  };
}"""


def main() -> int:
    try:
        from playwright.sync_api import sync_playwright
    except ImportError:
        print("probe_round82_tarot_pick_fan SKIP-ENV: playwright 未安装")
        return 2
    app_port = next((p for p in range(9480, 9515) if free_port(p)), None)
    if app_port is None:
        print("probe_round82_tarot_pick_fan SKIP-ENV: 无空闲端口")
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
            print("probe_round82_tarot_pick_fan SKIP-ENV: 服务未就绪")
            return 2
        base = f"http://127.0.0.1:{app_port}"

        with sync_playwright() as pw:
            browser = pw.chromium.launch()
            for label, vp, cols, theme in VPS:
                ctx = browser.new_context(viewport=vp, service_workers="block")
                seed = "localStorage.setItem('xmguest','1');"
                if theme:
                    seed += "localStorage.setItem('uiTheme','%s');" % theme
                ctx.add_init_script(seed)
                page = ctx.new_page()
                errors: list[str] = []
                page.on("pageerror", lambda e: errors.append(str(e)))
                page.goto(base + "/?view=tarot", wait_until="domcontentloaded")
                page.wait_for_timeout(1200)
                page.click("#trQPick")
                page.wait_for_timeout(900)
                d = page.evaluate(AUDIT)
                if d["ox"] > 0:
                    failures.append(f"{label} 横向溢出 {d['ox']}")
                if d["fanCols"] != cols or d["cols"] != cols:
                    failures.append(f"{label} 响应式列数不对：css={d['fanCols']} row={d['cols']} rows={d['rows']}")
                if len(d["backs"]) != 9:
                    failures.append(f"{label} 默认候选池不是 9 张：{len(d['backs'])}")
                if not d["panel"]["vis"] or not d["go"]["vis"]:
                    failures.append(f"{label} 面板/确认钮不可见：panel={d['panel']} go={d['go']}")
                if d["panel"]["y"] < -1 or d["panel"]["b"] > d["vh"] + 1:
                    failures.append(f"{label} 默认选择区未完整落进视口：vh={d['vh']} panel={d['panel']}")
                if any(c["y"] < -1 or c["b"] > d["vh"] + 1 for c in d["backs"]):
                    failures.append(f"{label} 默认牌背有卡牌掉出视口：{d['backs']}")
                small = [c for c in d["backs"] if c["w"] < 44 or c["h"] < 66]
                if small:
                    failures.append(f"{label} 牌背触控尺寸回退：{small[:2]}")
                big = [c for c in d["backs"] if c["w"] > 130 or c["h"] > 200]
                if big:
                    failures.append(f"{label} 牌背仍是巨型桌面卡：{big[:2]}")
                ratio_bad = [c for c in d["backs"] if abs((c["h"] / c["w"]) - 1.5) > 0.08]
                if ratio_bad:
                    failures.append(f"{label} 牌背 2:3 比例丢失：{ratio_bad[:2]}")

                # 点选顺序/成局链路仍是原产品语义。
                for i in range(3):
                    page.click(f"#trPickFan .tr-back >> nth={i}")
                    page.wait_for_timeout(80)
                picked = page.evaluate(r"""() => ({
                  disabled:document.getElementById('trPickGo').disabled,
                  order:[...document.querySelectorAll('#trPickFan .tr-back.on')].map(e=>e.dataset.order),
                  hint:document.getElementById('trPickHint').innerText
                })""")
                if picked["disabled"] or picked["order"] != ["1", "2", "3"] or "齐啦" not in picked["hint"]:
                    failures.append(f"{label} 点选顺序/确认状态回归：{picked}")
                page.click("#trPickGo")
                page.wait_for_timeout(1500)
                done = page.evaluate(r"""() => ({
                  open:document.getElementById('trPickPanel').style.display,
                  txt:(document.getElementById('trResult').innerText||'').length,
                  ox:document.documentElement.scrollWidth-document.documentElement.clientWidth
                })""")
                if done["open"] == "block" or done["txt"] < 60 or done["ox"] > 0:
                    failures.append(f"{label} 成局链路回归：{done}")
                if errors:
                    failures.append(f"{label} 页面 JS 错误：" + " | ".join(errors[:3]))
                ctx.close()

            # 高级凯尔特：18 张候选允许两行，但绝不能撑破桌面宽度或恢复巨卡。
            ctx = browser.new_context(viewport={"width": 1280, "height": 800}, service_workers="block")
            ctx.add_init_script("localStorage.setItem('xmguest','1');")
            page = ctx.new_page()
            errors = []
            page.on("pageerror", lambda e: errors.append(str(e)))
            page.goto(base + "/?view=tarot", wait_until="domcontentloaded")
            page.wait_for_timeout(1200)
            page.click("#tarotMoreBtn")
            page.click("#view-tarot details.pro-drawer:not(#tarotAlbumDrawer) summary")
            page.select_option("#tr_spread", "celtic")
            page.click("#trQPick")
            page.wait_for_timeout(900)
            d = page.evaluate(AUDIT)
            if len(d["backs"]) != 18 or d["fanCols"] != 9 or len(d["rows"]) != 2:
                failures.append(f"celtic 桌面候选行/列不对：n={len(d['backs'])} cols={d['fanCols']} rows={d['rows']}")
            if d["ox"] > 0 or any(c["w"] > 130 or c["w"] < 44 for c in d["backs"]):
                failures.append(f"celtic 桌面宽度/牌尺寸回归：ox={d['ox']} backs={d['backs'][:2]}")
            if errors:
                failures.append("celtic 页面 JS 错误：" + " | ".join(errors[:3]))
            ctx.close()
            browser.close()
    finally:
        srv.terminate()
        try:
            srv.wait(timeout=5)
        except subprocess.TimeoutExpired:
            srv.kill()

    if failures:
        print("probe_round82_tarot_pick_fan FAIL")
        for f in failures:
            print(" -", f)
        return 1
    print("probe_round82_tarot_pick_fan PASS desktop/laptop/tablet/mobile/narrow/dark/celtic")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
