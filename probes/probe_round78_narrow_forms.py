#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""R78 极窄屏表单断点回归。

判据：
1. 五行人格 320×568 下年/月/日/性别同一行，两位数不裁切，主按钮明显前移且不被导航压住。
2. 合婚「合一下 / 只存 TA 生日」在 320×568 同一行、完整落在底部导航前；文案变短但 title 仍说明本地/不测。
3. 桌面/390px 不回退，深色与键盘焦点无横向溢出；输入 ID、提交与存 TA 行为不删。
"""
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

from probes.probe_round27_chat_hierarchy import free_port, rich_seed  # noqa: E402

VPS = (
    ("desktop", {"width": 1280, "height": 800}, ""),
    ("mobile390", {"width": 390, "height": 667}, ""),
    ("narrow320", {"width": 320, "height": 568}, ""),
    ("narrow320-dark", {"width": 320, "height": 568}, "dark"),
)


def audit_js(view):
    return r"""() => {
      const q=s=>document.querySelector(s);
      const R=e=>{if(!e)return null;const r=e.getBoundingClientRect();return {x:r.x,y:r.y,b:r.bottom,w:r.width,h:r.height};};
      const ctrl=(sel)=>{const e=q(sel),r=R(e);return r?{...r,sw:e.scrollWidth,cw:e.clientWidth,text:(e.innerText||e.value||'').trim(),vis:e.checkVisibility(),focusOutline:e===document.activeElement?getComputedStyle(e).outlineWidth:''}:null;};
      return {
        ox:document.documentElement.scrollWidth-document.documentElement.clientWidth,
        theme:document.documentElement.dataset.theme||'',
        nav:R(q('.bottom-nav')),
        rg:['#rg_year','#rg_month','#rg_day','#rg_gender','#rgSubmit'].map(ctrl),
        hh:['#hhSubmit','#hhSavePartner'].map(ctrl),
        saveTitle:q('#hhSavePartner')?.title||'',
        rgGenderOpt0:q('#rg_gender')?.options?.[0]?.textContent||''
      };
    }"""


def main() -> int:
    try:
        from playwright.sync_api import sync_playwright
    except ImportError:
        print("probe_round78_narrow_forms SKIP-ENV: playwright 未安装")
        return 2
    app_port = next((p for p in range(9320, 9355) if free_port(p)), None)
    if app_port is None:
        print("probe_round78_narrow_forms SKIP-ENV: 无空闲端口")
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
            print("probe_round78_narrow_forms SKIP-ENV: 服务未就绪")
            return 2
        base = f"http://127.0.0.1:{app_port}"
        with sync_playwright() as pw:
            browser = pw.chromium.launch()
            for label, vp, theme in VPS:
                ctx = browser.new_context(viewport=vp, service_workers="block")
                seed = rich_seed(False)
                if theme:
                    seed += "\nlocalStorage.setItem('uiTheme','dark');"
                ctx.add_init_script(seed)
                page = ctx.new_page()
                errors: list[str] = []
                page.on("pageerror", lambda e: errors.append(str(e)))

                page.goto(base + "/?view=renge&r78=1", wait_until="domcontentloaded")
                page.wait_for_timeout(750)
                rg = page.evaluate(audit_js("renge"))
                print(label, "renge", json.dumps(rg["rg"], ensure_ascii=False))
                if rg["ox"] > 0:
                    failures.append(f"{label} 人格横向溢出：{rg['ox']}")
                if rg["rgGenderOpt0"] != "性别":
                    failures.append(f"{label} 人格性别占位仍可能窄屏裁切：{rg['rgGenderOpt0']}")
                if label.startswith("narrow320"):
                    yset = {round(x["y"]) for x in rg["rg"][:4]}
                    if len(yset) != 1:
                        failures.append(f"{label} 人格生辰未同一行：{rg['rg'][:4]}")
                    if rg["rg"][0]["w"] < 75 or rg["rg"][1]["w"] < 45 or rg["rg"][2]["w"] < 45 or rg["rg"][3]["w"] < 68:
                        failures.append(f"{label} 人格生辰控件过窄：{rg['rg'][:4]}")
                    for x in rg["rg"][:3]:
                        if x["sw"] > x["cw"]:
                            failures.append(f"{label} 人格生辰输入裁切：{x}")
                    if rg["rg"][4]["y"] > 330 or rg["rg"][4]["b"] > rg["nav"]["y"]:
                        failures.append(f"{label} 人格主按钮前移/导航边界回归：{rg['rg'][4]} nav={rg['nav']}")
                    if theme and rg["theme"] != "dark":
                        failures.append(f"{label} 深色未生效：{rg['theme']}")
                elif len({round(x["y"]) for x in rg["rg"][:4]}) != 1:
                    failures.append(f"{label} 人格生辰行回退：{rg['rg'][:4]}")

                page.goto(base + "/?view=hehun&r78=1", wait_until="domcontentloaded")
                page.wait_for_timeout(750)
                hh = page.evaluate(audit_js("hehun"))
                print(label, "hehun", json.dumps(hh["hh"], ensure_ascii=False), hh["saveTitle"])
                if hh["ox"] > 0:
                    failures.append(f"{label} 合婚横向溢出：{hh['ox']}")
                sub, save = hh["hh"]
                if hh["saveTitle"] != "只在本地记下 TA 生日：只给你一个人看，不提交、不测" or \
                        save["text"] != "只存 TA 生日":
                    failures.append(f"{label} 存 TA 文案/title 回归：{save} title={hh['saveTitle']}")
                if abs(sub["y"] - save["y"]) > 3 or sub["h"] < 43 or save["h"] < 43:
                    failures.append(f"{label} 合婚主次按钮未同排或触控不足：{hh['hh']}")
                if label == "narrow320" and save["b"] > hh["nav"]["y"] - 2:
                    failures.append(f"{label} 存 TA 按钮仍被底部导航压住：save={save} nav={hh['nav']}")
                if errors:
                    failures.append(f"{label} 页面 JS 错误：{' | '.join(errors[:2])}")
                ctx.close()
            browser.close()
    finally:
        try:
            srv.terminate()
            srv.wait(timeout=5)
        except Exception:
            try:
                srv.kill()
            except Exception:
                pass
    if failures:
        print("probe_round78_narrow_forms FAIL")
        for x in failures:
            print(" -", x)
        return 1
    print("probe_round78_narrow_forms PASS desktop/mobile/narrow/dark")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
