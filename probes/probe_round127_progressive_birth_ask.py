#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""R127 渐进式生辰披露回归。

判据：
1. 未建档游客进店后 #dailyAsk 默认不占位，功能宫格明显提前；
   封面明说第一次需要生日，但不把整张表单当作第二道门。
2. 第一次点封面只展开真实表单并聚焦，不拆出通版礼物；
   「先不填」可收起且焦点回封面。
3. 填好后仍走原有个性化门槛：校验、存档、重拉日卡、再拆礼物。
4. 320px/桌面深色无横向溢出，触控目标保持可用。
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

from probes.probe_round27_chat_hierarchy import free_port  # noqa: E402

AUDIT = r"""() => {
  const q=s=>document.querySelector(s);
  const R=e=>{if(!e)return null;const r=e.getBoundingClientRect();return{x:+r.x.toFixed(1),y:+r.y.toFixed(1),b:+r.bottom.toFixed(1),h:+r.height.toFixed(1),w:+r.width.toFixed(1),vis:e.checkVisibility()}};
  const cov=q('#dailyCover'), ask=q('#dailyAsk'), grid=q('#funcGrid');
  const iso=(()=>{const d=new Date();return d.getFullYear()+'-'+String(d.getMonth()+1).padStart(2,'0')+'-'+String(d.getDate()).padStart(2,'0')})();
  return {
    ox:document.documentElement.scrollWidth-document.documentElement.clientWidth,
    cover:R(cov), ask:R(ask), askHidden:!!(ask&&ask.hidden),
    grid:R(grid), gridGap:(grid&&cov)?+(grid.getBoundingClientRect().y-cov.getBoundingClientRect().bottom).toFixed(1):null,
    label:(q('.daily-cover-label')||{textContent:''}).textContent,
    sub:(q('.daily-cover-sub')||{textContent:''}).textContent,
    aria:cov?cov.getAttribute('aria-label'):null,
    expanded:cov?cov.getAttribute('aria-expanded'):null,
    controls:cov?cov.getAttribute('aria-controls'):null,
    focus:(document.activeElement&&document.activeElement.dataset)?(document.activeElement.dataset.k||document.activeElement.id):document.activeElement?.id,
    collapse:R(q('.da-collapse')),
    collapseTxt:(q('.da-collapse')||{textContent:''}).textContent.trim(),
    btn:R(q('.da-btn')),
    note:R(q('.da-note')),
    revealed:!!localStorage.getItem('dailyRevealed:'+iso),
    me:localStorage.getItem('me'),
    coverExists:!!cov,
    mini:!!(cov&&cov.classList.contains('mini')),
    toast:[...document.querySelectorAll('.toast-item')].map(x=>x.textContent).join('|'),
    formTextVisible:!!(ask&&!ask.hidden&&ask.checkVisibility())
  };
}"""


def start_server():
    app_port = next((p for p in range(9976, 10015) if free_port(p)), None)
    if app_port is None:
        raise RuntimeError("无空闲端口")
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
    try:
        for _ in range(90):
            try:
                conn = http.client.HTTPConnection("127.0.0.1", app_port, timeout=2)
                conn.request("GET", "/api/health")
                if conn.getresponse().status == 200:
                    break
            except Exception:
                time.sleep(0.25)
        else:
            raise RuntimeError("服务未就绪")
    except Exception:
        srv.kill()
        raise
    return srv, app_port


