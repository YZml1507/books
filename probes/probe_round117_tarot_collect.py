"""probe_round117_tarot_collect.py — 第一百十七轮塔罗新牌点亮回归闸。

用户可见口径：
  1. 本机首次抽到某张牌时，结果区出现「新点亮 X 张牌」与「看看牌册」。
  2. 同日同问题重复抽到同牌，不伪造第二次收集奖励。
  3. 点「看看牌册」打开原有我的牌册并渲染收集进度。
  4. 展开回看是证据检查，不出现新点亮奖励。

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

PORT_CANDIDATES = list(range(8640, 8665))


def free_port(p: int) -> bool:
    with socket.socket() as s:
        return s.connect_ex(("127.0.0.1", p)) != 0


def main() -> int:
    try:
        from playwright.sync_api import sync_playwright
    except ImportError:
        print("probe_round117_tarot_collect SKIP-ENV: playwright 未安装")
        return 2
    port = next((p for p in PORT_CANDIDATES if free_port(p)), None)
    if port is None:
        print("probe_round117_tarot_collect SKIP-ENV: 无空闲端口")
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
            print("probe_round117_tarot_collect SKIP-ENV: 服务未就绪")
            return 2

        seed = (
            "localStorage.setItem('xmguest','1');"
            "localStorage.setItem('welcomed','1');"
            "localStorage.setItem('me',JSON.stringify({y:1990,m:5,d:15,h:10,g:'f'}));"
        )
        with sync_playwright() as pw:
            browser = pw.chromium.launch()
            ctx = browser.new_context(
                viewport={"width": 1280, "height": 800}, service_workers="block",
                timezone_id="Asia/Shanghai")
            ctx.add_init_script(seed)
            page = ctx.new_page()
            errors: list[str] = []
            page.on("pageerror", lambda e: errors.append(str(e)))
            page.goto(f"http://127.0.0.1:{port}/", wait_until="load")
            page.evaluate("() => showView('tarot')")
            page.wait_for_selector("#trQ1", timeout=10000)
            page.fill("#tr_question", "工作")
            page.evaluate("() => document.getElementById('trQ1').click()")
            page.wait_for_selector("#trResult .tarot-card-inner.flipped", timeout=15000)
            first = page.evaluate(
                """() => {
                  const row = document.querySelector('#trResult .tr-collect');
                  const txt = row ? row.innerText.replace(/\\s+/g, '') : '';
                  const card = (document.querySelector('#trResult .tname') || {}).textContent || '';
                  const btn = document.getElementById('trCollectOpen');
                  const rb = btn ? btn.getBoundingClientRect() : {height:0,width:0};
                  return {has:!!row, txt, card, btnH:rb.height, btnW:rb.width};
                }""")
            print(f"首抽点亮行：{first}")
            if not first["has"] or "新点亮1张牌" not in first["txt"] or "看看牌册" not in first["txt"]:
                failures.append(f"首抽未出现一次性新牌点亮反馈：{first}")
            if first["btnH"] < 43.5 or first["btnW"] < 43.5:
                failures.append(f"看看牌册触控目标明显不足44px（含亚像素容差）：{first}")

            if first["has"]:
                page.evaluate("() => document.getElementById('trCollectOpen').click()")
                page.wait_for_selector("#tarotAlbumDrawer[open] .tarot-album-count", timeout=10000)
                album = page.evaluate(
                    """() => ({
                      open: document.getElementById('tarotAlbumDrawer').open,
                      count: (document.querySelector('.tarot-album-count') || {}).innerText || '',
                      hasCard: Array.from(document.querySelectorAll('.tarot-cell.got')).some(e => e.innerText.length > 1)
                    })""")
                print(f"牌册展开：{album}")
                if not album["open"] or not album["hasCard"] or "/" not in album["count"]:
                    failures.append(f"看看牌册未打开并渲染收集进度：{album}")

            # 同日同问题 deterministic 重抽同一张：本机镜像已有它，不能再发奖励。
            page.evaluate("() => document.getElementById('trQ1').click()")
            page.wait_for_timeout(1600)
            repeat = page.evaluate(
                """() => ({
                  collect: !!document.querySelector('#trResult .tr-collect'),
                  card: (document.querySelector('#trResult .tname') || {}).textContent || '',
                  echo: !!document.querySelector('#trResult .tr-echo')
                })""")
            print(f"重复同题：{repeat}")
            if repeat["collect"]:
                failures.append(f"重复同题仍伪造新牌点亮：{repeat}")
            if repeat["card"] != first["card"]:
                failures.append(f"同题同日确定性被破坏：first={first['card']} repeat={repeat['card']}")

            # 冷启展开回看：只重放证据，不把已收集的牌说成新点亮。
            page.reload(wait_until="domcontentloaded")
            page.wait_for_timeout(700)
            page.evaluate("() => showView('tarot')")
            page.wait_for_selector("#rvBtn-tarot:not([hidden])", timeout=10000)
            page.evaluate("() => document.getElementById('rvBtn-tarot').click()")
            page.wait_for_selector("#trResult.is-replay .tarot-card-inner.flipped", timeout=10000)
            replay = page.evaluate(
                """() => ({
                  replay: !!document.querySelector('#trResult.is-replay'),
                  collect: !!document.querySelector('#trResult .tr-collect')
                })""")
            print(f"回看奖励隔离：{replay}")
            if not replay["replay"] or replay["collect"]:
                failures.append(f"展开回看不应出现新点亮奖励：{replay}")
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
        print("probe_round117_tarot_collect FAIL:")
        for f in failures:
            print(" -", f)
        return 1
    print("probe_round117_tarot_collect PASS: 首抽点亮/重复不伪造/牌册跳转/回看隔离达标")
    return 0


if __name__ == "__main__":
    sys.exit(main())
