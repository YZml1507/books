#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""R81 心情周记首页入口回归。

判据：
1. 心情周记作为次级入口登记在「更多玩法」里，收合态仍只露 5 个主入口。
2. 键盘展开后 19 个入口完整，moodweek 位于 dream 后、mantra 前（R85 后），使用本地 i-feat-mood。
3. 点击/键盘入口直达 `#view-moodweek`；desktop/mobile/narrow/dark 无横向溢出、无 JS 错误。
"""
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

EXPECTED = ["renge", "tarot", "bazi", "huangli", "chat",
            "taohua", "hehun", "xingzuo", "dream", "moodweek", "mantra", "qiming",
            "liuyao", "account", "oracle", "mochi", "qian", "ansb", "muyu"]
VPS = (
    ("desktop1280", {"width": 1280, "height": 800}, ""),
    ("mobile390", {"width": 390, "height": 844}, ""),
    ("narrow320", {"width": 320, "height": 568}, ""),
    ("mobile390-dark", {"width": 390, "height": 844}, "dark"),
)


def main() -> int:
    try:
        from playwright.sync_api import sync_playwright
    except ImportError:
        print("probe_round81_moodweek_entry SKIP-ENV: playwright 未安装")
        return 2
    app_port = next((p for p in range(9440, 9475) if free_port(p)), None)
    if app_port is None:
        print("probe_round81_moodweek_entry SKIP-ENV: 无空闲端口")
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
            print("probe_round81_moodweek_entry SKIP-ENV: 服务未就绪")
            return 2
        base = f"http://127.0.0.1:{app_port}"

        with sync_playwright() as pw:
            browser = pw.chromium.launch()
            for label, vp, theme in VPS:
                ctx = browser.new_context(viewport=vp, service_workers="block")
                seed = "localStorage.setItem('xmguest','1');"
                if theme:
                    seed += "localStorage.setItem('uiTheme','%s');" % theme
                ctx.add_init_script(seed)
                page = ctx.new_page()
                errors: list[str] = []
                page.on("pageerror", lambda e: errors.append(str(e)))
                page.goto(base + "/", wait_until="domcontentloaded")
                page.wait_for_timeout(1400)
                closed = page.evaluate(r"""() => ({
                  ox:document.documentElement.scrollWidth-document.documentElement.clientWidth,
                  visible:[...document.querySelectorAll('#funcGrid > .func-card')].filter(e=>e.checkVisibility()).map(e=>e.dataset.view),
                  mood:document.querySelector('.func-card[data-view="moodweek"]')?.checkVisibility()||false,
                  btnText:document.getElementById('funcMoreBtn').innerText,
                  btnAria:document.getElementById('funcMoreBtn').getAttribute('aria-label')
                })""")
                if closed["ox"] > 0:
                    failures.append(f"{label} 收合态横向溢出 {closed['ox']}")
                if closed["visible"] != EXPECTED[:5] or closed["mood"]:
                    failures.append(f"{label} 收合态渐进披露回归：{closed}")
                if "还有14个玩法" not in closed["btnText"] or "还有 14 个" not in closed["btnAria"]:
                    failures.append(f"{label} 更多玩法数量文案未更新：{closed}")

                page.focus("#funcMoreBtn")
                page.keyboard.press("Enter")
                page.wait_for_timeout(240)
                opened = page.evaluate(r"""() => {
                  const c=document.querySelector('.func-card[data-view="moodweek"]');
                  const r=c.getBoundingClientRect();
                  return {
                    ox:document.documentElement.scrollWidth-document.documentElement.clientWidth,
                    visible:[...document.querySelectorAll('#funcGrid > .func-card')].filter(e=>e.checkVisibility()).map(e=>e.dataset.view),
                    moodVis:c.checkVisibility(),moodText:c.innerText,moodHref:c.querySelector('use')?.getAttribute('href'),
                    moodY:r.y,moodH:r.height,accent:getComputedStyle(c).getPropertyValue('--card-accent').trim(),
                    aria:c.getAttribute('aria-label'),tab:c.getAttribute('tabindex')
                  };
                }""")
                if opened["visible"] != EXPECTED:
                    failures.append(f"{label} 展开 19 入口顺序/完整性回归：{opened['visible']}")
                if opened["visible"].index("dream") + 1 != opened["visible"].index("moodweek") or \
                        opened["visible"].index("moodweek") + 1 != opened["visible"].index("mantra") or \
                        opened["visible"].index("mantra") + 1 != opened["visible"].index("qiming"):
                    failures.append(f"{label} moodweek/mantra/qiming 顺序回归：{opened['visible']}")
                if not opened["moodVis"] or opened["moodHref"] != "#i-feat-mood" or \
                        "心情周记" not in opened["moodText"] or "7天心情点" not in opened["moodText"]:
                    failures.append(f"{label} moodweek 卡片/图标/文案不完整：{opened}")
                if opened["aria"] != "心情周记" or opened["tab"] != "0" or not opened["accent"]:
                    failures.append(f"{label} moodweek 可访问性/分色缺失：{opened}")
                if vp["width"] <= 560 and not (49 <= opened["moodH"] <= 56):
                    failures.append(f"{label} moodweek 移动紧凑行高异常：{opened}")
                if opened["ox"] > 0:
                    failures.append(f"{label} 展开态横向溢出 {opened['ox']}")

                # 入口本身必须真的到达独立心情周记页，而不是只有装饰卡。
                page.click('.func-card[data-view="moodweek"]')
                page.wait_for_timeout(600)
                dest = page.evaluate(r"""() => ({
                  active:document.getElementById('view-moodweek').classList.contains('active'),
                  title:document.querySelector('#view-moodweek h2')?.innerText||'',
                  body:document.getElementById('moodWeekBody')?.innerText.length||0,
                  ox:document.documentElement.scrollWidth-document.documentElement.clientWidth
                })""")
                if not dest["active"] or "这周的你" not in dest["title"] or dest["body"] < 20:
                    failures.append(f"{label} 点击 moodweek 未到达独立页：{dest}")
                if dest["ox"] > 0:
                    failures.append(f"{label} moodweek 页横向溢出 {dest['ox']}")
                if errors:
                    failures.append(f"{label} 页面 JS 错误：" + " | ".join(errors[:3]))
                ctx.close()
            browser.close()
    finally:
        srv.terminate()
        try:
            srv.wait(timeout=5)
        except subprocess.TimeoutExpired:
            srv.kill()

    if failures:
        print("probe_round81_moodweek_entry FAIL")
        for f in failures:
            print(" -", f)
        return 1
    print("probe_round81_moodweek_entry PASS desktop/mobile/narrow/dark")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
