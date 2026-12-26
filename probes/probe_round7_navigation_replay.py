"""probe_round7_navigation_replay.py — 第七轮长页导航/原地回看回归闸。

用户可见口径：
  1. 塔罗/命盘等叶页空态能展开最近一次本机完整结果，不依赖云端台账。
  2. 回看态只留真分享与聊天入口，不把提交期闭包动作钮摆成死钮。
  3. 分账号 paipan_mirror_v1:<owner> 在忘掉/换主清扫时整族清除。
  4. 长叶页的条件回顶不常驻、不抢聊天 FAB，点击后能回到页顶。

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

PORT_CANDIDATES = list(range(8480, 8500))


def free_port(p: int) -> bool:
    with socket.socket() as s:
        return s.connect_ex(("127.0.0.1", p)) != 0


def main() -> int:
    try:
        from playwright.sync_api import sync_playwright
    except ImportError:
        print("probe_round7_navigation_replay SKIP-ENV: playwright 未安装")
        return 2
    port = next((p for p in PORT_CANDIDATES if free_port(p)), None)
    if port is None:
        print("probe_round7_navigation_replay SKIP-ENV: 无空闲端口")
        return 2

    env = dict(os.environ)
    env["PYTHONPATH"] = os.pathsep.join([ROOT, os.path.join(ROOT, "src")])
    env["PYTHONIOENCODING"] = "utf-8"
    env["BOOKS_LLM_DISABLE"] = "1"
    env["BOOKS_PAIPAN_HISTORY_DISABLE"] = "1"
    srv = subprocess.Popen(
        [sys.executable, "-m", "uvicorn", "web.app:app",
         "--host", "127.0.0.1", "--port", str(port),
         "--log-level", "warning"],
        cwd=ROOT, env=env, stdout=subprocess.DEVNULL,
        stderr=subprocess.STDOUT)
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
            print("probe_round7_navigation_replay SKIP-ENV: 服务未就绪")
            return 2

        with sync_playwright() as pw:
            browser = pw.chromium.launch()
            ctx = browser.new_context(viewport={"width": 390, "height": 844})
            page = ctx.new_page()
            errors: list[str] = []
            page.on("pageerror", lambda e: errors.append(str(e)))
            page.goto(f"http://127.0.0.1:{port}/", wait_until="load")
            page.evaluate("() => localStorage.setItem('xmguest','1')")
            page.reload(wait_until="load")
            page.wait_for_timeout(800)

            # 1) 先生成一张塔罗；生成后空态回看入口让位。
            page.evaluate("() => showView('tarot')")
            page.click("#trQ1")
            page.wait_for_function(
                "() => document.querySelector('#trResult') && "
                "document.querySelector('#trResult').textContent.length > 300",
                timeout=12000)
            post_draw = page.evaluate(
                """() => ({
                  btnHidden: document.querySelector('#rvBtn-tarot').hidden,
                  mirrorKeys: Object.keys(localStorage).filter(k =>
                    k.indexOf('paipan_mirror_v1') === 0)
                })""")
            print(f"生成后回看入口/镜像：{post_draw}")
            if not post_draw["btnHidden"]:
                failures.append("新结果生成后空态回看入口仍占位的")
            if not post_draw["mirrorKeys"]:
                failures.append("塔罗结果未写入本机镜像")

            # 2) 刷新后云端台账 disabled，空态仍能从本机 details 展开完整结果。
            page.reload(wait_until="load")
            page.wait_for_timeout(700)
            page.evaluate("() => showView('tarot')")
            page.wait_for_timeout(300)
            entry = page.evaluate(
                """() => {
                  const b = document.querySelector('#rvBtn-tarot');
                  return b ? {hidden: b.hidden, text: b.textContent,
                    h: b.getBoundingClientRect().height} : {missing: true};
                }""")
            print(f"刷新后回看入口：{entry}")
            if entry.get("missing") or entry.get("hidden"):
                failures.append(f"刷新后回看入口未出现：{entry}")
            elif entry["h"] < 43.5:
                failures.append(f"回看入口触控高度不足：{entry['h']}")
            else:
                page.click("#rvBtn-tarot")
                page.wait_for_selector("#trResult.is-replay", timeout=4000)
                replay = page.evaluate(
                    """() => {
                      const host = document.querySelector('#trResult');
                      const visible = (e) => !!e && !!(e.offsetWidth || e.offsetHeight ||
                        e.getClientRects().length);
                      return {
                        len: host.textContent.length,
                        meta: !!host.querySelector('.replay-meta'),
                        favVisible: [...host.querySelectorAll('.fav-btn')].filter(visible).length,
                        shareVisible: visible(host.querySelector('.replay-share')),
                        chatVisible: visible(host.querySelector('.chat-entry')),
                        remembered: !!sessionStorage.getItem('lastResult:tarot')
                      };
                    }""")
                print(f"回看结果态：{replay}")
                if replay["len"] < 300 or not replay["meta"]:
                    failures.append("回看结果没有完整展开")
                if replay["favVisible"]:
                    failures.append("回看态仍露出提交期死动作钮")
                if not replay["shareVisible"] or not replay["chatVisible"]:
                    failures.append("回看态真分享/聊天入口缺失")
                if not replay["remembered"]:
                    failures.append("回看没有恢复 LAST_RESULT 续聊上下文")

                # 真分享钮应能走到海报层；失败不静默。
                try:
                    page.click("#trResult .replay-share", timeout=2500)
                    page.wait_for_selector("#posterModal", timeout=8000)
                    page.evaluate(
                        "() => { if (window.closePosterModal) closePosterModal(); }")
                except Exception as e:
                    failures.append("回看真分享未打开海报层：" + str(e)[:100])

            # 3) details 被淘汰时只留 items，不亮打不开的死入口。
            page.evaluate(
                """() => {
                  const key = Object.keys(localStorage).find(k =>
                    k.indexOf('paipan_mirror_v1') === 0);
                  if (!key) return;
                  const m = JSON.parse(localStorage.getItem(key));
                  m.details = {};
                  localStorage.setItem(key, JSON.stringify(m));
                }""")
            page.reload(wait_until="load")
            page.wait_for_timeout(600)
            page.evaluate("() => showView('tarot')")
            page.wait_for_timeout(250)
            degraded_hidden = page.evaluate(
                "() => !document.querySelector('#rvBtn-tarot') || "
                "document.querySelector('#rvBtn-tarot').hidden")
            print(f"details 缺省降级：{degraded_hidden}")
            if not degraded_hidden:
                failures.append("details 缺失时仍展示打不开的死回看入口")

            # 4) 镜像键整族清理：旧全局键与任意 owner 后缀都不残留。
            page.evaluate(
                """() => {
                  localStorage.setItem('paipan_mirror_v1', '{}');
                  localStorage.setItem('paipan_mirror_v1:alice', '{}');
                  localStorage.setItem('paipan_mirror_del_v1', '{}');
                  localStorage.setItem('paipan_mirror_del_v1:alice', '{}');
                  _phMirrorClear();
                }""")
            leftovers = page.evaluate(
                "() => Object.keys(localStorage).filter(k => "
                "k.indexOf('paipan_mirror_v1') === 0 || "
                "k.indexOf('paipan_mirror_del_v1') === 0)")
            print(f"镜像整族清理残留：{leftovers}")
            if leftovers:
                failures.append("分账号镜像键未整族清除：" + json.dumps(leftovers))

            # 5) 条件回顶：长页初始/下滚不亮，反向滚动后亮；位置避开右下聊天 FAB。
            page.evaluate(
                """() => {
                  showView('tarot');
                  const v = document.querySelector('#view-tarot');
                  let s = document.querySelector('#r7Spacer');
                  if (!s) {
                    s = document.createElement('div');
                    s.id = 'r7Spacer';
                    s.style.height = '3900px';
                    v.appendChild(s);
                  }
                  window.scrollTo(0, 0);
                }""")
            page.wait_for_timeout(1300)
            initial_hidden = page.evaluate("() => document.querySelector('#backTop').hidden")
            page.evaluate("() => window.scrollTo(0, 2300)")
            page.wait_for_timeout(250)
            down_hidden = page.evaluate("() => document.querySelector('#backTop').hidden")
            for y in (2200, 2100):
                page.evaluate(f"() => window.scrollTo(0, {y})")
                page.wait_for_timeout(80)
            shown = page.evaluate(
                """() => {
                  const b = document.querySelector('#backTop');
                  const f = document.querySelector('#recentToggle');
                  const rb = b.getBoundingClientRect();
                  const rf = f.getBoundingClientRect();
                  const overlap = !(rb.right + 8 <= rf.left || rf.right + 8 <= rb.left ||
                    rb.bottom + 8 <= rf.top || rf.bottom + 8 <= rb.top);
                  return {hidden: b.hidden, w: rb.width, h: rb.height,
                    x: rb.x, fabX: rf.x, overlap};
                }""")
            print(f"回顶触发：initial={initial_hidden} down={down_hidden} shown={shown}")
            if not initial_hidden or not down_hidden:
                failures.append("回顶钮在长页初始或下滚阶段提前出现")
            if shown["hidden"]:
                failures.append("长页反向滚动后回顶钮未出现")
            else:
                if shown["w"] < 43.5 or shown["h"] < 43.5:
                    failures.append(f"回顶钮触控盒不足：{shown['w']}×{shown['h']}")
                if shown["overlap"]:
                    failures.append("回顶钮与聊天 FAB 相交或过近")
                page.click("#backTop")
                page.wait_for_function("() => window.scrollY <= 5", timeout=5000)
                after_click = page.evaluate(
                    "() => ({y: window.scrollY, hidden: document.querySelector('#backTop').hidden})")
                print(f"回顶点击后：{after_click}")
                if not after_click["hidden"]:
                    failures.append("点击回顶后按钮未隐藏")

            # 6) 首页与短页永不出现。
            page.evaluate("() => showView('home')")
            page.wait_for_timeout(250)
            home_hidden = page.evaluate("() => document.querySelector('#backTop').hidden")
            if not home_hidden:
                failures.append("首页出现回顶钮")

            if errors:
                failures.append("浏览器未捕获异常：" + errors[0][:180])
            ctx.close()
            browser.close()
    finally:
        srv.terminate()
        try:
            srv.wait(timeout=10)
        except subprocess.TimeoutExpired:
            srv.kill()

    if failures:
        print("probe_round7_navigation_replay FAIL:")
        for f in failures:
            print(" -", f)
        return 1
    print("probe_round7_navigation_replay PASS: 原地回看、隐私清键与条件回顶达标")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
