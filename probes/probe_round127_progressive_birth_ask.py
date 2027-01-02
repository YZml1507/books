#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""R127/R172 渐进式生辰披露回归。

判据：
1. 未建档游客进店后 #dailyAsk 默认不占位；封面主路径直接给通用小签，
   生日是明示的增强旁路而不是第一道门。
2. 拆通用签后出现轻量补生日提示；从提示进入表单不代填、不代交，
   校验/存档/个性化重拉仍完整。
3. 未拆前走生日旁路时，「先看通用小签」必须真的揭示内容；
   档案晚到或跨 tab 删除/写回时，封面状态同步正确。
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
  const cov=q('#dailyCover'), ask=q('#dailyAsk'), grid=q('#funcGrid'), birth=q('#dailyBirthOpen');
  const iso=(()=>{const d=new Date();return d.getFullYear()+'-'+String(d.getMonth()+1).padStart(2,'0')+'-'+String(d.getDate()).padStart(2,'0')})();
  return {
    ox:document.documentElement.scrollWidth-document.documentElement.clientWidth,
    cover:R(cov), ask:R(ask), askHidden:!!(ask&&ask.hidden),
    grid:R(grid), gridGap:(grid&&cov)?+(grid.getBoundingClientRect().y-cov.getBoundingClientRect().bottom).toFixed(1):null,
    label:(q('.daily-cover-label')||{textContent:''}).textContent,
    sub:(q('.daily-cover-subtxt')||{textContent:''}).textContent,
    coverAria:cov?cov.getAttribute('aria-label'):null,
    birth:birth?{...R(birth),hidden:birth.hidden,expanded:birth.getAttribute('aria-expanded'),controls:birth.getAttribute('aria-controls')}:null,
    focus:(document.activeElement&&document.activeElement.dataset)?(document.activeElement.dataset.k||document.activeElement.id):document.activeElement?.id,
    collapse:R(q('.da-collapse')),
    collapseTxt:(q('.da-collapse')||{textContent:''}).textContent.trim(),
    btn:R(q('.da-btn')),
    nudge:!!q('#dailyPersonalize')?.checkVisibility(),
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

            # 1) 320px：表单不占位；封面承诺先看通用签，生日旁路可达。
            ctx, page, errors = new_page(width=320, height=568)
            st = page.evaluate(AUDIT)
            print("initial-320", json.dumps(st, ensure_ascii=False))
            if errors:
                failures.append(f"首屏 JS错误：{errors[:2]}")
            if not st["askHidden"] or st["formTextVisible"]:
                failures.append(f"生辰表单未默认收起：{st}")
            if st["label"] != "先看今天的通用小签" or st["sub"] != "不用生日也能先看 ·":
                failures.append(f"初始封面文案错误：{st['label']} / {st['sub']}")
            if not st["birth"] or st["birth"]["hidden"] or st["birth"]["expanded"] != "false" or st["birth"]["controls"] != "dailyAsk":
                failures.append(f"生日旁路披露可访问性缺失：{st['birth']}")
            if not st["grid"] or st["grid"]["y"] > 390 or (st["gridGap"] or 999) > 180:
                failures.append(f"收起态功能宫格未明显提前：grid={st['grid']} gap={st['gridGap']}")
            if st["ox"] > 0:
                failures.append(f"收起态横向溢出 {st['ox']}")

            # 2) 点主路径：不填生日也直接拆；补生日提示后置出现。
            page.click("#dailyGenericReveal")
            page.wait_for_selector("#dailyPersonalize", timeout=8000)
            st = page.evaluate(AUDIT)
            print("generic-320", json.dumps(st, ensure_ascii=False))
            if st["coverExists"] or not st["revealed"] or st["me"] is not None or not st["nudge"] or not st["askHidden"]:
                failures.append(f"通用签零门槛链路错误：{st}")

            # 3) 从后置提示补生日：聚焦、校验、存档、个性化自拆仍在。
            page.click("#dailyPersonalizeGo")
            page.wait_for_selector("#dailyAsk:not([hidden])", timeout=5000)
            page.wait_for_timeout(250)
            st = page.evaluate(AUDIT)
            print("post-value-ask-320", json.dumps(st, ensure_ascii=False))
            if st["askHidden"] or st["focus"] != "y" or st["collapseTxt"] != "稍后再填":
                failures.append(f"后置生日表单展开/文案错误：{st}")
            if not st["btn"] or st["btn"]["h"] < 43.5:
                failures.append(f"提交按钮触控不足：{st['btn']}")
            page.fill("#dailyAsk [data-k='y']", "1990")
            page.click("#dailyAsk .da-btn")
            page.wait_for_timeout(350)
            st = page.evaluate(AUDIT)
            print("partial-submit-320", json.dumps(st, ensure_ascii=False))
            if st["me"] is not None or not st["toast"]:
                failures.append(f"半填生日疑似落档或未提示：{st}")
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
            if not st["askHidden"] or st["nudge"] or not st["revealed"]:
                failures.append(f"提交后未收起表单/清掉后置提示：{st}")
            if st["ox"] > 0:
                failures.append(f"提交态横向溢出 {st['ox']}")
            ctx.close()

            # 4) 未建档回访：主文案不被回访文案抢走；生日旁路仍是明确选择。
            ctx, page, errors = new_page(width=390, height=700, revisit=True)
            st = page.evaluate(AUDIT)
            print("revisit-no-birth", json.dumps(st, ensure_ascii=False))
            if errors:
                failures.append(f"未建档回访 JS错误：{errors[:2]}")
            if not st["askHidden"] or st["mini"] or st["label"] != "先看今天的通用小签":
                failures.append(f"未建档回访披露/封面形态错误：{st}")
            page.click("#dailyBirthOpen")
            page.wait_for_selector("#dailyAsk:not([hidden])", timeout=5000)
            page.wait_for_timeout(250)
            st = page.evaluate(AUDIT)
            print("revisit-birth-path", json.dumps(st, ensure_ascii=False))
            if st["askHidden"] or not st["coverExists"] or st["focus"] != "y" or st["collapseTxt"] != "先看通用小签":
                failures.append(f"生日旁路展开错误：{st}")
            if not st["birth"] or st["birth"]["expanded"] != "true":
                failures.append(f"生日旁路 expanded 状态错误：{st['birth']}")
            page.click("#dailyAsk .da-collapse")
            page.wait_for_selector("#dailyPersonalize", timeout=8000)
            st = page.evaluate(AUDIT)
            print("skip-to-generic", json.dumps(st, ensure_ascii=False))
            if st["coverExists"] or not st["revealed"] or not st["nudge"] or not st["askHidden"]:
                failures.append(f"先看通用小签未真正揭示内容：{st}")
            ctx.close()

            # 5) 档案晚到/跨 tab 删除写回：封面与生日旁路同步正确。
            ctx, page, errors = new_page(width=390, height=700)
            # 第二个页面必须先开：本 context 的 init script 会 localStorage.clear()，
            # 若在写入档案后才开页，它会先把 me 清掉，removeItem 变成无变化、
            # 永远触发不了跨 tab storage 事件。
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
                    st["sub"] != "每天的礼物都不一样" or not st["birth"] or not st["birth"]["hidden"]):
                failures.append(f"档案晚到后封面仍停在生日旁路：{st}")

            page2.evaluate("() => localStorage.removeItem('me')")
            try:
                page.wait_for_function(
                    "() => document.querySelector('.daily-cover-label') &&"
                    " document.querySelector('.daily-cover-label').textContent === '先看今天的通用小签'",
                    timeout=5000)
            except Exception:
                pass
            st = page.evaluate(AUDIT)
            print("cross-tab-remove", json.dumps(st, ensure_ascii=False))
            if st["label"] != "先看今天的通用小签" or st["sub"] != "不用生日也能先看 ·" or not st["birth"] or st["birth"]["hidden"] or st["birth"]["expanded"] != "false":
                failures.append(f"跨 tab 删除档案后生日旁路未恢复：{st}")
            page2.evaluate(
                "() => localStorage.setItem('me', JSON.stringify({y:1990,m:5,d:15,g:'女'}))")
            try:
                page.wait_for_function(
                    "() => document.querySelector('.daily-cover-label') &&"
                    " document.querySelector('.daily-cover-label').textContent === '点开看看，今天你的玄学搭子运'",
                    timeout=5000)
            except Exception:
                pass
            st = page.evaluate(AUDIT)
            print("cross-tab-write", json.dumps(st, ensure_ascii=False))
            if (st["label"] != "点开看看，今天你的玄学搭子运" or
                    st["sub"] != "每天的礼物都不一样" or not st["birth"] or not st["birth"]["hidden"]):
                failures.append(f"跨 tab 写全档案后封面未退出生日旁路：{st}")
            page2.close()
            ctx.close()

            # 6) 桌面深色：初始无溢出且生日旁路按需出现。
            ctx, page, errors = new_page(width=1280, height=760, dark=True)
            st = page.evaluate(AUDIT)
            print("desktop-dark-initial", json.dumps(st, ensure_ascii=False))
            if errors:
                failures.append(f"桌面深色 JS错误：{errors[:2]}")
            if not st["askHidden"] or st["ox"] > 0:
                failures.append(f"桌面深色初始状态错误：{st}")
            page.click("#dailyBirthOpen")
            page.wait_for_timeout(400)
            st = page.evaluate(AUDIT)
            print("desktop-dark-open", json.dumps(st, ensure_ascii=False))
            if st["askHidden"] or st["ox"] > 0 or st["focus"] != "y":
                failures.append(f"桌面深色生日旁路展开错误：{st}")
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
