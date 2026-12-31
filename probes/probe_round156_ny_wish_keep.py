"""probe_round156_ny_wish_keep.py — 跨年愿望防静默丢失浏览器回归闸。

核心承诺：
1. 「先放这儿」只暂存，不删除用户写下的跨年愿望。
2. 瓶子已有愿望时，「收进许愿瓶」不能假装成功、覆盖旧愿望或吞掉新愿望。
3. 390/320px、深浅主题下启封卡不横向溢出。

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


def main() -> int:
    try:
        from playwright.sync_api import sync_playwright
    except ImportError:
        print("probe_round156_ny_wish_keep SKIP-ENV: playwright 未安装")
        return 2
    port = next((p for p in range(9560, 9576) if free_port(p)), None)
    if port is None:
        print("probe_round156_ny_wish_keep SKIP-ENV: 无空闲端口")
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
            print("probe_round156_ny_wish_keep SKIP-ENV: 服务未就绪")
            return 2

        seed = (
            "localStorage.setItem('xmguest','1');"
            "localStorage.setItem('welcomed','1');"
            "localStorage.setItem('me',JSON.stringify({y:1990,m:5,d:15,h:10,g:'f'}));"
            "(function(){var d=new Date(),iso=d.getFullYear()+'-'+String(d.getMonth()+1).padStart(2,'0')+'-'+String(d.getDate()).padStart(2,'0');"
            "localStorage.setItem('dailyRevealed:'+iso,'1');})();"
        )
        script = """() => {
          const out = {};
          renderCheckin(todayIso());
          const det = document.querySelector('#dailyCheckin .ck-wish');
          if (det) det.open = true;
          out.host = !!document.getElementById('wishBottleBody');
          const y = new Date().getFullYear();
          localStorage.setItem('wishbottle', JSON.stringify({
            ny:{t:'明年想考上研究生，复试也顺利',c:'跨年',ts:1,year:y,opened:0}}));
          _renderWishBottle();
          out.reveal = (document.querySelector('.ck-wish-ny')||{textContent:''})
            .textContent.includes('明年想考上研究生');
          out.keepBtn = (document.querySelector('[data-wish="nyKeep"]')||{})
            .textContent === '先放这儿';
          const btn = document.querySelector('[data-wish="nyKeep"]');
          if (btn) btn.click();
          let w = JSON.parse(localStorage.getItem('wishbottle') || 'null');
          out.keepNy = !!(w && w.ny && w.ny.t.includes('明年想考上'));
          out.keepOpened = !!(w && w.ny && w.ny.opened);
          const card1 = document.querySelector('.ck-wish-ny');
          out.keepCard = !!(card1 && card1.textContent.includes('明年想考上'));
          out.keepNoSnooze = !document.querySelector('[data-wish="nyKeep"]');
          out.keepActionable = !!document.querySelector('[data-wish="nyBottle"]');
          out.keepSummary = _wishSummary().indexOf('跨年愿望已启封') >= 0;
          out.keepSummaryDom = ((document.querySelector('#dailyCheckin .ck-wish summary')||{}).textContent||'').indexOf('跨年愿望已启封') >= 0;
          const bottleBtn = document.querySelector('[data-wish="nyBottle"]');
          if (bottleBtn) bottleBtn.click();
          w = JSON.parse(localStorage.getItem('wishbottle') || 'null');
          out.emptyMigration = !!(w && !w.ny && w.t && w.t.includes('明年想考上'));
          out.migrationSummaryDom = ((document.querySelector('#dailyCheckin .ck-wish summary')||{}).textContent||'').indexOf('等你启封') < 0;

          window.__r156toasts = [];
          const oldToast = window.showToast;
          window.showToast = function (msg, kind) {
            window.__r156toasts.push(String(msg || '') + '|' + String(kind || ''));
            return oldToast.apply(this, arguments);
          };
          localStorage.setItem('wishbottle', JSON.stringify({
            t:'原本的愿望',c:'学业',ts:2,
            ny:{t:'明年想考上研究生，复试也顺利',c:'跨年',ts:1,year:y,opened:0}}));
          _renderWishBottle();
          const occBtn = document.querySelector('[data-wish="nyBottle"]');
          if (occBtn) occBtn.click();
          w = JSON.parse(localStorage.getItem('wishbottle') || 'null');
          out.occupyMain = !!(w && w.t === '原本的愿望');
          out.occupyNy = !!(w && w.ny && w.ny.t.includes('明年想考上'));
          out.occupyOpened = !!(w && w.ny && w.ny.opened);
          const card2 = document.querySelector('.ck-wish-ny');
          out.occupyCard = !!(card2 && card2.textContent.includes('明年想考上'));
          out.occupySummary = _wishSummary().indexOf('跨年愿望已启封') >= 0;
          out.occupySummaryDom = ((document.querySelector('#dailyCheckin .ck-wish summary')||{}).textContent||'').indexOf('跨年愿望已启封') >= 0;
          out.occupyToast = (window.__r156toasts || []).some(x =>
            x.indexOf('这条先留在这里') >= 0 && x.indexOf('|warn') >= 0);
          /* 真正的出路：旧愿望成真后瓶子空出来，庆祝卡不能盖住跨年愿；
           * 再点收瓶应能完成迁移。 */
          const doneBtn = document.querySelector('[data-wish="done"]');
          if (doneBtn) doneBtn.click();
          const card3 = document.querySelector('.ck-wish-ny');
          out.doneKeepsNyCard = !!(card3 && card3.textContent.includes('明年想考上'));
          w = JSON.parse(localStorage.getItem('wishbottle') || 'null');
          out.doneNyStorage = !!(w && !w.t && w.ny && w.ny.t.includes('明年想考上'));
          const againBtn = document.querySelector('[data-wish="nyBottle"]');
          if (againBtn) againBtn.click();
          w = JSON.parse(localStorage.getItem('wishbottle') || 'null');
          out.recollectAfterDone = !!(w && !w.ny && w.t && w.t.includes('明年想考上'));
          out.noX = document.documentElement.scrollWidth <= window.innerWidth + 1;
          out.cardNoX = !card2 || card2.scrollWidth <= card2.clientWidth + 1;
          return out;
        }"""
        with sync_playwright() as pw:
            browser = pw.chromium.launch()
            for label, width, height, dark in [
                ("390-light", 390, 844, False),
                ("320-dark", 320, 568, True),
            ]:
                ctx = browser.new_context(
                    viewport={"width": width, "height": height},
                    service_workers="block", timezone_id="Asia/Shanghai",
                    color_scheme="dark" if dark else "light")
                ctx.add_init_script(seed)
                page = ctx.new_page()
                errors: list[str] = []
                page.on("pageerror", lambda e: errors.append(str(e)))
                page.goto(f"http://127.0.0.1:{port}/", wait_until="load")
                page.wait_for_selector("#dailyCheckin", state="attached", timeout=10000)
                page.wait_for_timeout(500)
                got = page.evaluate(script)
                print(label, got)
                required = [
                    "host", "reveal", "keepBtn", "keepNy", "keepOpened",
                    "keepCard", "keepNoSnooze", "keepActionable", "keepSummary",
                    "keepSummaryDom", "emptyMigration", "migrationSummaryDom",
                    "occupyMain", "occupyNy", "occupyOpened", "occupyCard",
                    "occupySummary", "occupySummaryDom", "doneKeepsNyCard",
                    "doneNyStorage", "recollectAfterDone",
                    "occupyToast", "noX", "cardNoX",
                ]
                missing = [k for k in required if got.get(k) is not True]
                if missing:
                    failures.append(f"{label} 缺项 {missing}: {got}")
                if errors:
                    failures.append(label + " 浏览器异常：" + errors[0][:180])
                ctx.close()
            browser.close()
    finally:
        srv.terminate()
        try:
            srv.wait(timeout=5)
        except subprocess.TimeoutExpired:
            srv.kill()
    if failures:
        print("probe_round156_ny_wish_keep FAIL")
        for f in failures:
            print("-", f)
        return 1
    print("probe_round156_ny_wish_keep PASS: 暂存不丢愿/占瓶不吞愿/深浅窄屏无溢出")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
