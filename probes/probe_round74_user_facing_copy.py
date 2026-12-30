#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""probe_round74_user_facing_copy.py — 第七十四轮默认界面文案/假数据回归。

判据：
1. 首次登录墙不出现“不登录也能直接玩”等机制/运营解释，口令提示简短准确。
2. 游客首次进入主要生日/研究表单不预填出厂假数据；空态只给用户动作。
3. 已存档案用户的真实生日仍自动回填到同人表单；输入 ID/校验焦点不回归。
4. 320×568/深浅色无横向溢出和 JS 错误。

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

BANNED = [
    "不登录也能直接玩", "表单里是示例生日", "写死的规则转述", "算命先生",
    "点开当 app 用", "只本机，可关", "不知道就留空，自动来", "完全没问题",
    "账号在服务器上", "口令码记个牢", "跟着链接走，不上服务器",
    "不构成任何建议", "照原典写法", "按传统历法规则计算", "按传统命理规则推算",
    "上次上传", "上次拉回", "还没同步过", "同步好啦", "正在给你同步", "已同步到云端",
    "固定规则生成", "服务重启清掉", "台账", "不构成决策依据", "本机留档",
    "云端备份", "落盘", "清盘",
]


def main() -> int:
    try:
        from playwright.sync_api import sync_playwright
    except ImportError:
        print("probe_round74_user_facing_copy SKIP-ENV: playwright 未安装")
        return 2
    app_port = next((p for p in range(9160, 9190) if free_port(p)), None)
    if app_port is None:
        print("probe_round74_user_facing_copy SKIP-ENV: 无空闲端口")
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
            print("probe_round74_user_facing_copy SKIP-ENV: 服务未就绪")
            return 2
        base = f"http://127.0.0.1:{app_port}"

        with sync_playwright() as pw:
            browser = pw.chromium.launch()
            # 首次登录墙：文案只说用户需要知道的话。
            ctx = browser.new_context(viewport={"width": 390, "height": 844})
            page = ctx.new_page()
            errors: list[str] = []
            page.on("pageerror", lambda e: errors.append(str(e)))
            page.goto(base + "/", wait_until="domcontentloaded")
            page.wait_for_timeout(800)
            auth = page.evaluate(r"""() => ({
              text:document.querySelector('#authWall')?.innerText||'',
              sub:document.querySelector('.auth-hello-sub')?.textContent||'',
              status:document.querySelector('#acctStatus')?.textContent||'',
              tip:document.querySelector('#acctTip')?.textContent||'',
              guest:document.querySelector('#acctGuest')?.textContent||'',
              hasValue:!!document.querySelector('.auth-value')})""")
            if auth["sub"] != "先逛逛也可以，灯给你留着" or auth["hasValue"]:
                failures.append(f"登录墙暖文案/解释块残留：{auth}")
            if auth["status"] != "未登录" or auth["tip"] != "口令码至少 6 位，记牢它。" or auth["guest"] != "先进铺逛逛":
                failures.append(f"登录墙状态/口令/游客文案回归：{auth}")
            hit = [x for x in BANNED if x in auth["text"]]
            if hit:
                failures.append(f"登录墙黑话残留：{hit} :: {auth}")
            page.evaluate("document.querySelector('#acctGuest')?.click()")
            page.wait_for_timeout(300)
            toast = page.evaluate("() => [...document.querySelectorAll('.toast-item')].map(x=>x.innerText).join('|')")
            # R128：墙收起+首页出现已是可见反馈，不再用 toast 复述。
            if "换设备" in toast or "同步" in toast or "先进铺逛逛吧" in toast:
                failures.append(f"游客提示仍有机制话术/冗余反馈：{toast}")
            if errors:
                failures.append("首屏 JS 错误：" + " | ".join(errors[:3]))
            ctx.close()

            # 游客首次进入各表单：不出厂预填假生日/假姓氏/研究示例值。
            for label, vp, theme in (
                ("mobile390", {"width": 390, "height": 667}, ""),
                ("narrow320", {"width": 320, "height": 568}, ""),
                ("mobile390-dark", {"width": 390, "height": 667}, "dark"),
            ):
                ctx = browser.new_context(viewport=vp)
                seed = "localStorage.setItem('xmguest','1');"
                if theme:
                    seed += "\nlocalStorage.setItem('uiTheme','" + theme + "');"
                ctx.add_init_script(seed)
                page = ctx.new_page()
                errors = []
                page.on("pageerror", lambda e: errors.append(str(e)))
                page.goto(base + "/?view=bazi", wait_until="domcontentloaded")
                page.wait_for_timeout(800)
                state = page.evaluate(r"""() => {
                  const val=id=>document.getElementById(id)?.value??null;
                  return {ox:document.documentElement.scrollWidth-document.documentElement.clientWidth,
                    vals:Object.fromEntries(['year','month','day','th_year','qm_year','qm_surname','rg_year','hh_a_year','hh_b_year','b_year','cgua','cyao','cwq'].map(id=>[id,val(id)])),
                    empty:(document.querySelector('#result')?.innerText||'').trim(),
                    body:document.body.innerText};
                }""")
                personal = ["year", "month", "day", "th_year", "qm_year", "qm_surname", "rg_year", "hh_a_year", "hh_b_year", "b_year"]
                badvals = {k: v for k, v in state["vals"].items() if k in personal and v not in ("", None)}
                if badvals:
                    failures.append(f"{label} 出厂假生日/假姓氏残留：{badvals}")
                if state["vals"]["cgua"] or state["vals"]["cyao"] or state["vals"]["cwq"]:
                    failures.append(f"{label} 研究示例值残留：{state['vals']}")
                if "填好生日和性别，点「看看我的盘」" not in state["empty"]:
                    failures.append(f"{label} 八字空态未改为用户动作：{state['empty']}")
                hit = [x for x in BANNED if x in state["body"]]
                if hit:
                    failures.append(f"{label} 首屏/八字页黑话残留：{hit}")
                if state["ox"] > 0:
                    failures.append(f"{label} 横向溢出：{state['ox']}")
                if errors:
                    failures.append(label + " 页面 JS 错误：" + " | ".join(errors[:3]))
                ctx.close()

            # 长页/日运/黄历/聊天里的法律腔与出处腔也不该外露成生硬说明。
            ctx = browser.new_context(viewport={"width": 390, "height": 667})
            ctx.add_init_script("localStorage.setItem('xmguest','1');")
            page = ctx.new_page()
            for view in ("xingzuo", "huangli", "chat"):
                page.goto(base + "/?view=" + view, wait_until="domcontentloaded")
                page.wait_for_timeout(900)
                body = page.evaluate("() => document.body.innerText")
                hit = [x for x in BANNED if x in body]
                if hit:
                    failures.append(f"{view} 法律腔/出处腔残留：{hit}")
            ctx.close()

            # 已存档案：真实生日仍回填到同人表单；qiming 可为他人起名，不强填。
            ctx = browser.new_context(viewport={"width": 390, "height": 667})
            ctx.add_init_script(expanded_seed())
            page = ctx.new_page()
            page.goto(base + "/?view=bazi", wait_until="domcontentloaded")
            page.wait_for_timeout(900)
            vals = page.evaluate(r"""() => Object.fromEntries(
              ['year','month','day','th_year','rg_year','hh_a_year','b_year','qm_year','qm_surname']
              .map(id=>[id,document.getElementById(id)?.value||'']))""")
            want = {"year": "1995", "month": "5", "day": "20", "th_year": "1995",
                    "rg_year": "1995", "hh_a_year": "1995", "b_year": "1995"}
            for key, expect in want.items():
                if vals[key] != expect:
                    failures.append(f"真实档案回填回归 {key}={vals[key]!r} != {expect!r} :: {vals}")
            if vals["qm_year"] or vals["qm_surname"]:
                failures.append(f"起名页不应自动替他人填生日/姓氏：{vals}")
            ctx.close()

            # 空表校验仍聚焦第一个缺失字段，不因删除默认值而静默/提交假数据。
            ctx = browser.new_context(viewport={"width": 320, "height": 568})
            ctx.add_init_script("localStorage.setItem('xmguest','1');")
            page = ctx.new_page()
            checks = [
                ("bazi", "#submit", "year"),
                ("taohua", "#thSubmit", "th_year"),
                ("qiming", "#qmSubmit", "qm_surname"),
                ("renge", "#rgSubmit", "rg_year"),
                ("hehun", "#hhSubmit", "hh_a_year"),
            ]
            for view, btn, first in checks:
                page.goto(base + "/?view=" + view, wait_until="domcontentloaded")
                page.wait_for_timeout(600)
                page.evaluate("(btn) => document.querySelector(btn)?.click()", btn)
                page.wait_for_timeout(250)
                got = page.evaluate("() => document.activeElement?.id||''")
                if got != first:
                    failures.append(f"{view} 空表校验焦点回归：{got}!={first}")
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
        print("probe_round74_user_facing_copy FAIL")
        for f in failures:
            print(" -", f)
        return 1
    print("probe_round74_user_facing_copy PASS auth/forms/autofill/narrow/dark")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
