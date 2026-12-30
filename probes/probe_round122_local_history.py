#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""probe_round122_local_history.py — 第一百二十二轮本机回看闸。

用户可见口径：
  1. 服务端排盘历史禁用且无镜像时，历史页说诚实空态并隐藏 CSV 死入口。
  2. 抽过之后，本机回看可见；文案明确只在你的这台设备。
  3. 镜像行查看/删除不碰云端 id；查看能打开完整结果，删除只清本地。
  4. 列表摘要不再暗藏完整 result 副本，详情仍由 details/LRU 承担。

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

PORT_CANDIDATES = list(range(8900, 8930))


def free_port(p: int) -> bool:
    with socket.socket() as s:
        return s.connect_ex(("127.0.0.1", p)) != 0


def main() -> int:
    try:
        from playwright.sync_api import sync_playwright
    except ImportError:
        print("probe_round122_local_history SKIP-ENV: playwright 未安装")
        return 2
    port = next((p for p in PORT_CANDIDATES if free_port(p)), None)
    if port is None:
        print("probe_round122_local_history SKIP-ENV: 无空闲端口")
        return 2

    env = dict(os.environ)
    env["PYTHONPATH"] = os.pathsep.join([ROOT, os.path.join(ROOT, "src")])
    env["PYTHONIOENCODING"] = "utf-8"
    env["BOOKS_LLM_DISABLE"] = "1"
    env["BOOKS_PAIPAN_HISTORY_DISABLE"] = "1"
    srv = subprocess.Popen(
        [sys.executable, "-m", "uvicorn", "web.app:app",
         "--host", "127.0.0.1", "--port", str(port), "--log-level", "warning"],
        cwd=ROOT, env=env, stdout=subprocess.DEVNULL, stderr=subprocess.STDOUT)
    failures: list[str] = []
    try:
        deadline = time.time() + 90
        while time.time() < deadline:
            try:
                c = http.client.HTTPConnection("127.0.0.1", port, timeout=3)
                c.request("GET", "/api/health")
                if c.getresponse().status == 200:
                    break
            except Exception:
                time.sleep(0.5)
        else:
            print("probe_round122_local_history SKIP-ENV: 服务未就绪")
            return 2

        seed = (
            "localStorage.setItem('xmguest','1');"
            "localStorage.setItem('welcomed','1');"
            "localStorage.setItem('me',JSON.stringify({y:1990,m:5,d:15,h:10,g:'f'}));"
        )
        with sync_playwright() as pw:
            browser = pw.chromium.launch()
            ctx = browser.new_context(
                viewport={"width": 320, "height": 700}, service_workers="block",
                timezone_id="Asia/Shanghai")
            ctx.add_init_script(seed)
            page = ctx.new_page()
            errors: list[str] = []
            detail_requests: list[str] = []
            delete_requests: list[str] = []
            page.on("pageerror", lambda e: errors.append(str(e)))
            page.on("request", lambda r: detail_requests.append(r.url)
                    if "/api/paipan/history/loc" in r.url else None)
            page.on("request", lambda r: delete_requests.append(r.url)
                    if r.method == "DELETE" and "/api/paipan/history" in r.url else None)
            page.goto(f"http://127.0.0.1:{port}/", wait_until="load")
            page.wait_for_function("() => typeof rememberResult === 'function'", timeout=15000)

            # 1) 空镜像：诚实空态 + CSV 死入口隐藏。
            page.evaluate("() => showView('history')")
            page.wait_for_timeout(1200)
            empty = page.evaluate(
                """() => ({
                  text:document.getElementById('historyList')?.innerText || '',
                  csvHidden:document.getElementById('historyExport')?.hidden,
                  mirror:Object.keys((_phMirrorLoad()||{}).items||{}).length
                })""")
            print(f"空镜像态：{empty}")
            if ("还没有本机回看" not in empty["text"] or
                    "铺子不替你存档案" not in empty["text"] or
                    empty["csvHidden"] is not True or empty["mirror"] != 0):
                failures.append(f"禁用态空镜像文案/CSV 不对：{empty}")

            # 2) 真实抽一张塔罗后回本机历史：回看可见。
            page.evaluate("() => showView('tarot')")
            page.wait_for_selector("#trQ1", timeout=10000)
            page.fill("#tr_question", "工作")
            page.evaluate("() => document.getElementById('trQ1').click()")
            page.wait_for_selector("#trResult .tarot-card-inner.flipped", timeout=15000)
            page.evaluate("() => showView('history')")
            page.wait_for_selector("#historyList .ph-item", timeout=10000)
            listed = page.evaluate(
                """() => {
                  const item=document.querySelector('#historyList .ph-item');
                  const mirror=_phMirrorLoad();
                  const itemVal=Object.values(mirror.items||{})[0] || {};
                  const detVal=Object.values(mirror.details||{})[0] || {};
                  return {
                    notice:document.getElementById('historyList')?.innerText || '',
                    mirrorFlag:item?.dataset.mirror || '',
                    type:item?.dataset.type || '',
                    filterHidden:document.getElementById('historyFilter')?.hidden,
                    filterText:document.getElementById('historyFilter')?.innerText || '',
                    csvHidden:document.getElementById('historyExport')?.hidden,
                    itemHasResult:!!itemVal.result,
                    detailHasResult:!!detVal.result
                  };
                }""")
            print(f"本机回看列表：{listed}")
            if ("只在你这台设备上" not in listed["notice"] or
                    listed["mirrorFlag"] != "1" or listed["type"] != "tarot" or
                    listed["filterHidden"] is not False or "塔罗" not in listed["filterText"] or
                    listed["csvHidden"] is not True):
                failures.append(f"本机回看列表/筛选/CSV 不对：{listed}")
            if listed["itemHasResult"] or not listed["detailHasResult"]:
                failures.append(f"镜像摘要仍藏完整 result 或详情缺失：{listed}")

            # 3) 查看直接读本机详情，不发 loc 云端详情请求。
            before_detail_req = len(detail_requests)
            page.click("#historyList .ph-item .ph-open")
            page.wait_for_selector("#historyDetail:not([hidden])", timeout=10000)
            detail = page.evaluate(
                """() => ({
                  text:document.getElementById('historyDetail')?.innerText || '',
                  focused:document.activeElement?.id || ''
                })""")
            print(f"本机详情：len={len(detail['text'])} focus={detail['focused']} detailReq={len(detail_requests)-before_detail_req}")
            if len(detail["text"]) < 20 or len(detail_requests) != before_detail_req:
                failures.append(f"本机详情未打开或误发云端 loc 请求：{detail}")

            # 4) 类型筛选真实生效：补一条 bazi 摘要后，选塔罗只剩塔罗。
            page.evaluate(
                """() => rememberResult('bazi', {paipan:{render:'甲子 乙丑 丙寅 丁卯'}, hour_known:true}, '')""")
            page.evaluate("() => window.__loadPaipanHistory && window.__loadPaipanHistory()")
            page.wait_for_timeout(800)
            page.click("#historyFilter .ph-fchip[data-t='tarot']")
            filt = page.evaluate(
                """() => Array.from(document.querySelectorAll('#historyList .ph-item')).map(x => ({
                  type:x.dataset.type, visible:x.style.display !== 'none'
                }))""")
            print(f"类型筛选：{filt}")
            if not any(x["type"] == "tarot" and x["visible"] for x in filt) or any(x["type"] == "bazi" and x["visible"] for x in filt):
                failures.append(f"本机回看类型筛选错误：{filt}")

            # 5) 删除镜像行：不发云端 DELETE；删完回本机空态。
            page.click("#historyFilter .ph-fchip[data-t='']")
            page.wait_for_timeout(200)
            before_delete_req = len(delete_requests)
            page.click("#historyList .ph-item[data-type='tarot'] .ph-del")
            page.click("#historyList .ph-item[data-type='tarot'] .ph-del")
            page.wait_for_timeout(1500)
            after = page.evaluate(
                """() => ({
                  text:document.getElementById('historyList')?.innerText || '',
                  tarotLeft:Array.from(document.querySelectorAll('#historyList .ph-item')).filter(x => x.dataset.type === 'tarot').length,
                  mirrorTarot:Object.values((_phMirrorLoad()||{}).items||{}).filter(x => x.type === 'tarot').length,
                  baziLeft:Object.values((_phMirrorLoad()||{}).items||{}).filter(x => x.type === 'bazi').length
                })""")
            print(f"本机删除：{after} deleteReq={len(delete_requests)-before_delete_req}")
            if len(delete_requests) != before_delete_req:
                failures.append("镜像行删除误发云端 DELETE")
            if after["tarotLeft"] != 0 or after["mirrorTarot"] != 0 or after["baziLeft"] != 1:
                failures.append(f"镜像行删除未只清本机塔罗：{after}")

            # 6) 删到最后一行后回到诚实空态，不残留说明条/过期筛选。
            page.click("#historyList .ph-item[data-type='bazi'] .ph-del")
            page.click("#historyList .ph-item[data-type='bazi'] .ph-del")
            page.wait_for_timeout(1500)
            final_empty = page.evaluate(
                """() => ({
                  text:document.getElementById('historyList')?.innerText || '',
                  rows:document.querySelectorAll('#historyList .ph-item').length,
                  mirror:Object.keys((_phMirrorLoad()||{}).items||{}).length,
                  csvHidden:document.getElementById('historyExport')?.hidden
                })""")
            print(f"删空后：{final_empty}")
            if ("还没有本机回看" not in final_empty["text"] or final_empty["rows"] != 0 or
                    final_empty["mirror"] != 0 or final_empty["csvHidden"] is not True):
                failures.append(f"删空后未回诚实空态：{final_empty}")

            if errors:
                failures.append("页面 JS 错误：" + " | ".join(errors[:3]))
            ctx.close()
            browser.close()
    finally:
        srv.terminate()
        try:
            srv.wait(timeout=8)
        except Exception:
            srv.kill()

    if failures:
        print("probe_round122_local_history FAIL:")
        for f in failures:
            print(" -", f)
        return 1
    print("probe_round122_local_history PASS: 诚实空态/本机回看/直读详情/筛选/删除/摘要减负达标")
    return 0


if __name__ == "__main__":
    sys.exit(main())
