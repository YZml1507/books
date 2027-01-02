"""probe_round158_first_star_promise.py — 首次打卡第一星目标前置回归闸。

核心承诺：
1. 零记录用户在第一次点击前，就能在原操作提示行看到“挑一张，攒下第一颗小星星”，且不增加问句/提示行高度。
2. 这只是真实目标预告，不送假星星；点击后仍切换为 Round157 的第 1 星进度。
3. 已有打卡记录的用户不得再看到零记录提示。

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
try:
    sys.stdout.reconfigure(encoding="utf-8")
except Exception:
    pass


def free_port(p: int) -> bool:
    with socket.socket() as s:
        return s.connect_ex(("127.0.0.1", p)) != 0


SEED_BASE = (
    "localStorage.setItem('xmguest','1');"
    "localStorage.setItem('welcomed','1');"
    "localStorage.setItem('me',JSON.stringify({y:1990,m:5,d:15,h:10,g:'f'}));"
    "(function(){var d=new Date(),iso=d.getFullYear()+'-'+String(d.getMonth()+1).padStart(2,'0')+'-'+String(d.getDate()).padStart(2,'0');"
    "localStorage.setItem('dailyRevealed:'+iso,'1');})();"
)
SEED_ONE_PRIOR = (
    "(function(){var x=new Date();x.setDate(x.getDate()-1);"
    "var k=x.getFullYear()+'-'+String(x.getMonth()+1).padStart(2,'0')+'-'+String(x.getDate()).padStart(2,'0');"
    "localStorage.setItem('checkin:'+k,'顺顺签');})();"
)

STATE_SCRIPT = """async (doClick) => {
  renderCheckin(todayIso());
  const beforeMeta = (document.querySelector('#dailyCheckin .checkin-meta') || {}).textContent || '';
  const hintEl = document.querySelector('#dailyCheckin .ck-hint');
  const hint = (hintEl || {}).textContent || '';
  const hintHeightBefore = hintEl ? hintEl.getBoundingClientRect().height : 0;
  const q = document.querySelector('#checkinQ');
  const qHeightBefore = q ? q.getBoundingClientRect().height : 0;
  let afterMeta = '';
  if (doClick) {
    const btn = document.querySelector('#dailyCheckin .checkin-opt.ck-back') ||
      document.querySelector('#dailyCheckin .checkin-opt');
    if (btn) btn.click();
    await new Promise(r => setTimeout(r, 350));
    afterMeta = (document.querySelector('#dailyCheckin .checkin-meta') || {}).textContent || '';
  }
  const txt = (document.querySelector('#dailyCheckin') || {}).innerText || '';
  return {
    beforeMeta: beforeMeta,
    hint: hint,
    hintHeight: hintHeightBefore,
    qHeight: qHeightBefore,
    afterMeta: afterMeta,
    firstPromise: hint.includes('挑一张，攒下第一颗小星星'),
    noEarlyReward: !txt.includes('小满寄语：'),
    noFakeProgress: !beforeMeta.includes('已攒 1 颗'),
    afterProgress: afterMeta.includes('已攒 1 颗') &&
      afterMeta.includes('再攒 6 颗解锁「小满寄语」'),
    promiseGoneAfter: !afterMeta.includes('挑一张'),
    returningProgress: beforeMeta.includes('已攒 1 颗') &&
      beforeMeta.includes('再攒 6 颗解锁「小满寄语」'),
    noFirstPromise: !hint.includes('挑一张，攒下第一颗小星星'),
    compactQuestion: qHeightBefore > 0 && qHeightBefore <= 24,
    compactHint: hintHeightBefore > 0 && hintHeightBefore <= 21,
    noX: document.documentElement.scrollWidth <= window.innerWidth + 1
  };
}"""


def main() -> int:
    try:
        from playwright.sync_api import sync_playwright
    except ImportError:
        print("probe_round158_first_star_promise SKIP-ENV: playwright 未安装")
        return 2
    port = next((p for p in range(9596, 9612) if free_port(p)), None)
    if port is None:
        print("probe_round158_first_star_promise SKIP-ENV: 无空闲端口")
        return 2
    env = dict(os.environ)
    env["PYTHONPATH"] = os.pathsep.join([ROOT, os.path.join(ROOT, "src")])
    env["BOOKS_LLM_DISABLE"] = "1"
    env["BOOKS_PAIPAN_HISTORY_DISABLE"] = "1"
    srv = subprocess.Popen(
        [sys.executable, "-m", "uvicorn", "web.app:app", "--host", "127.0.0.1",
         "--port", str(port), "--log-level", "warning"],
        cwd=ROOT, env=env, stdout=subprocess.DEVNULL, stderr=subprocess.STDOUT)
    failures: list[str] = []
    try:
        deadline = time.time() + 30
        while time.time() < deadline:
            try:
                c = http.client.HTTPConnection("127.0.0.1", port, timeout=2)
                c.request("GET", "/api/health")
                if c.getresponse().status == 200:
                    break
            except Exception:
                time.sleep(0.3)
        else:
            print("probe_round158_first_star_promise SKIP-ENV: 服务未就绪")
            return 2

        with sync_playwright() as pw:
            browser = pw.chromium.launch()
            try:
                for label, width, height, dark in [
                    ("390-light", 390, 844, False),
                    ("320-dark", 320, 568, True),
                ]:
                    def new_page(extra=""):
                        ctx = browser.new_context(
                            viewport={"width": width, "height": height},
                            service_workers="block", timezone_id="Asia/Shanghai",
                            color_scheme="dark" if dark else "light")
                        ctx.add_init_script(SEED_BASE + extra)
                        page = ctx.new_page()
                        errors: list[str] = []
                        page.on("pageerror", lambda e: errors.append(str(e)))
                        page.goto(f"http://127.0.0.1:{port}/", wait_until="load")
                        page.wait_for_selector("#dailyCheckin", state="attached", timeout=10000)
                        page.wait_for_timeout(300)
                        return ctx, page, errors

                    # 零记录：点击前看到第一星目标；点击后切换为真实第 1 星进度。
                    ctx, page, errors = new_page()
                    got = page.evaluate(STATE_SCRIPT, True)
                    print(label + " zero-first-click", got)
                    for key in ("firstPromise", "noEarlyReward", "noFakeProgress",
                                "afterProgress", "promiseGoneAfter",
                                "compactQuestion", "compactHint", "noX"):
                        if got.get(key) is not True:
                            failures.append(f"{label} 零记录第一星 {key}: {got}")
                    if errors:
                        failures.append(label + " zero 浏览器异常：" + errors[0][:180])
                    ctx.close()

                    # 已有一张历史签：仍按 Round157 进度表达，不再用零记录提示。
                    ctx, page, errors = new_page(SEED_ONE_PRIOR)
                    got = page.evaluate(STATE_SCRIPT, False)
                    print(label + " returning-before-click", got)
                    for key in ("returningProgress", "noFirstPromise", "noX"):
                        if got.get(key) is not True:
                            failures.append(f"{label} 老用户进度 {key}: {got}")
                    if errors:
                        failures.append(label + " returning 浏览器异常：" + errors[0][:180])
                    ctx.close()
            finally:
                browser.close()
    finally:
        srv.terminate()
        try:
            srv.wait(timeout=5)
        except subprocess.TimeoutExpired:
            srv.kill()

    if failures:
        print("probe_round158_first_star_promise FAIL")
        for f in failures:
            print("-", f)
        return 1
    print("probe_round158_first_star_promise PASS: 首次行动前可见真实第一星目标")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
