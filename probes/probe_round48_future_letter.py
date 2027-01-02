"""probe_round48_future_letter.py — 第四十八轮未来信入口/草稿连续性闸。

用户可见口径：
  1. 未来信入口不再有看得见却点不到的右侧死 chevron；「写一封」在真实按钮里。
  2. hover 与同组手账行一样只给安静底色，不位移、不放大、不冒粉影。
  3. 未寄出的信误点遮罩/刷新后仍恢复；成功寄出才清掉本机草稿。
  4. 入口、弹层、到日信、已收信、救援链的结构图标全部本地 SVG。

退出码：0 全绿；1 有回归；2 环境不可用。
"""
from __future__ import annotations

import datetime as dt
import http.client
import json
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

from probes.probe_round22_future_letter import add_seeds, free_port, unwrap  # noqa: E402

VPS = (("desktop", {"width": 1280, "height": 800}),
       ("mobile844", {"width": 390, "height": 844}),
       ("narrow568", {"width": 320, "height": 568}))
DRAFT_TEXT = "写给未来的我：记得现在的认真，也记得好好休息。"


def main() -> int:
    try:
        from playwright.sync_api import sync_playwright
    except ImportError:
        print("probe_round48_future_letter SKIP-ENV: playwright 未安装")
        return 2
    app_port = next((p for p in range(8906, 8936) if free_port(p)), None)
    if app_port is None:
        print("probe_round48_future_letter SKIP-ENV: 无空闲端口")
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
            print("probe_round48_future_letter SKIP-ENV: 服务未就绪")
            return 2
        base = f"http://127.0.0.1:{app_port}"
        today = dt.date.today().isoformat()
        with sync_playwright() as pw:
            browser = pw.chromium.launch()
            for label, vp in VPS:
                ctx = browser.new_context(viewport=vp, service_workers="block")
                add_seeds(ctx, today)
                page = ctx.new_page()
                errors: list[str] = []
                page.on("pageerror", lambda e: errors.append(str(e)))
                page.goto(base + "/", wait_until="domcontentloaded")
                page.wait_for_timeout(700)
                unwrap(page)

                before = page.evaluate(r"""() => {
                  const q=s=>document.querySelector(s);
                  const b=q('.ck-fl-sum'),cta=q('.ck-fl-cta'),br=b.getBoundingClientRect(),cr=cta.getBoundingClientRect();
                  return {ox:document.documentElement.scrollWidth-document.documentElement.clientWidth,
                    after:getComputedStyle(q('.ck-fl'),'::after').content,
                    entryText:q('.ck-fl').innerText,btn:br.toJSON(),cta:cr.toJSON(),
                    ctaInside:cr.left>=br.left-1&&cr.right<=br.right+1&&cr.top>=br.top-1&&cr.bottom<=br.bottom+1,
                    icon:q('.ck-fl-sum use')?.getAttribute('href')||'',pend:q('.fl-pend')?.textContent||'',
                    dueIcon:q('.fl-letter .wl-head use')?.getAttribute('href')||'',
                    doneIcon:q('.fl-done summary use')?.getAttribute('href')||'',
                    recoverIcon:q('.fl-recover use')?.getAttribute('href')||'',
                    bg:getComputedStyle(b).backgroundColor,transform:getComputedStyle(b).transform,
                    shadow:getComputedStyle(b).boxShadow,
                    bad:/[\u{1F300}-\u{1FAFF}✉️📬💌]/u.test(q('.ck-fl')?.innerText||'')};
                }""")
                print(label, "future entry", json.dumps(before, ensure_ascii=False))
                if before["ox"] > 0 or before["after"] != "none" or not before["ctaInside"] or \
                        before["icon"] != "#i-mail" or before["bad"]:
                    failures.append(f"{label} 未来信入口命中/图标回归：{before}")
                if "写一封" not in before["entryText"] or "2027年3月1日到" not in before["pend"]:
                    failures.append(f"{label} 未来信 CTA/中文日期回归：{before}")
                if (before["dueIcon"], before["doneIcon"], before["recoverIcon"]) != ("#i-mail", "#i-mail", "#i-mail"):
                    failures.append(f"{label} 未来信链本地 SVG 缺一：{before}")

                page.hover(".ck-fl-sum")
                page.wait_for_timeout(80)
                after = page.evaluate(r"""() => {
                  const b=document.querySelector('.ck-fl-sum'),r=b.getBoundingClientRect(),c=getComputedStyle(b);
                  return {r:r.toJSON(),bg:c.backgroundColor,color:c.color,transform:c.transform,shadow:c.boxShadow};
                }""")
                drift = max(abs(after["r"]["x"] - before["btn"]["x"]),
                            abs(after["r"]["y"] - before["btn"]["y"]),
                            abs(after["r"]["width"] - before["btn"]["width"]),
                            abs(after["r"]["height"] - before["btn"]["height"]))
                print(label, "future hover", {"drift": drift, "bg": after["bg"]})
                if drift >= 0.5 or after["transform"] != "none" or after["shadow"] != "none" or \
                        after["bg"] in ("rgba(0, 0, 0, 0)", "transparent"):
                    failures.append(f"{label} 未来信 hover 不安静或无同组底色：{before} → {after}")

                # 输入后误点遮罩：草稿留在本机；刷新再打开仍恢复。
                page.evaluate("document.querySelector('#flWrite').click()")
                page.wait_for_selector("#flText", timeout=8000)
                title_icon = page.evaluate("document.querySelector('.fl-modal .poster-modal-title use')?.getAttribute('href') || ''")
                note = page.evaluate("document.querySelector('.fl-note')?.innerText || ''")
                if title_icon != "#i-mail" or "写一半关掉" not in note:
                    failures.append(f"{label} 写信弹层图标/草稿提示回归：{title_icon} {note}")
                page.fill("#flText", DRAFT_TEXT)
                page.mouse.click(5, 5)
                page.wait_for_timeout(250)
                closed = page.evaluate("!document.querySelector('#flModal')")
                draft = page.evaluate("localStorage.getItem('draft:flText') || ''")
                print(label, "backdrop draft", {"closed": closed, "draft": draft})
                if not closed or draft != DRAFT_TEXT:
                    failures.append(f"{label} 遮罩误关草稿未保存：{closed} {draft}")
                page.reload(wait_until="domcontentloaded")
                page.wait_for_timeout(700)
                unwrap(page)
                page.evaluate("document.querySelector('#flWrite').click()")
                page.wait_for_selector("#flText", timeout=8000)
                restored = page.evaluate("document.querySelector('#flText').value")
                print(label, "refresh restored", restored)
                if restored != DRAFT_TEXT:
                    failures.append(f"{label} 刷新后未来信草稿未恢复：{restored}")

                # 系统返回同样只是关闭弹层，不毁掉未寄出的信。
                page.go_back()
                page.wait_for_timeout(450)
                back_state = page.evaluate(r"""() => ({
                  modal:!!document.querySelector('#flModal'),
                  draft:localStorage.getItem('draft:flText') || '',
                  focus:document.activeElement?.id || ''
                })""")
                print(label, "browser-back draft", back_state)
                if back_state["modal"] or back_state["draft"] != DRAFT_TEXT:
                    failures.append(f"{label} 返回误关草稿未保存：{back_state}")

                # 寄出成功才清 draft；送信数据结构仍新增一封。
                page.click("#flWrite")
                page.wait_for_selector("#flText", timeout=8000)
                if page.evaluate("document.querySelector('#flText').value") != DRAFT_TEXT:
                    failures.append(f"{label} 返回后重开未来信草稿未恢复")
                before_count = page.evaluate("JSON.parse(localStorage.getItem('futureLetters')||'[]').length")
                page.evaluate("document.querySelector('#flSend').click()")
                page.wait_for_timeout(500)
                sent = page.evaluate(r"""() => ({
                  draft:localStorage.getItem('draft:flText'),
                  count:JSON.parse(localStorage.getItem('futureLetters')||'[]').length,
                  modal:!!document.querySelector('#flModal'),
                  journalOpen:!!document.querySelector('.ck-journal')?.open
                })""")
                print(label, "send clears draft", sent)
                if sent["draft"] is not None or sent["count"] != before_count + 1 or \
                        sent["modal"] or not sent["journalOpen"]:
                    failures.append(f"{label} 寄出后草稿/信件数量/手账停留回归：{sent}")

                # Esc 后焦点仍回入口（Round22 行为不许回退）。
                page.evaluate("document.querySelector('#flWrite').click()")
                page.wait_for_selector("#flText", timeout=8000)
                page.keyboard.press("Escape")
                page.wait_for_timeout(350)
                focus_back = page.evaluate("({id:document.activeElement?.id,modal:!!document.querySelector('#flModal')})")
                if focus_back["modal"] or focus_back["id"] != "flWrite":
                    failures.append(f"{label} Esc 焦点归还回归：{focus_back}")
                if errors:
                    failures.append(f"{label} 页面 JS 错误：{errors[:3]}")
                ctx.close()
            browser.close()
    finally:
        srv.terminate()
        try:
            srv.wait(timeout=6)
        except Exception:
            srv.kill()
    if failures:
        print("probe_round48_future_letter FAIL:")
        for f in failures:
            print(" -", f)
        return 1
    print("probe_round48_future_letter PASS")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
