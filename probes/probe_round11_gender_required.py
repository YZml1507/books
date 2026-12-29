"""probe_round11_gender_required.py — 第十一轮首次使用与性别显式选择回归闸。

用户可见口径：
  1. 排盘性别不再带静默默认值；未选时不会发起排盘请求，错误贴在字段旁。
  2. 后端缺省 gender 也不再默默按男/女排，直接给中文 400。
  3. 旧档案 m/f 仍能正确回填；新写入统一为中文“男/女”。
  4. dailyAsk 年月日有时常驻小标签，性别未选不落档案。
  5. 首访登录墙先说明不用注册也能玩什么，注册只用于同步。

退出码：0 全绿；1 有回归；2 环境不可用。
"""
from __future__ import annotations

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

APP_PORT_CANDIDATES = list(range(8600, 8620))


def free_port(p: int) -> bool:
    with socket.socket() as s:
        return s.connect_ex(("127.0.0.1", p)) != 0


def wait_true(page, js: str, timeout_ms: int = 12000) -> bool:
    deadline = time.time() + timeout_ms / 1000
    while time.time() < deadline:
        try:
            if page.evaluate(js):
                return True
        except Exception:
            pass
        page.wait_for_timeout(200)
    return False


def post_json(port: int, path: str, payload: dict) -> tuple[int, dict]:
    conn = http.client.HTTPConnection("127.0.0.1", port, timeout=8)
    body = json.dumps(payload, ensure_ascii=False)
    conn.request("POST", path, body=body.encode("utf-8"), headers={
        "Content-Type": "application/json"})
    resp = conn.getresponse()
    raw = resp.read().decode("utf-8", "replace")
    try:
        data = json.loads(raw)
    except Exception:
        data = {"raw": raw}
    conn.close()
    return resp.status, data


