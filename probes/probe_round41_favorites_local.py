"""probe_round41_favorites_local.py — 第四十一轮公开演示写闸收藏闸。

用户可见口径：
  1. 公网演示写闸下，起名 ♡ 与合婚「存这对」不再落空；动作本机生效。
  2. 提示明说“这台设备”，不再用“只能看不能改/没存上”吓退用户。
  3. 刷新后心水名单与测过的 CP 仍在；× 删除同步摘掉本机镜像。
  4. `local:` id 不打服务端整数 id DELETE API， writable 模式原链路由既有冒烟兜底。
"""
from __future__ import annotations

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
from probes.probe_round29_daily_card import expanded_seed  # noqa: E402


def _mirror(page):
    return page.evaluate(
        "() => JSON.parse(localStorage.getItem('favorites_mirror_v1') || '[]')")


def _toasts(page):
    return page.evaluate(
        "() => Array.from(document.querySelectorAll('.toast-item')).map(n => n.innerText)")


def main() -> int:
    try:
        from playwright.sync_api import sync_playwright
    except ImportError:
        print("probe_round41_favorites_local SKIP-ENV: playwright 未安装")
        return 2
    app_port = next((p for p in range(8785, 8815) if free_port(p)), None)
    if app_port is None:
        print("probe_round41_favorites_local SKIP-ENV: 无空闲端口")
        return 2
    env = dict(os.environ)
    env["PYTHONPATH"] = os.pathsep.join([ROOT, os.path.join(ROOT, "src")])
    env["PYTHONIOENCODING"] = "utf-8"
    env["BOOKS_LLM_DISABLE"] = "1"
    env["BOOKS_WRITE_DISABLE"] = "1"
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
            print("probe_round41_favorites_local SKIP-ENV: 服务未就绪")
            return 2
        base = f"http://127.0.0.1:{app_port}"
        with sync_playwright() as pw:
            browser = pw.chromium.launch()
            ctx = browser.new_context(
                viewport={"width": 390, "height": 844}, service_workers="block")
            ctx.add_init_script(expanded_seed())
            # 读面清空，隔离本地开发库历史行；POST 仍打真实 write-disable 服务，
            # 这样验证的是生产同款 400 兜底而不是假写成功。
            ctx.route("**/api/user/prefs*", lambda route: route.fulfill(
                status=200, content_type="application/json",
                body=json.dumps({"favorites": []}, ensure_ascii=False)))
            page = ctx.new_page()
            errors: list[str] = []
            local_delete_posts: list[str] = []
            page.on("pageerror", lambda e: errors.append(str(e)))
            page.on("request", lambda r: local_delete_posts.append(r.url)
                    if r.method == "DELETE" and "local" in r.url else None)

            # 起名 ♡：演示写闸 400 后本机生效，刷新保留，× 本地摘除。
            page.goto(f"{base}/?view=qiming", wait_until="domcontentloaded")
            page.wait_for_selector("#qmSubmit", timeout=10000)
            page.fill("#qm_surname", "李")
            page.fill("#qm_year", "1990")
            page.fill("#qm_month", "5")
            page.fill("#qm_day", "15")
            page.select_option("#qm_gender", "女")
            page.evaluate("document.querySelector('#qmSubmit').click()")
            page.wait_for_selector("#qmResult .qm-fav", timeout=15000)
            # expanded_seed 为合婚表单预备了一条镜像 CP；本轮先隔离掉，
            # 且只在首次页面上清，不能像 initScript 一样把刷新后的留存也抹掉。
            page.evaluate("localStorage.setItem('favorites_mirror_v1','[]')")
            with page.expect_response(
                    lambda r: "/api/favorites" in r.url and r.request.method == "POST",
                    timeout=10000) as qresp:
                page.evaluate("document.querySelector('#qmResult .qm-fav').click()")
            page.wait_for_timeout(500)
            qm = page.evaluate(r"""() => ({
              status: 0,
              on: document.querySelector('#qmResult .qm-fav')?.classList.contains('on'),
              rowHidden: document.querySelector('#qmFavRow')?.hidden,
              rowText: document.querySelector('#qmFavRow')?.innerText || '',
              mirror: JSON.parse(localStorage.getItem('favorites_mirror_v1') || '[]'),
              toasts: Array.from(document.querySelectorAll('.toast-item')).map(n => n.innerText)
            })""")
            qm["status"] = qresp.value.status
            print("qiming local favorite", json.dumps(qm, ensure_ascii=False))
            qitems = [f for f in qm["mirror"] if f.get("type") == "qiming"]
            if qm["status"] != 400 or not qm["on"] or qm["rowHidden"] or not qitems:
                failures.append(f"起名演示写闸本地收藏未生效：{qm}")
            if not qitems or not str(qitems[0].get("id", "")).startswith("local:qiming:"):
                failures.append(f"起名本地收藏 id 不是稳定 local id：{qitems}")
            if not any("这台设备" in t for t in qm["toasts"]) or \
                    any("只能看不能改" in t or "没收进" in t for t in qm["toasts"]):
                failures.append(f"起名本地收藏提示错误：{qm['toasts']}")

            page.reload(wait_until="domcontentloaded")
            page.wait_for_timeout(1000)
            qreload = page.evaluate(r"""() => ({
              hidden: document.querySelector('#qmFavRow')?.hidden,
              text: document.querySelector('#qmFavRow')?.innerText || '',
              mirror: JSON.parse(localStorage.getItem('favorites_mirror_v1') || '[]')
            })""")
            print("qiming favorite reload", json.dumps(qreload, ensure_ascii=False))
            if qreload["hidden"] or "心水名单" not in qreload["text"] or \
                    not [f for f in qreload["mirror"] if f.get("type") == "qiming"]:
                failures.append(f"起名本地收藏刷新后未保留：{qreload}")
            page.evaluate("document.querySelector('#qmFavRow [data-qm-fav-del]').click()")
            page.wait_for_timeout(350)
            qdel = page.evaluate(r"""() => ({
              hidden: document.querySelector('#qmFavRow')?.hidden,
              mirror: JSON.parse(localStorage.getItem('favorites_mirror_v1') || '[]')
            })""")
            print("qiming favorite delete", json.dumps(qdel, ensure_ascii=False))
            if [f for f in qdel["mirror"] if f.get("type") == "qiming"] or not qdel["hidden"]:
                failures.append(f"起名本地收藏删除未闭环：{qdel}")

            # 合婚存这对：演示写闸 400 后本机生效，刷新保留，chip 可回填，× 本地摘除。
            page.goto(f"{base}/?view=hehun", wait_until="domcontentloaded")
            page.wait_for_selector("#hhSubmit", timeout=10000)
            page.fill("#hh_b_year", "1992")
            page.fill("#hh_b_month", "8")
            page.fill("#hh_b_day", "20")
            # R212：我侧已按档案收起；点改展开后再做完整编辑态回归。
            page.evaluate("() => { const d = document.getElementById('hhSelfCompact'); if (d) d.open = true; }")
            page.select_option("#hh_a_gender", "女")
            page.select_option("#hh_b_gender", "男")
            page.evaluate("document.querySelector('#hhSubmit').click()")
            page.wait_for_selector("#hhSavePair", timeout=15000)
            with page.expect_response(
                    lambda r: "/api/favorites" in r.url and r.request.method == "POST",
                    timeout=10000) as hresp:
                page.evaluate("document.querySelector('#hhSavePair').click()")
            page.wait_for_timeout(650)
            hh = page.evaluate(r"""() => ({
              rowHidden: document.querySelector('#hhFavRow')?.hidden,
              rowText: document.querySelector('#hhFavRow')?.innerText || '',
              mirror: JSON.parse(localStorage.getItem('favorites_mirror_v1') || '[]'),
              toasts: Array.from(document.querySelectorAll('.toast-item')).map(n => n.innerText)
            })""")
            hh["status"] = hresp.value.status
            print("hehun local favorite", json.dumps(hh, ensure_ascii=False))
            hitems = [f for f in hh["mirror"] if f.get("type") == "hehun"]
            if hh["status"] != 400 or hh["rowHidden"] or not hitems:
                failures.append(f"合婚演示写闸本地收藏未生效：{hh}")
            if not hitems or not str(hitems[0].get("id", "")).startswith("local:hehun:"):
                failures.append(f"合婚本地收藏 id 不是稳定 local id：{hitems}")
            if not any("这台设备" in t for t in hh["toasts"]) or \
                    any("只能看不能改" in t or "没存上" in t for t in hh["toasts"]):
                failures.append(f"合婚本地收藏提示错误：{hh['toasts']}")

            page.reload(wait_until="domcontentloaded")
            page.wait_for_timeout(1100)
            hreload = page.evaluate(r"""() => ({
              hidden: document.querySelector('#hhFavRow')?.hidden,
              text: document.querySelector('#hhFavRow')?.innerText || '',
              chip: !!document.querySelector('#hhFavRow [data-hh-fav]'),
              mirror: JSON.parse(localStorage.getItem('favorites_mirror_v1') || '[]')
            })""")
            print("hehun favorite reload", json.dumps(hreload, ensure_ascii=False))
            if hreload["hidden"] or "测过的 CP" not in hreload["text"] or not hreload["chip"] or \
                    not [f for f in hreload["mirror"] if f.get("type") == "hehun"]:
                failures.append(f"合婚本地收藏刷新后未保留：{hreload}")

            # chip 本体仍是原来的回填+直接合婚链路。
            with page.expect_response(
                    lambda r: "/api/hehun" in r.url and r.request.method == "POST",
                    timeout=10000):
                page.evaluate("document.querySelector('#hhFavRow [data-hh-fav]').click()")
            page.wait_for_selector("#hhResult .hh-gauge", timeout=15000)
            page.wait_for_timeout(200)
            page.evaluate("document.querySelector('#hhFavRow [data-hh-fav-del]').click()")
            page.wait_for_timeout(350)
            hdel = page.evaluate(r"""() => ({
              hidden: document.querySelector('#hhFavRow')?.hidden,
              mirror: JSON.parse(localStorage.getItem('favorites_mirror_v1') || '[]')
            })""")
            print("hehun favorite delete", json.dumps(hdel, ensure_ascii=False))
            if [f for f in hdel["mirror"] if f.get("type") == "hehun"] or not hdel["hidden"]:
                failures.append(f"合婚本地收藏删除未闭环：{hdel}")

            if local_delete_posts:
                failures.append(f"local 收藏误打服务端 DELETE：{local_delete_posts}")
            if errors:
                failures.append(f"浏览器 JS 错误：{errors}")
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
        print("probe_round41_favorites_local FAIL")
        for f in failures:
            print(" -", f)
        return 1
    print("probe_round41_favorites_local PASS")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
