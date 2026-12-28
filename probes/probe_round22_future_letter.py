"""probe_round22_future_letter.py — 第二十二轮未来信排版/动效回归闸。

用户可见口径：
  1. 「写给未来的自己」hover 只给同组安静底色，不位移、不放大、不冒粉影。
  2. 写信弹层有正文内边距与独立滚动区，关闭钮恢复 44×44 正圆。
  3. 到日信仍在首层高优出现；已收历史信收进手账抽屉靠近写信入口。
  4. × 按钮达到 44×44；救援链/在途计数有分隔；Esc 后焦点归还入口。

退出码：0 全绿；1 有回归；2 环境不可用。
"""
from __future__ import annotations

import datetime as dt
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


def free_port(p: int) -> bool:
    with socket.socket() as s:
        return s.connect_ex(("127.0.0.1", p)) != 0


def seed_letters(today: str) -> str:
    letters = [
        {"id": "fl-due", "text": "亲爱的未来的我：\n那时候担心的事，后来慢慢有了答案。",
         "deliver": today, "created": "2026-11-01", "opened": False},
        {"id": "fl-pend", "text": "给三个月后的自己，要记得慢一点。",
         "deliver": "2027-03-01", "created": "2026-12-01", "opened": False},
        {"id": "fl-done", "text": "已经收到的一封信。",
         "deliver": "2026-12-01", "created": "2026-10-01", "opened": True},
    ]
    return json.dumps(json.dumps(letters, ensure_ascii=False, separators=(",", ":")), ensure_ascii=False)


def add_seeds(ctx, today: str) -> None:
    ctx.add_init_script(
        "localStorage.setItem('xmguest','1');"
        "localStorage.setItem('me',JSON.stringify({y:1998,m:5,d:21,h:10,g:'女',n:'阿雪'}));"
        "localStorage.setItem('futureLetters'," + seed_letters(today) + ");"
        "localStorage.setItem('futureLetters:corrupt','junk')")


def unwrap(page) -> None:
    if page.locator(".daily-cover").count():
        page.locator(".daily-cover").click()
        page.wait_for_timeout(1000)
    page.locator("#dailyJournal > summary").click()
    page.wait_for_timeout(120)
    page.locator(".ck-journal > summary").click()
    page.wait_for_timeout(160)
    page.evaluate("document.querySelector('.ck-fl')?.scrollIntoView({block:'center'})")


