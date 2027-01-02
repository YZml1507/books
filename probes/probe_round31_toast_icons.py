"""probe_round31_toast_icons.py — 第三十一轮提示层与本地图标闸。

用户可见口径：
  1. 短 toast 收成轻量胶囊，不再固定 360×76 盖住正文。
  2. toast 的 info/ok/warn/error 语义图标走本地 SVG，不靠系统 emoji。
  3. 首屏问候、「查看完整解读」「聊聊这件事」不再因 emoji 字体缺失变方框。
  4. role=status/alert、关闭钮命中和长文换行不回归。

退出码：0 全绿；1 有回归；2 环境不可用。
"""
from __future__ import annotations

import http.client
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

from probes.probe_round27_chat_hierarchy import free_port  # noqa: E402
from probes.probe_round29_daily_card import expanded_seed  # noqa: E402


def main() -> int:
    try:
        from playwright.sync_api import sync_playwright
    except ImportError:
        print("probe_round31_toast_icons SKIP-ENV: playwright 未安装")
        return 2
    app_port = next((p for p in range(8785, 8815) if free_port(p)), None)
    if app_port is None:
        print("probe_round31_toast_icons SKIP-ENV: 无空闲端口")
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
            print("probe_round31_toast_icons SKIP-ENV: 服务未就绪")
            return 2
        base = f"http://127.0.0.1:{app_port}"
        with sync_playwright() as pw:
            browser = pw.chromium.launch()
            for label, vp in (("desktop", {"width": 1280, "height": 800}),
                              ("mobile844", {"width": 390, "height": 844}),
                              ("narrow568", {"width": 320, "height": 568})):
                ctx = browser.new_context(viewport=vp)
                ctx.add_init_script(expanded_seed())
                page = ctx.new_page()
                errors: list[str] = []
                page.on("pageerror", lambda e: errors.append(str(e)))
                page.goto(base, wait_until="domcontentloaded")
                page.wait_for_timeout(1300)
                home = page.evaluate("""() => {
                  const q=s=>document.querySelector(s);
                  const txt=n=>n?n.textContent:'';
                  return {
                    greetUse:q('#dailyGreet use')?.getAttribute('href')||'',
                    greetText:txt(q('#dailyGreet')),
                    moreUse:q('#dailyMore use')?.getAttribute('href')||'',
                    moreText:txt(q('#dailyMore')),
                    chatUse:q('.chat-entry use')?.getAttribute('href')||'',
                    chatText:txt(q('.chat-entry')),
                    overflowX:document.documentElement.scrollWidth>document.documentElement.clientWidth
                  };
                }""")
                print(label, 'home', home)
                if errors:
                    failures.append(f"{label} 页面 JS 错误：{errors}")
                if home["overflowX"]:
                    failures.append(f"{label} 首页横向溢出")
                if home["greetUse"] not in ("#i-sun", "#i-sparkle", "#i-moon") or \
                        any(x in home["greetText"] for x in ("☀", "🌤", "🌟", "🌙")):
                    failures.append(f"{label} 首屏问候图标未本地化：{home}")
                if home["moreUse"] != "#i-search" or "查看完整解读" not in home["moreText"] or "🔍" in home["moreText"]:
                    failures.append(f"{label} 完整解读按钮图标/文案异常：{home}")
                if home["chatUse"] != "#i-chat" or "聊聊这件事" not in home["chatText"] or "💬" in home["chatText"]:
                    failures.append(f"{label} 聊天入口图标/文案异常：{home}")

                toast = page.evaluate("""() => {
                  document.querySelectorAll('.toast-item').forEach(x=>x.remove());
                  showToast('小满又补了一句 ✦','info');
                  const n=document.querySelector('.toast-item');
                  const r=n.getBoundingClientRect();
                  return {w:r.width,h:r.height,right:r.right,iw:innerWidth,
                    iconText:n.querySelector('.toast-icon').textContent,
                    use:n.querySelector('.toast-icon use')?.getAttribute('href')||'',
                    xmt:parseFloat(getComputedStyle(n.querySelector('.toast-x')).marginTop),
                    xh:n.querySelector('.toast-x').getBoundingClientRect().height,
                    role:n.getAttribute('role')};
                }""")
                print(label, 'short toast', toast)
                if toast["use"] != "#i-sparkle" or toast["iconText"].strip():
                    failures.append(f"{label} info toast 未走 SVG：{toast}")
                if toast["xmt"] != 0 or toast["xh"] < 39.5:
                    failures.append(f"{label} toast 关闭钮 margin/命中回归：{toast}")
                if toast["role"] != "status":
                    failures.append(f"{label} info toast role 回归：{toast}")
                if label != "desktop":
                    if toast["w"] > 230 or toast["h"] > 58:
                        failures.append(f"{label} 短 toast 未收成轻量胶囊：{toast}")
                if toast["right"] > toast["iw"] + 1:
                    failures.append(f"{label} toast 横向溢出：{toast}")

                kinds = page.evaluate("""() => {
                  document.querySelectorAll('.toast-item').forEach(x=>x.remove());
                  showToast('网络似乎断开了，检查后再试试','warn');
                  const warn=document.querySelector('.toast-item');
                  const wr=warn.getBoundingClientRect();
                  const w={use:warn.querySelector('use')?.getAttribute('href')||'',w:wr.width,h:wr.height,right:wr.right,iw:innerWidth};
                  warn.remove();
                  showToast('操作没完成，网络或服务可能不稳，再试一次？','error');
                  const err=document.querySelector('.toast-item');
                  const er=err.getBoundingClientRect();
                  return {warn:w,error:{use:err.querySelector('use')?.getAttribute('href')||'',role:err.getAttribute('role'),h:er.height,right:er.right,iw:innerWidth}};
                }""")
                print(label, 'kinds', kinds)
                if kinds["warn"]["use"] != "#i-alert" or kinds["error"]["use"] != "#i-error":
                    failures.append(f"{label} warn/error SVG 映射异常：{kinds}")
                if kinds["error"]["role"] != "alert":
                    failures.append(f"{label} error role=alert 回归：{kinds}")
                if kinds["warn"]["right"] > kinds["warn"]["iw"] + 1 or kinds["error"]["right"] > kinds["error"]["iw"] + 1:
                    failures.append(f"{label} warn/error toast 横向溢出：{kinds}")
                ctx.close()
            browser.close()
    finally:
        srv.terminate()
        try:
            srv.wait(timeout=5)
        except subprocess.TimeoutExpired:
            srv.kill()
    if failures:
        print("probe_round31_toast_icons FAIL")
        for f in failures:
            print(" -", f)
        return 1
    print("probe_round31_toast_icons PASS")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