def main():
    try:
        from playwright.sync_api import sync_playwright
    except Exception:
        print("probe_round127_progressive_birth_ask SKIP：无 playwright")
        return 0
    srv, port = start_server()
    failures = []
    try:
        base = f"http://127.0.0.1:{port}"
        with sync_playwright() as pw:
            browser = pw.chromium.launch()

            def new_page(width=390, height=700, dark=False, revisit=False):
                ctx = browser.new_context(
                    viewport={"width": width, "height": height},
                    service_workers="block", timezone_id="Asia/Shanghai", locale="zh-CN")
                seed = (
                    "localStorage.clear();localStorage.setItem('xmguest','1');"
                    "localStorage.setItem('welcomed','1');"
                )
                if dark:
                    seed += "localStorage.setItem('uiTheme','dark');"
                if revisit:
                    seed += "localStorage.setItem('visits','2026-12-20,2026-12-21');"
                ctx.add_init_script(seed)
                page = ctx.new_page()
                errors = []
                page.on("pageerror", lambda e: errors.append(str(e)))
                page.goto(base + "/", wait_until="domcontentloaded")
                page.wait_for_timeout(1200)
                return ctx, page, errors

            # 1) 320px 游客首屏：表单不占位，宫格提前；封面透明说明生日门槛。
            ctx, page, errors = new_page(width=320, height=568)
            st = page.evaluate(AUDIT)
            print("initial-320", json.dumps(st, ensure_ascii=False))
            if errors:
                failures.append(f"首屏 JS错误：{errors[:2]}")
            if not st["askHidden"] or st["formTextVisible"]:
                failures.append(f"生辰表单未默认收起：{st}")
            if st["label"] != "拆开今天的小礼物" or st["sub"] != "第一次要先写下生日":
                failures.append(f"初始封面文案错误：{st['label']} / {st['sub']}")
            if st["aria"] != "展开生日表单，准备拆开今日礼物":
                failures.append(f"初始封面 aria 未说明下一步：{st['aria']}")
            if st["expanded"] != "false" or st["controls"] != "dailyAsk":
                failures.append(f"初始封面披露可访问性缺失：{st['expanded']} {st['controls']}")
            if not st["grid"] or st["grid"]["y"] > 390 or (st["gridGap"] or 999) > 180:
                failures.append(f"收起态功能宫格未明显提前：grid={st['grid']} gap={st['gridGap']}")
            if st["ox"] > 0:
                failures.append(f"收起态横向溢出 {st['ox']}")

            # 2) 第一次点封面：只展开表单，不拆通版；聚焦、触控与文案正确。
            page.click("#dailyCover")
            page.wait_for_timeout(500)
            st = page.evaluate(AUDIT)
            print("opened-320", json.dumps(st, ensure_ascii=False))
            if st["askHidden"] or not st["formTextVisible"]:
                failures.append(f"点封面后表单未展开：{st}")
            if st["focus"] != "y":
                failures.append(f"展开后焦点未进年份：{st['focus']}")
            if st["label"] != "填好生日，拆开今天" or st["sub"] != "填完就能拆":
                failures.append(f"展开态封面文案错误：{st['label']} / {st['sub']}")
            if st["expanded"] != "true" or st["controls"] != "dailyAsk":
                failures.append(f"展开态披露可访问性缺失：{st['expanded']} {st['controls']}")
            if st["revealed"] or not st["coverExists"]:
                failures.append(f"空档案误拆通版礼物：{st}")
            if not st["collapse"] or st["collapse"]["h"] < 43.5 or st["collapseTxt"] != "先不填":
                failures.append(f"收起动作缺失或触控不足：{st['collapse']} {st['collapseTxt']}")
            if not st["btn"] or st["btn"]["h"] < 43.5:
                failures.append(f"提交按钮触控不足：{st['btn']}")
            if st["ox"] > 0:
                failures.append(f"展开态横向溢出 {st['ox']}")

            # 3) 先不填：可逆收起，焦点回封面；重开后仍可填写。
            page.click(".da-collapse")
            page.wait_for_timeout(250)
            st = page.evaluate(AUDIT)
            print("collapsed-320", json.dumps(st, ensure_ascii=False))
            if not st["askHidden"] or st["focus"] != "dailyCover":
                failures.append(f"先不填未收起或焦点未回封面：{st}")
            if st["label"] != "拆开今天的小礼物" or st["sub"] != "第一次要先写下生日":
                failures.append(f"收起态封面文案未复位：{st['label']} / {st['sub']}")
            page.keyboard.press("Enter")
            page.wait_for_timeout(350)
            st = page.evaluate(AUDIT)
            print("keyboard-open-320", json.dumps(st, ensure_ascii=False))
            if st["askHidden"] or st["focus"] != "y":
                failures.append(f"键盘 Enter 未展开/聚焦：{st}")

            # 未建档同步不得把用户刚展开的表单收回去。
            page.evaluate("() => window.__syncDailyAsk && window.__syncDailyAsk()")
            page.wait_for_timeout(120)
            st = page.evaluate(AUDIT)
            print("sync-open-320", json.dumps(st, ensure_ascii=False))
            if st["askHidden"]:
                failures.append(f"未建档同步误收起已展开表单：{st}")

            # 4) 半填仍不拆；补齐后走真实个性化门槛并自拆。
            page.fill("#dailyAsk [data-k='y']", "1990")
            page.click("#dailyCover")
            page.wait_for_timeout(350)
            st = page.evaluate(AUDIT)
            print("partial-320", json.dumps(st, ensure_ascii=False))
            if st["revealed"] or "补完" not in st["toast"]:
                failures.append(f"半填生日误拆或未提示补完：{st}")
            page.fill("#dailyAsk [data-k='m']", "5")
            page.fill("#dailyAsk [data-k='d']", "15")
            page.select_option("#dailyAsk .da-gender", "女")
            page.click("#dailyAsk .da-btn")
            page.wait_for_function("() => !!localStorage.getItem('me')", timeout=10000)
            page.wait_for_timeout(1800)
            st = page.evaluate(AUDIT)
            print("submitted-320", json.dumps(st, ensure_ascii=False))
            if not st["me"] or '"y":1990' not in st["me"] or '"g":"女"' not in st["me"]:
                failures.append(f"提交后档案未正确落盘：{st['me']}")
            if not st["askHidden"] or st["coverExists"] or not st["revealed"]:
                failures.append(f"提交后未收起表单并自拆：{st}")
            ctx.close()

            # 5) 未建档回访：仍不自动摆摊、不降 mini，用户仍需明确表达拆礼物意图。
            ctx, page, errors = new_page(width=390, height=700, revisit=True)
            st = page.evaluate(AUDIT)
            print("revisit-no-birth", json.dumps(st, ensure_ascii=False))
            if errors:
                failures.append(f"未建档回访 JS错误：{errors[:2]}")
            if not st["askHidden"] or st["mini"]:
                failures.append(f"未建档回访披露/封面形态错误：{st}")
            if st["label"] != "拆开今天的小礼物":
                failures.append(f"未建档回访封面被回访文案抢走：{st['label']}")

            # 档案晚到（等价于云端拉回后调用 __syncDailyAsk）：表单收起，
            # 封面也不能继续说“第一次要先写生日”。第二个标签先打开，
            # 避免 context init 脚本在档案写入后再清一次存储。
            page2 = ctx.new_page()
            page2.goto(base + "/", wait_until="domcontentloaded")
            page2.wait_for_timeout(500)
            page.evaluate(
                "() => { localStorage.setItem('me', JSON.stringify({y:1990,m:5,d:15,g:'女'}));"
                " window.__syncDailyAsk(); }")
            page.wait_for_timeout(250)
            st = page.evaluate(AUDIT)
            print("late-birth-sync", json.dumps(st, ensure_ascii=False))
            if (not st["askHidden"] or st["label"] != "点开看看，今天你的玄学搭子运" or
                    st["sub"] != "每天的礼物都不一样" or
                    st["aria"] != "点开查看今日运势" or st["expanded"] is not None or st["controls"] is not None):
                failures.append(f"档案晚到后封面仍停在生日门槛：{st}")

            # 跨 tab 删除/写回档案也走同一披露状态机。
            page2.evaluate("() => localStorage.removeItem('me')")
            page.wait_for_timeout(350)
            st = page.evaluate(AUDIT)
            print("cross-tab-remove", json.dumps(st, ensure_ascii=False))
            if st["sub"] != "第一次要先写下生日" or st["expanded"] != "false":
                failures.append(f"跨 tab 删除档案后封面未回到按需披露：{st}")
            page2.evaluate(
                "() => localStorage.setItem('me', JSON.stringify({y:1990,m:5,d:15,g:'女'}))")
            page.wait_for_timeout(350)
            st = page.evaluate(AUDIT)
            print("cross-tab-write", json.dumps(st, ensure_ascii=False))
            if (st["label"] != "点开看看，今天你的玄学搭子运" or
                    st["sub"] != "每天的礼物都不一样" or st["expanded"] is not None):
                failures.append(f"跨 tab 写全档案后封面未退出生日门槛：{st}")
            page2.close()
            ctx.close()

            # 6) 桌面深色：初始无溢出且表单按需出现。
            ctx, page, errors = new_page(width=1280, height=760, dark=True)
            st = page.evaluate(AUDIT)
            print("desktop-dark-initial", json.dumps(st, ensure_ascii=False))
            if errors:
                failures.append(f"桌面深色 JS错误：{errors[:2]}")
            if not st["askHidden"] or st["ox"] > 0:
                failures.append(f"桌面深色初始状态错误：{st}")
            page.click("#dailyCover")
            page.wait_for_timeout(400)
            st = page.evaluate(AUDIT)
            print("desktop-dark-open", json.dumps(st, ensure_ascii=False))
            if st["askHidden"] or st["ox"] > 0 or st["focus"] != "y":
                failures.append(f"桌面深色展开错误：{st}")
            ctx.close()
            browser.close()

        if failures:
            print("probe_round127_progressive_birth_ask FAIL")
            for f in failures:
                print("-", f)
            return 1
        print("probe_round127_progressive_birth_ask PASS")
        return 0
    finally:
        try:
            srv.terminate()
            srv.wait(timeout=5)
        except Exception:
            try:
                srv.kill()
            except Exception:
                pass


if __name__ == "__main__":
    raise SystemExit(main())
