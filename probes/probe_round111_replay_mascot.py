"""probe_round111_replay_mascot.py — 第一百十一轮回看牌面/小满入口回归闸。

用户可见口径：
  1. 冷启后点塔罗「展开回看」，牌直接亮真实正面，不停在牌背或 emoji 兜底。
  2. 回看是查证据，不重演抽牌翻转动画；正常首次抽牌仍保留翻面。
  3. 桌面聊天入口露出统一的小满 mascot，触控尺寸/开关语义不变（R113 升级为全身形态）。
  4. 小熊微动效只动 transform；prefers-reduced-motion 下完全静止。

退出码：0 全绿；1 有回归；2 环境不可用。
"""
from __future__ import annotations

import http.client
import json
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

PORT_CANDIDATES = list(range(8610, 8630))


def free_port(p: int) -> bool:
    with socket.socket() as s:
        return s.connect_ex(("127.0.0.1", p)) != 0


def main() -> int:
    try:
        from playwright.sync_api import sync_playwright
    except ImportError:
        print("probe_round111_replay_mascot SKIP-ENV: playwright 未安装")
        return 2
    port = next((p for p in PORT_CANDIDATES if free_port(p)), None)
    if port is None:
        print("probe_round111_replay_mascot SKIP-ENV: 无空闲端口")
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
            print("probe_round111_replay_mascot SKIP-ENV: 服务未就绪")
            return 2

        seed = (
            "localStorage.setItem('xmguest','1');"
            "localStorage.setItem('welcomed','1');"
            "localStorage.setItem('me',JSON.stringify({y:1990,m:5,d:15,h:10,g:'f'}));"
        )
        tarot_manifest = json.load(open(
            os.path.join(ROOT, "web", "static", "tarot", "manifest.json"),
            encoding="utf-8"))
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

            # 首次抽牌仍保留正常翻面叙事。
            page.evaluate("() => showView('tarot')")
            page.wait_for_selector("#trQ1", timeout=10000)
            page.fill("#tr_question", "工作")
            page.evaluate("() => document.getElementById('trQ1').click()")
            page.wait_for_selector("#trResult .tarot-card-inner", timeout=15000)
            page.wait_for_timeout(1400)
            normal = page.evaluate(
                """() => Array.from(document.querySelectorAll('#trResult .tarot-card-inner'))
                  .map(e => e.className)""")
            print(f"首次抽牌翻面类：{normal}")
            if not normal or not all("flipped" in x for x in normal):
                failures.append(f"首次抽牌未正常翻面：{normal}")

            # 冷启回本机镜像：JS 状态清空后直接从空态展开回看。这里把
            # manifest 拉取人为放慢，钉住真实跨天竞态：点击后不得先用
            # emoji/空图重画，必须等目录就绪再一次亮出真牌面。
            slow_manifest = """(mf) => {
              window.TAROT_MANIFEST = null;
              window._tarotMfP = null;
              window.__r111p = null;
              window._ensureTarotManifest = function () {
                if (window.TAROT_MANIFEST) return Promise.resolve(window.TAROT_MANIFEST);
                if (window.__r111p) return window.__r111p;
                window.__r111p = new Promise(function (resolve) {
                  setTimeout(function () {
                    window.TAROT_MANIFEST = mf;
                    resolve(mf);
                  }, 700);
                });
                return window.__r111p;
              };
            }"""
            page.reload(wait_until="domcontentloaded")
            page.wait_for_timeout(700)
            page.evaluate(slow_manifest, tarot_manifest)
            page.evaluate("() => showView('tarot')")
            page.wait_for_selector("#rvBtn-tarot:not([hidden])", timeout=10000)
            page.evaluate("() => document.getElementById('rvBtn-tarot').click()")
            page.wait_for_timeout(100)
            premature = page.evaluate(
                "() => !!document.querySelector('#trResult.is-replay .tarot-card-inner')")
            if premature:
                failures.append("manifest 未就绪时回看提前重画了牌面")
            page.wait_for_selector("#trResult.is-replay .tarot-card-inner", timeout=10000)
            page.wait_for_timeout(900)
            replay = page.evaluate(
                """() => Array.from(document.querySelectorAll('#trResult.is-replay .tarot-card-inner'))
                  .map(e => {
                    const img = e.querySelector('.tarot-card-front img');
                    return {
                      cls: e.className,
                      transition: getComputedStyle(e).transitionDuration,
                      src: img ? img.src : '',
                      complete: !!(img && img.complete && img.naturalWidth > 0),
                      name: (e.querySelector('.tname') || {}).textContent || ''
                    };
                  })""")
            print(f"冷启回看牌面：{replay}")
            if not replay:
                failures.append("冷启回看没有重建塔罗牌")
            else:
                for i, card in enumerate(replay):
                    if "flipped" not in card["cls"]:
                        failures.append(f"回看第{i+1}张未亮正面：{card}")
                    if card["transition"] not in ("0s", "0s, 0s"):
                        failures.append(f"回看第{i+1}张仍重演翻面动画：{card['transition']}")
                    if "/static/tarot/" not in card["src"] or not card["complete"]:
                        failures.append(f"回看第{i+1}张不是已加载真牌图：{card}")
                    if not card["name"]:
                        failures.append(f"回看第{i+1}张缺牌名")

            # 等 manifest 期间用户若已经重新抽牌（空态消失），迟到的回看
            # 不得覆盖新结果。这里移走 ph-empty 模拟新结果已经落地。
            page.reload(wait_until="domcontentloaded")
            page.wait_for_timeout(700)
            page.evaluate(slow_manifest, tarot_manifest)
            page.evaluate("() => showView('tarot')")
            page.wait_for_selector("#rvBtn-tarot:not([hidden])", timeout=10000)
            page.evaluate("() => document.getElementById('rvBtn-tarot').click()")
            page.wait_for_timeout(100)
            page.evaluate(
                "() => { const e = document.querySelector('#trResult .ph-empty'); if (e) e.remove(); }")
            page.wait_for_timeout(950)
            overwritten = page.evaluate(
                "() => !!document.querySelector('#trResult.is-replay')")
            print(f"迟到回看竞态保护：overwritten={overwritten}")
            if overwritten:
                failures.append("用户重新抽牌后，迟到的回看仍覆盖新结果")

            # 桌面聊天 FAB：统一小满熊、触控盒、aria 与开关语义。
            fab = page.evaluate(
                """() => {
                  const b = document.getElementById('recentToggle');
                  const img = b.querySelector('.recent-toggle-bear');
                  const rb = b.getBoundingClientRect();
                  const ri = img ? img.getBoundingClientRect() : {width:0,height:0};
                  const cs = img ? getComputedStyle(img) : {};
                  return {
                    visible: b.checkVisibility(), w: rb.width, h: rb.height,
                    iw: ri.width, ih: ri.height,
                    complete: !!(img && img.complete && img.naturalWidth > 0),
                    src: img ? img.getAttribute('src') : '',
                    animation: cs.animationName, duration: cs.animationDuration,
                    text: b.innerText.replace(/\\s+/g, ''),
                    aria: b.getAttribute('aria-label'), expanded: b.getAttribute('aria-expanded')
                  };
                }""")
            print(f"桌面小满入口：{fab}")
            if not fab["visible"] or fab["w"] < 51.5 or fab["h"] < 51.5:
                failures.append(f"桌面聊天 FAB 触控盒/可见性异常：{fab}")
            if fab["src"] != "/static/cream/xiaoman-mascot-wave.webp" or not fab["complete"]:
                failures.append(f"聊天入口未露出已加载的统一小满熊：{fab}")
            if "聊" not in fab["text"] or fab["aria"] != "打开小满聊天":
                failures.append(f"聊天入口文字/读屏语义异常：{fab}")
            if fab["animation"] != "xmMascotIdle" or fab["duration"] != "14s":
                failures.append(f"小满 mascot 微动效异常：{fab}")

            page.evaluate("() => document.getElementById('recentToggle').click()")
            page.wait_for_timeout(450)
            opened = page.evaluate(
                """() => ({
                  open: document.getElementById('recentSidebar').classList.contains('open'),
                  expanded: document.getElementById('recentToggle').getAttribute('aria-expanded'),
                  x: getComputedStyle(document.getElementById('recentToggle'), '::after').content
                })""")
            print(f"聊天开启态：{opened}")
            if not opened["open"] or opened["expanded"] != "true" or "✕" not in opened["x"]:
                failures.append(f"聊天 FAB 开启/关闭态语义异常：{opened}")
            ctx.close()

            # reduced-motion：微动效完全关闭。
            rctx = browser.new_context(
                viewport={"width": 1280, "height": 800}, service_workers="block",
                reduced_motion="reduce", timezone_id="Asia/Shanghai")
            rctx.add_init_script(seed)
            rp = rctx.new_page()
            rp.goto(f"http://127.0.0.1:{port}/", wait_until="load")
            rp.wait_for_selector("#recentToggle .recent-toggle-bear", timeout=10000)
            reduced = rp.evaluate(
                """() => {
                  const i = document.querySelector('#recentToggle .recent-toggle-bear');
                  const cs = getComputedStyle(i);
                  return {animation: cs.animationName, duration: cs.animationDuration};
                }""")
            print(f"reduced-motion：{reduced}")
            if reduced["animation"] != "none":
                failures.append(f"reduced-motion 下小熊仍动画：{reduced}")
            rctx.close()

            if errors:
                failures.append("浏览器未捕获异常：" + errors[0][:180])
            browser.close()
    finally:
        srv.terminate()
        try:
            srv.wait(timeout=10)
        except subprocess.TimeoutExpired:
            srv.kill()

    if failures:
        print("probe_round111_replay_mascot FAIL:")
        for f in failures:
            print(" -", f)
        return 1
    print("probe_round111_replay_mascot PASS: 回看正面/小满熊入口/reduced-motion 达标")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
