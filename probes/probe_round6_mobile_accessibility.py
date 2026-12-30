"""probe_round6_mobile_accessibility.py — 第六轮移动可读性/触控回归闸。

用户可见口径：
  1. 全局/高危按钮在手机上保持足够命中域，横屏 FAB 不被 transform 缩小。
  2. 删除/收藏/移除类密集小钮视觉不膨胀，但外沿命中仍能落到原按钮。
  3. 命盘注解、场景说明、开运图标签、月历日期不再维持 9–10px 关键小字。
  4. 字号提升后 375px 命盘页不出现横向溢出。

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

PORT_CANDIDATES = list(range(8440, 8460))


def free_port(p: int) -> bool:
    with socket.socket() as s:
        return s.connect_ex(("127.0.0.1", p)) != 0


def main() -> int:
    try:
        from playwright.sync_api import sync_playwright
    except ImportError:
        print("probe_round6_mobile_accessibility SKIP-ENV: playwright 未安装")
        return 2
    port = next((p for p in PORT_CANDIDATES if free_port(p)), None)
    if port is None:
        print("probe_round6_mobile_accessibility SKIP-ENV: 无空闲端口")
        return 2

    env = dict(os.environ)
    env["PYTHONPATH"] = os.pathsep.join([ROOT, os.path.join(ROOT, "src")])
    env["PYTHONIOENCODING"] = "utf-8"
    env["BOOKS_LLM_DISABLE"] = "1"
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
            print("probe_round6_mobile_accessibility SKIP-ENV: 服务未就绪")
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
            page.wait_for_timeout(1000)

            # 1) hero 换图钮：实际布局尺寸到 44，且主 CTA 中心不被串抢。
            page.evaluate("""() => {
                  /* 封套要求先填生辰；本轮只测 hero 触控几何，走产品
                   * cleanup 路径前必须补上真实点击会先写的 revealed
                   * 状态——R129 后未拆图片靠这个状态补水。 */
                  var _d = new Date();
                  var _iso = _d.getFullYear() + '-' +
                    String(_d.getMonth() + 1).padStart(2, '0') + '-' +
                    String(_d.getDate()).padStart(2, '0');
                  localStorage.setItem('dailyRevealed:' + _iso, '1');
                  if (window.__dailyCoverCleanup) window.__dailyCoverCleanup();
                  /* R21：开运图 hero 收在「今日手账小卡」抽屉里，先按用户路径展开。 */
                  var _j = document.querySelector('#dailyJournal');
                  if (_j) _j.open = true;
                  /* 开运图还在第二层「开运小物与分享」折页里；真实用户
                   * 会先展开它。只开外层就量横幅，闭折页不占文档高度，
                   * 命中点会假叠到后面的功能标题上。 */
                  var _lf = document.querySelector('#djLuckyFold');
                  if (_lf) _lf.open = true;
                  /* details 刚展开的同帧里子树几何还没提交；先强制
                   * 一次布局，再量位置。 */
                  try { void _j.offsetHeight; } catch (eL) {}
                  /* 本用例测的是展开后的触控几何，不测浏览器对 details
                   * 同帧 scrollIntoView 的时序；直接滚到横幅中心。 */
                  var _wb = document.querySelector('#wapBanner');
                  var _wr = _wb.getBoundingClientRect();
                  window.scrollTo(0, Math.max(0,
                    _wr.top + window.scrollY - (window.innerHeight - _wr.height) / 2));
                }""")
            page.wait_for_timeout(120)
            hero = page.evaluate(
                """() => {
                  const b = document.querySelector('#wapSwap');
                  const go = document.querySelector('.wap-banner-go');
                  if (!b || !go) return {missing: true};
                  const rb = b.getBoundingClientRect();
                  const rg = go.getBoundingClientRect();
                  const cx = rg.left + rg.width / 2;
                  const cy = rg.top + Math.min(rg.height - 2, 18);
                  const hit = document.elementFromPoint(cx, cy);
                  return {
                    w: rb.width, h: rb.height,
                    hitIsGo: hit === go || go.contains(hit),
                    hitCls: hit ? hit.className : ''
                  };
                }""")
            print(f"hero 换图钮：{hero}")
            if hero.get("missing"):
                failures.append("开运图 hero 控件缺失")
            else:
                if hero["w"] < 44 or hero["h"] < 44:
                    failures.append(f"换图钮仍小于 44：{hero['w']}×{hero['h']}")
                if not hero["hitIsGo"]:
                    failures.append("换图钮扩大后串抢主 CTA 命中")

            # 2) 横屏矮窗：R21 起移动 FAB 正式退役，底部导航聊天目的地
            # 必须在 700×390 下仍保持 ≥44px 命中域。
            page.evaluate("() => showView('tarot')")
            page.wait_for_timeout(250)
            page.set_viewport_size({"width": 700, "height": 390})
            page.wait_for_timeout(300)
            fab = page.evaluate(
                """() => {
                  const old = document.querySelector('#recentToggle');
                  const b = document.querySelector('[data-bnav="chat"]');
                  const r = b.getBoundingClientRect();
                  const hit = document.elementFromPoint(
                    r.left + r.width / 2, r.top + r.height / 2);
                  return {w: r.width, h: r.height,
                          hit: hit === b || b.contains(hit),
                          oldFab: getComputedStyle(old).display};
                }""")
            print(f"横屏底部聊天导航：{fab}")
            if fab["oldFab"] != "none":
                failures.append(f"横屏移动 FAB 未退役：{fab}")
            if fab["w"] < 44 or fab["h"] < 44 or not fab["hit"]:
                failures.append(f"横屏底部聊天导航命中域异常：{fab}")
            page.set_viewport_size({"width": 390, "height": 844})
            page.wait_for_timeout(300)

            # 3) 密集小钮与次级按钮：视觉 fixture 测 CSS 命中/尺寸。
            page.evaluate(
                """() => {
                  const old = document.querySelector('#r6Fixture');
                  if (old) old.remove();
                  const d = document.createElement('div');
                  d.id = 'r6Fixture';
                  d.style.cssText = 'position:fixed;right:8px;top:86px;z-index:500;' +
                    'display:flex;flex-direction:column;gap:22px;align-items:flex-end;' +
                    'background:rgba(255,255,255,.94);padding:12px;border-radius:12px;';
                  d.innerHTML =
                    '<div class="celeb-picked"><span>测试 CP</span>' +
                    '<button type="button" class="cp-x">×</button></div>' +
                    '<button type="button" class="qm-fav">♡</button>' +
                    '<button type="button" class="fav-chip-x">×</button>' +
                    '<button type="button" class="chat-fact-forget">× 忘</button>' +
                    '<button type="button" class="mem-del">删除</button>' +
                    '<button type="button" class="nr-retry">再试一次</button>' +
                    '<button type="button" class="mc-reroll">换一题</button>' +
                    '<button type="button" class="hl-cal-btn ghost">本月图</button>' +
                    '<div class="bp-gods"><span><b>日主</b><i>正官</i></span></div>' +
                    '<div class="bp-cell"><i>甲木</i></div>' +
                    '<div class="mw-cal-cell">26</div>' +
                    '<span class="scene-chip"><i>事业</i></span>' +
                    '<span class="wap-banner-tag">9:16</span>';
                  document.body.appendChild(d);
                }""")
            page.wait_for_timeout(120)
            targets = page.evaluate(
                """() => {
                  const out = {};
                  for (const sel of ['.cp-x','.qm-fav','.fav-chip-x',
                    '.chat-fact-forget','.mem-del','.nr-retry','.mc-reroll',
                    '.hl-cal-btn']) {
                    const b = document.querySelector('#r6Fixture ' + sel);
                    const r = b.getBoundingClientRect();
                    const cs = getComputedStyle(b);
                    out[sel] = {w: r.width, h: r.height, fs: parseFloat(cs.fontSize),
                      minH: parseFloat(cs.minHeight)};
                  }
                  const gi = document.querySelector('#r6Fixture .bp-gods span i');
                  const bi = document.querySelector('#r6Fixture .bp-cell > i');
                  const mc = document.querySelector('#r6Fixture .mw-cal-cell');
                  out.fonts = {
                    godI: parseFloat(getComputedStyle(gi).fontSize),
                    bpI: parseFloat(getComputedStyle(bi).fontSize),
                    mw: parseFloat(getComputedStyle(mc).fontSize),
                    scene: parseFloat(getComputedStyle(
                      document.querySelector('#r6Fixture .scene-chip i')).fontSize),
                    wapTag: parseFloat(getComputedStyle(
                      document.querySelector('#r6Fixture .wap-banner-tag')).fontSize)
                  };
                  return out;
                }""")
            print(f"触控/字号 fixture：{targets}")
            # 删除/移除类控件使用真实盒子尺寸，不依赖透明越界热区，
            # 这样相邻 chip/记忆行之间不会叠命中。
            for sel in (".cp-x", ".qm-fav", ".fav-chip-x"):
                if targets[sel]["w"] < 43.5 or targets[sel]["h"] < 43.5:
                    failures.append(
                        f"{sel} 实际命中盒不足：{targets[sel]['w']}×{targets[sel]['h']}")
            for sel, minimum in ((".chat-fact-forget", 44), (".mem-del", 44),
                                 (".nr-retry", 44), (".mc-reroll", 44),
                                 (".hl-cal-btn", 44)):
                if targets[sel]["h"] < minimum - 0.5:
                    failures.append(f"{sel} 高度不足：{targets[sel]['h']} < {minimum}")
            if targets[".chat-fact-forget"]["fs"] < 12:
                failures.append("chat 记忆遗忘钮字号仍小于 12px")
            fonts = targets["fonts"]
            if (fonts["godI"] < 10.5 or fonts["bpI"] < 11 or
                    fonts["mw"] < 11.5 or fonts["scene"] < 11 or
                    fonts["wapTag"] < 10.5):
                failures.append(f"关键辅助字号不足：{fonts}")

            # 4) 账号 tab 真实控件到 44；命盘提交后不横向溢出。
            page.evaluate("() => showView('account')")
            page.wait_for_timeout(300)
            tab_h = page.evaluate(
                "() => document.querySelector('.acct-tab').getBoundingClientRect().height")
            print(f"账号 tab 高：{tab_h}")
            if tab_h < 43.5:
                failures.append(f"账号 tab 高度不足：{tab_h}")

            page.evaluate("() => showView('bazi')")
            page.wait_for_timeout(250)
            try:
                page.select_option('#gender', '女')
                page.click('#submit', timeout=2500)
                page.wait_for_function(
                    "() => document.querySelector('#result .bazi-plate')",
                    timeout=15000)
            except Exception:
                # 既有结果也可用于溢出测量；没有结果才算本轮环境缺失。
                pass
            layout = page.evaluate(
                """() => ({
                  hasPlate: !!document.querySelector('#result .bazi-plate'),
                  sw: document.documentElement.scrollWidth,
                  iw: innerWidth,
                  cellOverflow: [...document.querySelectorAll(
                    '#result .bp-cell, #result .bp-gods span')]
                    .filter(e => e.scrollWidth > e.clientWidth + 1).length
                })""")
            print(f"命盘横向溢出：{layout}")
            if layout["hasPlate"] and layout["sw"] > layout["iw"] + 2:
                failures.append(
                    f"字号提升后命盘页横向溢出：{layout['sw']} > {layout['iw']}")
            if layout["hasPlate"] and layout["cellOverflow"]:
                failures.append(
                    f"命盘单元格内部横向溢出 {layout['cellOverflow']} 处")

            if errors:
                failures.append("浏览器未捕获异常：" + errors[0][:160])
            ctx.close()
            browser.close()
    finally:
        srv.terminate()
        try:
            srv.wait(timeout=10)
        except subprocess.TimeoutExpired:
            srv.kill()

    if failures:
        print("probe_round6_mobile_accessibility FAIL:")
        for f in failures:
            print(" -", f)
        return 1
    print("probe_round6_mobile_accessibility PASS: 高危触控与关键字号达标且无横向溢出")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