def main() -> int:
    try:
        from playwright.sync_api import sync_playwright
    except ImportError:
        print("probe_round22_future_letter SKIP-ENV: playwright 未安装")
        return 2
    app_port = next((p for p in range(8700, 8720) if free_port(p)), None)
    if app_port is None:
        print("probe_round22_future_letter SKIP-ENV: 无空闲端口")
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
            print("probe_round22_future_letter SKIP-ENV: 服务未就绪")
            return 2

        base = f"http://127.0.0.1:{app_port}"
        today = dt.date.today().isoformat()
        with sync_playwright() as pw:
            browser = pw.chromium.launch()
            for label, vp in (("desktop", {"width": 1280, "height": 800}),
                              ("mobile", {"width": 390, "height": 667})):
                ctx = browser.new_context(viewport=vp)
                add_seeds(ctx, today)
                page = ctx.new_page()
                errors: list[str] = []
                page.on("pageerror", lambda e: errors.append(str(e)))
                page.goto(base + "/", wait_until="networkidle")
                page.wait_for_timeout(800)
                unwrap(page)

                before = page.evaluate("""() => {
                  const e=document.querySelector('.ck-fl-sum'), r=e.getBoundingClientRect().toJSON();
                  const c=getComputedStyle(e);
                  return {r,c:{color:c.color,transform:c.transform,shadow:c.boxShadow}};
                }""")
                page.hover(".ck-fl-sum")
                page.wait_for_timeout(120)
                after = page.evaluate("""() => {
                  const e=document.querySelector('.ck-fl-sum'), r=e.getBoundingClientRect().toJSON();
                  const c=getComputedStyle(e);
                  return {r,c:{color:c.color,transform:c.transform,shadow:c.boxShadow}};
                }""")
                drift = max(
                    abs(after["r"]["x"] - before["r"]["x"]),
                    abs(after["r"]["y"] - before["r"]["y"]),
                    abs(after["r"]["width"] - before["r"]["width"]),
                    abs(after["r"]["height"] - before["r"]["height"]))
                print(label, "hover", {"before": before, "after": after, "drift": drift})
                if drift >= 0.5 or after["c"]["transform"] != "none" or after["c"]["shadow"] != "none":
                    failures.append(f"{label} 未来信入口 hover 仍跳动/放大/粉影：{before} → {after}")

                layout = page.evaluate("""() => {
                  const q=s=>document.querySelector(s), qa=s=>[...document.querySelectorAll(s)];
                  const rc=e=>e?.getBoundingClientRect().toJSON();
                  const done=document.querySelector('.fl-done'); if(done) done.open=true;
                  return {
                    due:qa('.fl-letter').length,
                    doneInJournal:!!q('.ck-journal .fl-done'),
                    doneTopLevel:!!q('.daily-checkin > .fl-done'),
                    pendText:q('.fl-pend')?.textContent || '',
                    sep:!!q('.fl-pend-sep'),
                    open:rc(q('.fl-open')), del:rc(q('.fl-del')),
                    openMargin:q('.fl-open') ? getComputedStyle(q('.fl-open')).marginTop : '',
                    delMargin:q('.fl-del') ? getComputedStyle(q('.fl-del')).marginTop : '',
                    scrollW:document.documentElement.scrollWidth,
                    innerW:window.innerWidth
                  };
                }""")
                print(label, "layout", layout)
                if layout["due"] != 1 or not layout["doneInJournal"] or layout["doneTopLevel"]:
                    failures.append(f"{label} 到日/已收信层级不对：{layout}")
                if not layout["sep"] or "找回·1 封" not in layout["pendText"]:
                    failures.append(f"{label} 救援链与在途计数仍无分隔：{layout}")
                for key in ("open", "del"):
                    r = layout[key]
                    if not r or r["width"] < 40 or r["height"] < 40:
                        failures.append(f"{label} 信卡 {key} 命中盒过小：{r}")
                if layout["openMargin"] != "0px" or layout["delMargin"] != "0px":
                    failures.append(f"{label} 信卡 × 仍继承顶距：{layout}")
                if label == "mobile" and layout["scrollW"] > layout["innerW"]:
                    failures.append(f"mobile 未来信区造成横向溢出：{layout}")

                # 键盘打开：Esc 后焦点必须回到入口。
                page.locator(".ck-fl-sum").focus()
                page.keyboard.press("Enter")
                page.wait_for_timeout(350)
                modal = page.evaluate("""() => {
                  const q=s=>document.querySelector(s), rc=s=>q(s)?.getBoundingClientRect().toJSON();
                  return {
                    modal:rc('.fl-modal'), body:rc('.fl-modal-body'), ta:rc('#flText'),
                    send:rc('#flSend'), close:rc('#flClose'), head:rc('.poster-modal-head'),
                    note:rc('.fl-note'), row:rc('.fl-row'),
                    aria:q('#flText')?.getAttribute('aria-label'),
                    focused:document.activeElement?.id
                  };
                }""")
                print(label, "modal", modal)
                ta_inset_l = modal["ta"]["x"] - modal["modal"]["x"]
                ta_inset_r = modal["modal"]["right"] - modal["ta"]["right"]
                if min(ta_inset_l, ta_inset_r) < 12:
                    failures.append(f"{label} textarea 仍贴弹层边：insets {ta_inset_l}/{ta_inset_r}")
                if modal["modal"]["bottom"] - modal["note"]["bottom"] < 10:
                    failures.append(f"{label} 弹层底部说明仍贴边：{modal}")
                close = modal["close"]
                if abs(close["width"] - close["height"]) > 1 or not (40 <= close["width"] <= 48):
                    failures.append(f"{label} 关闭钮仍非 44px 正圆：{close}")
                if modal["head"]["height"] > 65:
                    failures.append(f"{label} 弹层标题栏仍过高：{modal['head']}")
                if modal["row"]["height"] > 50:
                    failures.append(f"{label} 日期选择行仍被 select 撑成双行：{modal['row']}")
                if modal["aria"] != "写给未来自己的信正文":
                    failures.append(f"{label} textarea 缺少可访问名称：{modal['aria']}")
                page.keyboard.press("Escape")
                page.wait_for_timeout(350)
                focus_back = page.evaluate("""() => ({
                  id:document.activeElement?.id,
                  tag:document.activeElement?.tagName,
                  modal:!!document.getElementById('flModal')
                })""")
                print(label, "focusBack", focus_back)
                if focus_back["modal"] or focus_back["id"] != "flWrite":
                    failures.append(f"{label} Esc 后焦点未归还写信入口：{focus_back}")
                if errors:
                    failures.append(label + " 页面 JS 错误：" + " | ".join(errors[:3]))
                ctx.close()

            # reduced-motion：入口和主按钮 hover 都不许缩放/位移。
            rctx = browser.new_context(viewport={"width": 390, "height": 844}, reduced_motion="reduce")
            add_seeds(rctx, today)
            rp = rctx.new_page()
            rp.goto(base + "/", wait_until="networkidle")
            rp.wait_for_timeout(800)
            unwrap(rp)
            rp.hover(".ck-fl-sum")
            entry_motion = rp.evaluate("() => getComputedStyle(document.querySelector('.ck-fl-sum')).transform")
            rp.click(".ck-fl-sum")
            rp.wait_for_timeout(250)
            rp.hover("#flSend")
            send_motion = rp.evaluate("() => getComputedStyle(document.querySelector('#flSend')).transform")
            print("reduced-motion", {"entry": entry_motion, "send": send_motion})
            if entry_motion != "none" or send_motion != "none":
                failures.append(f"prefers-reduced-motion 下 hover 仍有 transform：{entry_motion}/{send_motion}")
            rctx.close()
            browser.close()
    finally:
        srv.terminate()
        try:
            srv.wait(timeout=5)
        except subprocess.TimeoutExpired:
            srv.kill()

    if failures:
        print("probe_round22_future_letter FAIL")
        for f in failures:
            print(" -", f)
        return 1
    print("probe_round22_future_letter PASS")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