def main() -> int:
    try:
        from playwright.sync_api import sync_playwright
    except ImportError:
        print("probe_round11_gender_required SKIP-ENV: playwright 未安装")
        return 2
    app_port = next((p for p in APP_PORT_CANDIDATES if free_port(p)), None)
    if app_port is None:
        print("probe_round11_gender_required SKIP-ENV: 无空闲端口")
        return 2

    env = dict(os.environ)
    env["PYTHONPATH"] = os.pathsep.join([ROOT, os.path.join(ROOT, "src")])
    env["PYTHONIOENCODING"] = "utf-8"
    env["BOOKS_LLM_DISABLE"] = "1"
    env["BOOKS_PAIPAN_HISTORY_DISABLE"] = "1"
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
            print("probe_round11_gender_required SKIP-ENV: 服务未就绪")
            return 2

        # 后端契约：省略性别不再是“默认男”，必须中文 400。
        status, body = post_json(app_port, "/api/bazi", {
            "year": 1990, "month": 5, "day": 15, "hour": 10})
        print("bazi 缺性别后端：", status, body)
        if status != 400 or "性别" not in str(body.get("detail", "")):
            failures.append(f"bazi 缺省性别未拒绝：{status} {body}")
        status, body = post_json(app_port, "/api/hehun", {
            "a_year": 1990, "a_month": 5, "a_day": 15, "a_hour": 10,
            "b_year": 1992, "b_month": 8, "b_day": 20, "b_hour": 14})
        print("hehun 缺性别后端：", status, body)
        if status != 400 or "性别" not in str(body.get("detail", "")):
            failures.append(f"hehun 缺省性别未拒绝：{status} {body}")

        with sync_playwright() as pw:
            browser = pw.chromium.launch()
            base = f"http://127.0.0.1:{app_port}"

            # 首访登录墙：先有看得见的价值说明，再决定登不登。
            first_ctx = browser.new_context(viewport={"width": 390, "height": 667})
            first_page = first_ctx.new_page()
            first_page.goto(base + "/", wait_until="load")
            first_page.wait_for_timeout(800)
            wall = first_page.evaluate("""() => ({
              hidden: document.getElementById('authWall').hidden,
              value: (document.querySelector('.auth-value') || {}).textContent || '',
              browse: (document.getElementById('acctGuest') || {}).textContent || '',
              fPressed: document.getElementById('acctGF').getAttribute('aria-pressed'),
              mPressed: document.getElementById('acctGM').getAttribute('aria-pressed')
            })""")
            print("首访登录墙：", wall)
            if wall["hidden"] or wall["value"] or "先进铺逛逛" not in wall["browse"]:
                failures.append(f"首访解释块/游客入口异常：{wall}")
            if wall["fPressed"] != "false" or wall["mPressed"] != "false":
                failures.append(f"注册性别仍带默认：{wall}")
            first_ctx.close()

            ctx = browser.new_context(viewport={"width": 390, "height": 667})
            ctx.add_init_script(
                "() => { try { localStorage.setItem('xmguest','1'); } catch(e) {} }")
            page = ctx.new_page()
            errors: list[str] = []
            page.on("pageerror", lambda e: errors.append(str(e)))
            api_posts: list[str] = []
            page.on("request", lambda req: api_posts.append(req.url) if req.method == "POST" else None)
            page.goto(base + "/", wait_until="load")
            page.evaluate("() => localStorage.setItem('xmguest', '1')")
            page.reload(wait_until="load")
            page.wait_for_timeout(900)
            page.evaluate("() => window.__dailyCoverCleanup && window.__dailyCoverCleanup()")

            # 主性别控件首轮必须为空占位；未选性别点排盘不发请求，错误贴字段。
            initial = page.evaluate("""() => ['gender','qm_gender','th_gender','hh_a_gender','hh_b_gender','b_gender','rg_gender']
              .map(id => { const n = document.getElementById(id); return n ? {
                id, value: n.value, index: n.selectedIndex,
                placeholderDisabled: !!(n.options[0] && n.options[0].disabled),
                labels: (n.closest('.field')?.querySelector('label') || {}).textContent || ''
              } : {id, missing:true}; })""")
            print("性别初始态：", initial)
            for row in initial:
                if row.get("missing") or row["value"] != "" or row["index"] != 0 or not row["placeholderDisabled"]:
                    failures.append(f"性别占位初始态异常：{row}")

            page.evaluate("() => showView('bazi')")
            page.fill('#year', '1990')
            page.fill('#month', '5')
            page.fill('#day', '15')
            before_posts = len(api_posts)
            page.click("#submit")
            page.wait_for_timeout(600)
            bazi_block = page.evaluate("""() => ({
              posts: 0,
              err: (document.getElementById('gender_err') || {}).textContent || '',
              invalid: document.getElementById('gender').getAttribute('aria-invalid'),
              plate: !!document.querySelector('#result .bazi-plate')
            })""")
            bazi_block["posts"] = len(api_posts) - before_posts
            print("未选性别提交：", bazi_block)
            if bazi_block["posts"] != 0 or "大运顺逆" not in bazi_block["err"] or bazi_block["invalid"] != "true" or bazi_block["plate"]:
                failures.append(f"未选性别仍发起/生成排盘：{bazi_block}")

            page.select_option("#gender", "女")
            page.click("#submit")
            if not wait_true(page, "() => !!document.querySelector('#result .bazi-plate')", 15000):
                failures.append("显式选择女后排盘未生成")
            if not any("/api/bazi" in u for u in api_posts):
                failures.append("显式选择女后未见 /api/bazi 请求")

            # 旧档案 m/f 仍能映射；主动成功后新档案统一中文。
            page.evaluate("""() => {
              localStorage.setItem('me', JSON.stringify({y:1990,m:5,d:15,h:19,g:'m'}));
              document.querySelectorAll('[data-touched]').forEach(n => delete n.dataset.touched);
              document.querySelectorAll('[data-me]').forEach(n => delete n.dataset.me);
              ['gender','rg_gender','th_gender','hh_a_gender','hh_b_gender','b_gender','qm_gender']
                .forEach(id => { const n = document.getElementById(id); if (n) n.selectedIndex = 0; });
              _meFillAll();
            }""")
            backfill = page.evaluate("""() => ({
              main: document.getElementById('gender').value,
              rg: document.getElementById('rg_gender').value,
              th: document.getElementById('th_gender').value
            })""")
            print("旧档案回填：", backfill)
            if any(v != "男" for v in backfill.values()):
                failures.append(f"旧 m 档案未正确映射为男：{backfill}")
            page.evaluate("() => showView('renge')")
            page.fill("#rg_year", "1992")
            page.fill("#rg_month", "7")
            page.fill("#rg_day", "16")
            page.click("#rgSubmit")
            if not wait_true(
                page,
                "() => { const m = JSON.parse(localStorage.getItem('me') || 'null'); return !!(m && m.y === 1992 && m.m === 7 && m.d === 16); }",
                15000):
                failures.append("五行人格主动改生日后未接续写档案")
            if not wait_true(page, "() => !!document.querySelector('#rgResult .renge-card')", 15000):
                failures.append("五行人格显式性别后未生成")
            me_now = page.evaluate("() => JSON.parse(localStorage.getItem('me') || 'null')")
            if not me_now or me_now.get("g") != "男":
                failures.append(f"新档案性别未统一为中文：{me_now}")

            # 合婚：任一性别未选都前端拦截；显式选择后可走通。
            # 先清空档案——否则 me.g 会按设计自动回填“我的性别”，
            # 测不到真实的首用空态。
            page.evaluate("""() => {
              localStorage.removeItem('me');
              if (window.__meSessionMap) delete window.__meSessionMap.me;
            }""")
            page.reload(wait_until="load")
            page.wait_for_timeout(800)
            page.evaluate("() => window.__dailyCoverCleanup && window.__dailyCoverCleanup()")
            page.evaluate("() => showView('hehun')")
            page.evaluate("""() => {
              const vals = {hh_a_year:'1990',hh_a_month:'5',hh_a_day:'15',
                            hh_b_year:'1992',hh_b_month:'8',hh_b_day:'20'};
              Object.entries(vals).forEach(([id, v]) => {
                const n = document.getElementById(id); n.value = v;
                n.dispatchEvent(new Event('input', {bubbles:true}));
              });
              ['hh_a_gender','hh_b_gender'].forEach(id => {
                const n = document.getElementById(id); n.selectedIndex = 0;
                delete n.dataset.me; delete n.dataset.touched;
              });
            }""")
            page.evaluate("""() => {
              window.__probeHhClicks = 0;
              document.getElementById('hhSubmit').addEventListener('click', function () {
                window.__probeHhClicks += 1;
              }, true);
            }""")
            before_posts = len(api_posts)
            page.click("#hhSubmit")
            page.wait_for_timeout(500)
            hh_block = page.evaluate("""() => ({
              posts: 0,
              err: (document.getElementById('hh_a_gender_err') || {}).textContent || '',
              errNode: !!document.getElementById('hh_a_gender_err'),
              clicks: window.__probeHhClicks,
              active: document.querySelector('.view.active')?.id,
              vals: {
                ag: document.getElementById('hh_a_gender').value,
                bg: document.getElementById('hh_b_gender').value,
                ai: document.getElementById('hh_a_gender').selectedIndex,
                bi: document.getElementById('hh_b_gender').selectedIndex,
                ay: document.getElementById('hh_a_year').value,
                by: document.getElementById('hh_b_year').value
              },
              invalid: document.getElementById('hh_a_gender').getAttribute('aria-invalid'),
              card: !!document.querySelector('#hhResult .card')
            })""")
            hh_block["posts"] = len(api_posts) - before_posts
            print("合婚未选性别：", hh_block)
            if hh_block["posts"] != 0 or "大运顺逆" not in hh_block["err"] or hh_block["card"]:
                failures.append(f"合婚缺性别未拦截：{hh_block}")
            page.select_option("#hh_a_gender", "女")
            page.select_option("#hh_b_gender", "男")
            page.click("#hhSubmit")
            if not wait_true(page, "() => !!document.querySelector('#hhResult .card')", 15000):
                failures.append("合婚显式性别后未生成")

            # dailyAsk：年月日有时常驻标签；只填生日不选性别不落档案。
            page.evaluate("""() => {
              localStorage.removeItem('me');
              if (window.__meSessionMap) delete window.__meSessionMap.me;
              showView('home');
              const ask = document.getElementById('dailyAsk');
              if (ask) ask.hidden = false;
            }""")
            da = page.evaluate("""() => [...document.querySelectorAll('#dailyAsk .da-cell')].map(x => ({
              label: (x.querySelector('span') || {}).textContent || '',
              key: (x.querySelector('input') || {}).dataset?.k || '',
              ph: (x.querySelector('input') || {}).placeholder || ''
            }))""")
            print("dailyAsk 标签：", da)
            labels = [x["label"] for x in da]
            if labels[:3] != ["年", "月", "日"]:
                failures.append(f"dailyAsk 缺少常驻年月日标签：{da}")
            before_posts = len(api_posts)
            for key, value in (("y", "1991"), ("m", "4"), ("d", "4")):
                page.fill(f"#dailyAsk [data-k='{key}']", value)
            page.click("#dailyAsk .da-btn")
            page.wait_for_timeout(500)
            da_block = page.evaluate("""() => ({
              posts: 0,
              me: localStorage.getItem('me'),
              err: (document.querySelector("#dailyAsk [data-k='g']") || {}).getAttribute
                ? document.querySelector("#dailyAsk [data-k='g']").getAttribute('aria-invalid') : '',
              toast: [...document.querySelectorAll('.toast-item')].map(x => x.textContent).join('|')
            })""")
            da_block["posts"] = len(api_posts) - before_posts
            print("dailyAsk 未选性别：", da_block)
            if (da_block["posts"] != 0 or da_block["me"] is not None
                    or da_block["err"] != "true" or "大运顺逆" not in da_block["toast"]):
                failures.append(f"dailyAsk 缺性别仍落档/未贴错：{da_block}")

            if errors:
                failures.append("页面 JS 错误：" + " | ".join(errors[:3]))
            ctx.close()
            browser.close()
    finally:
        srv.terminate()
        try:
            srv.wait(timeout=5)
        except subprocess.TimeoutExpired:
            srv.kill()

    if failures:
        print("probe_round11_gender_required FAIL")
        for f in failures:
            print(" -", f)
        return 1
    print("probe_round11_gender_required PASS: 性别显式必选、旧值映射与首访简洁入口达标")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
