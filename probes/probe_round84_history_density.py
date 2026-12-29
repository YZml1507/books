#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""R84 排盘历史信息密度/操作层级回归。

判据：
1. 移动端筛选一行、四个数据工具 2×2，全部可见且不裁字；桌面保持一行。
2. 320×568 首条记录及查看/删除完整落在底部导航前；桌面空摘要行约 70px。
3. 标题左对齐、时间靠右；桌面操作列右置，不再把标题甩到行中央。
4. 类型筛选、查看详情、删除 armed/自动取消不回退；无横向溢出/JS 错误。
"""
import http.client
import json
import os
import re
import subprocess
import sys
import time
from datetime import datetime, timedelta

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
for _p in (ROOT, os.path.join(ROOT, "src")):
    if _p not in sys.path:
        sys.path.insert(0, _p)
try:
    sys.stdout.reconfigure(encoding="utf-8")
except Exception:
    pass

from probes.probe_round27_chat_hierarchy import free_port  # noqa: E402

NOW = datetime.now()
T1 = NOW.isoformat(timespec="seconds")
T2 = (NOW - timedelta(hours=1)).isoformat(timespec="seconds")
T3 = (NOW - timedelta(days=1)).isoformat(timespec="seconds")
ITEMS = [
    {"id": 901, "ts": T1, "name": "梦见被追", "type": "dream", "question": "", "result_summary": {"paipan_render": ""}},
    {"id": 902, "ts": T2, "name": "3 张牌阵", "type": "tarot", "question": "", "result_summary": {"paipan_render": ""}},
    {"id": 903, "ts": T3, "name": "probe 命盘", "type": "bazi", "question": "", "result_summary": {"paipan_render": "甲子 乙丑 丙寅 丁卯"}},
]
DETAIL = {
    "id": 901,
    "ts": T1,
    "name": "梦见被追",
    "type": "dream",
    "question": "",
    "result": {
        "echo": "梦见被人追着跑",
        "action": "今晚先把担心写下来",
        "warm": {"reply": ["梦是在提醒你最近有点紧张。"]},
        "symbols": [],
    },
}

AUDIT = r"""() => {
  const q=s=>document.querySelector(s),qa=s=>[...document.querySelectorAll(s)];
  const R=e=>{if(!e)return null;const r=e.getBoundingClientRect();return{x:r.x,y:r.y,b:r.bottom,h:r.height,w:r.width,vis:e.checkVisibility(),txt:(e.innerText||'').replace(/\s+/g,' ').trim(),scroll:e.scrollWidth,client:e.clientWidth}};
  const nav=q('#bottomNav');
  const navY=nav&&getComputedStyle(nav).display!=='none'?nav.getBoundingClientRect().y:innerHeight+9999;
  const item=q('.ph-item');
  return {
    navY,ox:document.documentElement.scrollWidth-document.documentElement.clientWidth,
    toolbar:R(q('.ph-toolbar')),filter:R(q('#historyFilter')),
    chips:qa('.ph-fchip').map(R),
    tools:['historyRefresh','historyExport','historyExportJson','historyImportBtn'].map(id=>R(document.getElementById(id))),
    group:R(q('.ph-group-label')),item:R(item),head:R(q('.ph-head')),name:R(q('.ph-name')),ts:R(q('.ph-ts')),actions:R(q('.ph-actions')),open:R(q('.ph-open')),del:R(q('.ph-del')),
    count:qa('.ph-item').length
  };
}"""


def main() -> int:
    try:
        from playwright.sync_api import sync_playwright
    except ImportError:
        print("probe_round84_history_density SKIP-ENV: playwright 未安装")
        return 2
    app_port = next((p for p in range(9560, 9595) if free_port(p)), None)
    if app_port is None:
        print("probe_round84_history_density SKIP-ENV: 无空闲端口")
        return 2
    env = dict(os.environ)
    env["PYTHONPATH"] = os.pathsep.join([ROOT, os.path.join(ROOT, "src")])
    env["PYTHONIOENCODING"] = "utf-8"
    env["BOOKS_LLM_DISABLE"] = "1"
    srv = subprocess.Popen(
        [sys.executable, "-m", "uvicorn", "web.app:app", "--host", "127.0.0.1", "--port", str(app_port), "--log-level", "warning"],
        cwd=ROOT, env=env, stdout=subprocess.DEVNULL, stderr=subprocess.STDOUT)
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
            print("probe_round84_history_density SKIP-ENV: 服务未就绪")
            return 2
        base = f"http://127.0.0.1:{app_port}"
        list_body = json.dumps({"items": ITEMS, "total": len(ITEMS)}, ensure_ascii=False)
        detail_body = json.dumps(DETAIL, ensure_ascii=False)

        def route_history(route):
            url = route.request.url
            if re.search(r"/api/paipan/history/\d+(?:\?|$)", url):
                route.fulfill(status=200, content_type="application/json", body=detail_body)
            elif "/api/paipan/history" in url:
                route.fulfill(status=200, content_type="application/json", body=list_body)
            else:
                route.continue_()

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
                    seed += "localStorage.setItem('uiTheme','dark');"
                ctx.add_init_script(seed)
                page = ctx.new_page()
                errors: list[str] = []
                page.on("pageerror", lambda e: errors.append(str(e)))
                page.route("**/api/paipan/history**", route_history)
                page.goto(base + "/?view=history", wait_until="domcontentloaded")
                page.wait_for_selector(".ph-item", timeout=10000)
                page.wait_for_timeout(500)
                d = page.evaluate(AUDIT)
                print(label, d)
                if d["ox"] > 0:
                    failures.append(f"{label} 横向溢出 {d['ox']}")
                if min(x["h"] for x in d["tools"] + d["chips"]) < 39.5:
                    failures.append(f"{label} 工具/筛选触控高度回归：{d}")
                if any(x["scroll"] > x["client"] + 1 for x in d["tools"] + d["chips"]):
                    failures.append(f"{label} 工具/筛选文字裁切：{d}")
                if label.startswith("desktop"):
                    if d["toolbar"]["h"] > 48 or len({round(x["y"]) for x in d["tools"]}) != 1:
                        failures.append(f"桌面工具区未保持一行：{d}")
                    if d["item"]["h"] > 76 or d["actions"]["x"] < d["item"]["x"] + d["item"]["w"] - 180:
                        failures.append(f"桌面记录行未压缩/操作列未右置：{d}")
                    if d["name"]["x"] > d["item"]["x"] + 100:
                        failures.append(f"桌面标题仍被甩到行中央：{d}")
                else:
                    if d["toolbar"]["h"] > 152:
                        failures.append(f"{label} 移动工具区仍过高：{d['toolbar']}")
                    rows = [sorted(round(x["y"]) for x in d["tools"][:2]), sorted(round(x["y"]) for x in d["tools"][2:])]
                    if len(set(rows[0])) != 1 or len(set(rows[1])) != 1 or rows[0] == rows[1]:
                        failures.append(f"{label} 移动工具未收成 2×2：{d['tools']}")
                    if d["item"]["h"] > 104 or d["item"]["b"] > d["navY"] or d["open"]["b"] > d["navY"]:
                        failures.append(f"{label} 首条记录/操作未完整进首屏：nav={d['navY']} item={d['item']} open={d['open']}")
                if errors:
                    failures.append(f"{label} JS 错误：" + " | ".join(errors[:3]))
                ctx.close()

            # 交互链：筛选、查看详情、删除 armed/自动取消。
            ctx = browser.new_context(viewport={"width": 320, "height": 568}, service_workers="block")
            ctx.add_init_script("localStorage.setItem('xmguest','1');")
            page = ctx.new_page()
            errors = []
            page.on("pageerror", lambda e: errors.append(str(e)))
            page.route("**/api/paipan/history**", route_history)
            page.goto(base + "/?view=history", wait_until="domcontentloaded")
            page.wait_for_selector(".ph-item", timeout=10000)
            page.click('.ph-fchip[data-t="tarot"]')
            page.wait_for_timeout(180)
            filt = page.evaluate("""() => ({
              visible:[...document.querySelectorAll('.ph-item')].filter(e=>e.checkVisibility()).map(e=>e.dataset.type),
              pressed:[...document.querySelectorAll('.ph-fchip')].map(e=>e.getAttribute('aria-pressed'))
            })""")
            print("filter", filt)
            if filt["visible"] != ["tarot"] or filt["pressed"].count("true") != 1:
                failures.append(f"类型筛选链路回归：{filt}")
            page.click('.ph-fchip[data-t=""]')
            page.wait_for_timeout(120)
            page.click('.ph-item[data-id="901"] .ph-open')
            page.wait_for_timeout(700)
            opened = page.evaluate("""() => ({
              hidden:document.getElementById('historyDetail').hidden,
              text:document.getElementById('historyDetail').innerText.slice(0,120),
              share:!!document.getElementById('phShareBtn')
            })""")
            print("open_detail", opened)
            if opened["hidden"] or "梦见被人追着跑" not in opened["text"] or not opened["share"]:
                failures.append(f"查看详情链路回归：{opened}")
            page.click('.ph-item[data-id="901"] .ph-del')
            page.wait_for_timeout(160)
            armed = page.evaluate("""() => {
              const b=document.querySelector('.ph-item[data-id="901"] .ph-del');
              return {text:b.innerText,cls:b.className,label:b.getAttribute('aria-label')};
            }""")
            page.wait_for_timeout(3300)
            reset = page.evaluate("""() => {
              const b=document.querySelector('.ph-item[data-id="901"] .ph-del');
              return {text:b.innerText,cls:b.className,label:b.getAttribute('aria-label')};
            }""")
            print("delete_arm_reset", {"armed": armed, "reset": reset})
            if "再点一次" not in armed["text"] or "ph-del-armed" not in armed["cls"] or reset["text"] != "删除" or "ph-del-armed" in reset["cls"]:
                failures.append(f"删除两段式 armed/复位回归：armed={armed} reset={reset}")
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
        print("probe_round84_history_density FAIL")
        for f in failures:
            print(" -", f)
        return 1
    print("probe_round84_history_density PASS desktop/mobile/narrow/dark/interactions")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
