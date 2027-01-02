"""probe_round9_mobile_forms.py — 第九轮移动表单减负与就地纠错回归闸。

用户可见口径：
  1. 男/女档案在任何表单回填都不会变空，更不会把男生静默按女盘排。
  2. 五行人格主动填生日测算后接续写档案；默认示例值不污染档案。
  3. 校验失败保留已有结果卡，错误贴字段，折叠 details 自动展开聚焦。
  4. 时辰对照点选后收起；问句/解梦草稿恢复一致；高频表单 CTA 不溢出 390×667。

退出码：0 全绿；1 有回归；2 环境不可用。
"""
from __future__ import annotations

import http.client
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

APP_PORT_CANDIDATES = list(range(8560, 8580))


def free_port(p: int) -> bool:
    with socket.socket() as s:
        return s.connect_ex(("127.0.0.1", p)) != 0


def wait_true(page, js: str, timeout_ms: int = 15000) -> bool:
    deadline = time.time() + timeout_ms / 1000
    while time.time() < deadline:
        try:
            if page.evaluate(js):
                return True
        except Exception:
            pass
        page.wait_for_timeout(200)
    return False


def main() -> int:
    try:
        from playwright.sync_api import sync_playwright
    except ImportError:
        print("probe_round9_mobile_forms SKIP-ENV: playwright 未安装")
        return 2
    app_port = next((p for p in APP_PORT_CANDIDATES if free_port(p)), None)
    if app_port is None:
        print("probe_round9_mobile_forms SKIP-ENV: 无空闲端口")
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
            print("probe_round9_mobile_forms SKIP-ENV: 服务未就绪")
            return 2

        with sync_playwright() as pw:
            browser = pw.chromium.launch()
            ctx = browser.new_context(viewport={"width": 390, "height": 667})
            ctx.add_init_script(
                "() => { try { localStorage.setItem('xmguest','1'); } catch(e) {} }")
            page = ctx.new_page()
            errors: list[str] = []
            page.on("pageerror", lambda e: errors.append(str(e)))
            base = f"http://127.0.0.1:{app_port}"
            page.goto(base + "/", wait_until="load")
            page.evaluate("() => localStorage.setItem('xmguest', '1')")
            page.reload(wait_until="load")
            page.wait_for_timeout(1000)
            page.evaluate("() => window.__dailyCoverCleanup && window.__dailyCoverCleanup()")

            # R74：人格表单出厂为空。空表只选性别不得生成/落档；
            # 用户显式填写真实生日后才允许测算。
            page.evaluate("() => showView('renge')")
            page.select_option('#rg_gender', '女')
            page.click("#rgSubmit")
            page.wait_for_timeout(500)
            if page.evaluate("() => !!document.querySelector('#rgResult .renge-card')"):
                failures.append("五行人格空表仍生成结果")
            if page.evaluate("() => localStorage.getItem('me')") is not None:
                failures.append("五行人格空表污染 me 档案")
            page.fill('#rg_year', '2000')
            page.fill('#rg_month', '6')
            page.fill('#rg_day', '15')
            page.click("#rgSubmit")
            if not wait_true(
                page,
                "() => !!document.querySelector('#rgResult .renge-card')",
                15000):
                failures.append("五行人格显式填写后结果未生成")

            # 男档案 g='m'：所有性别 select 都必须映射成“男”，不能空。
            page.evaluate("""() => {
              localStorage.setItem('me', JSON.stringify({
                y: 1990, m: 5, d: 15, h: 19, g: 'm', n: '阿树', lunar: '农历1990年四月廿一'
              }));
              document.querySelectorAll('[data-touched]').forEach(n => delete n.dataset.touched);
              document.querySelectorAll('[data-me]').forEach(n => delete n.dataset.me);
              ['gender','th_gender','b_gender','hh_a_gender','hh_b_gender','rg_gender','qm_gender']
                .forEach(id => { const n = document.getElementById(id); if (n) n.selectedIndex = 0; });
              _meFillAll();
            }""")
            gender_state = page.evaluate("""() => ['gender','th_gender','b_gender','hh_a_gender','rg_gender']
              .map(id => { const n = document.getElementById(id);
                return { id, value: n.value, index: n.selectedIndex }; })""")
            print("性别回填：", gender_state)
            for row in gender_state:
                if row["value"] != "男" or row["index"] < 0:
                    failures.append(f"男档案回填异常：{row}")

            # 五行人格主动改生日：成功后接续写 me，且不丢既有 h/g/n。
            # 这里专测主动链路；先视为自动开测已发生，避免与在途自动盘抢响应。
            page.evaluate("() => { _rgAutoDone = true; showView('renge'); }")
            page.fill("#rg_year", "1992")
            page.fill("#rg_month", "7")
            page.fill("#rg_day", "16")
            with page.expect_response(
                lambda r: r.request.method == "POST" and r.url.rstrip("/").endswith("/api/bazi"),
                timeout=15000) as _rg_resp_info:
                page.click("#rgSubmit")
            if not _rg_resp_info.value.ok:
                failures.append(f"五行人格主动测算接口失败：{_rg_resp_info.value.status}")
            if not wait_true(
                page,
                "() => { const m = JSON.parse(localStorage.getItem('me') || 'null'); return !!(m && m.y === 1992 && m.m === 7 && m.d === 16); }",
                15000):
                failures.append("五行人格主动测算后未接续写档案")
            if not wait_true(
                page,
                "() => !!document.querySelector('#rgResult .renge-card')",
                15000):
                failures.append("五行人格主动测算未生成")
            me_after = page.evaluate(
                "() => JSON.parse(localStorage.getItem('me') || 'null')")
            if not me_after or [me_after.get("y"), me_after.get("m"), me_after.get("d")] != [1992, 7, 16]:
                failures.append(f"五行人格未写回 me：{me_after}")
            elif me_after.get("g") != "男" or me_after.get("h") != 19 or me_after.get("n") != "阿树" or me_after.get("lunar") is not None:
                failures.append(f"五行人格写回覆盖既有档案键或旧农历标注未清：{me_after}")

            # 桃花：先出完整结果，再改错时辰；旧结果卡保留，错误贴字段。
            page.evaluate("() => showView('taohua')")
            page.click("#thSubmit")
            if not wait_true(
                page,
                "() => !!document.querySelector('#thResult .warm-wrap')",
                15000):
                failures.append("桃花首轮结果未生成")
            # R69：时辰已进选填抽屉；校验测试按真实用户路径先展开。
            page.evaluate("document.querySelector('#thMore').open=true")
            page.fill("#th_hour", "25")
            page.click("#thSubmit")
            page.wait_for_timeout(500)
            th_err = page.evaluate("""() => ({
              warm: document.querySelectorAll('#thResult .warm-wrap').length,
              fail: document.querySelectorAll('#thResult .fail-line').length,
              fieldErr: (document.getElementById('th_hour_err') || {}).textContent || '',
              invalid: document.getElementById('th_hour').getAttribute('aria-invalid'),
              desc: document.getElementById('th_hour').getAttribute('aria-describedby') || ''
            })""")
            print("桃花错误态：", th_err)
            if th_err["warm"] < 1:
                failures.append("桃花校验失败覆盖已有结果卡")
            if th_err["fail"] != 1 or "0–23" not in th_err["fieldErr"]:
                failures.append("桃花校验错误未同时出现在结果顶部和字段旁")
            if th_err["invalid"] != "true" or "th_hour_err" not in th_err["desc"]:
                failures.append("桃花字段错误缺少 aria-invalid/aria-describedby")
            # 输入修正后错误即时清除。
            page.fill("#th_hour", "19")
            page.wait_for_timeout(200)
            if page.evaluate("() => !!document.getElementById('th_hour_err')"):
                failures.append("桃花字段修正后错误未清除")
            if page.evaluate("() => !!document.querySelector('#thResult .fail-line')"):
                failures.append("桃花字段修正后结果顶部错误仍残留")

            # 合婚：错误字段藏在折叠 details 时，自动展开、滚动并聚焦。
            page.evaluate("() => showView('hehun')")
            page.fill('#hh_b_year', '1992')
            page.fill('#hh_b_month', '8')
            page.fill('#hh_b_day', '20')
            # R212：已建档我侧收成摘要；这里按用户“改”路径展开后再选。
            page.evaluate("() => { const d = document.getElementById('hhSelfCompact'); if (d) d.open = true; }")
            page.select_option('#hh_a_gender', '女')
            page.select_option('#hh_b_gender', '男')
            page.click("#hhSubmit")
            if not wait_true(
                page,
                "() => !!document.querySelector('#hhResult .card')",
                15000):
                failures.append("合婚首轮结果未生成")
            page.evaluate("""() => {
              const d = document.getElementById('hh_a_hour').closest('details');
              if (d) d.open = false;
              const h = document.getElementById('hh_a_hour');
              h.value = '25';
              h.dispatchEvent(new Event('input', { bubbles: true }));
            }""")
            page.click("#hhSubmit")
            page.wait_for_timeout(500)
            hh_err = page.evaluate("""() => {
              const h = document.getElementById('hh_a_hour');
              const d = h.closest('details');
              const r = h.getBoundingClientRect();
              return { open: !!(d && d.open), active: document.activeElement && document.activeElement.id,
                visible: r.bottom > 0 && r.top < innerHeight && r.width > 0,
                rect: r.toJSON(), scrollY: scrollY, innerH: innerHeight,
                invalid: h.getAttribute('aria-invalid'), err: !!document.getElementById('hh_a_hour_err'),
                keepCard: !!document.querySelector('#hhResult .card') };
            }""")
            print("合婚折叠错误态：", hh_err)
            if not (hh_err["open"] and hh_err["visible"] and hh_err["invalid"] and hh_err["err"]):
                failures.append(f"合婚折叠错误字段未就地展开可见：{hh_err}")
            if hh_err["active"] != "hh_a_hour":
                failures.append(f"合婚错误字段未聚焦：{hh_err}")
            if not hh_err["keepCard"]:
                failures.append("合婚校验失败覆盖已有结果卡")

            # 「先存 TA」不能假成功：2 月 31 日不落 me:partner。
            page.evaluate("""() => {
              localStorage.removeItem('me:partner');
              document.getElementById('hh_b_month').value = '2';
              document.getElementById('hh_b_day').value = '31';
              ['hh_b_month','hh_b_day'].forEach(id => document.getElementById(id)
                .dispatchEvent(new Event('input', { bubbles: true })));
            }""")
            page.click("#hhSavePartner")
            page.wait_for_timeout(500)
            if page.evaluate("() => localStorage.getItem('me:partner')") is not None:
                failures.append("hhSavePartner 写入 2月31日 脏档")
            if not page.evaluate("() => !!document.getElementById('hh_b_day_err')"):
                failures.append("hhSavePartner 非法日期缺少字段旁错误")

            # 时辰对照点选后收起，不再把提交钮顶出首屏。
            page.evaluate("() => showView('bazi')")
            page.evaluate("document.getElementById('baziAdvanced').open = true")
            page.locator("#hour").scroll_into_view_if_needed()
            page.locator("#hour_cheat summary").click()
            page.locator("#hour_cheat .hour-pick[data-h='19']").click()
            cheat = page.evaluate("""() => {
              const d = document.querySelector('#hour_cheat');
              return { open: d.open, hour: document.getElementById('hour').value };
            }""")
            if cheat["open"] or cheat["hour"] != "19":
                failures.append(f"时辰对照点选后未收起/未填入：{cheat}")

            # 草稿恢复：八字 question 进草稿；解梦恢复后字数条不是 0/400。
            page.evaluate("""() => {
              localStorage.setItem('draft:question', '这段感情值得继续吗');
              localStorage.setItem('draft:dm_text', '梦见回到考场，卷子怎么都写不完');
            }""")
            page.reload(wait_until="load")
            page.wait_for_timeout(900)
            page.evaluate("() => window.__dailyCoverCleanup && window.__dailyCoverCleanup()")
            draft_state = page.evaluate("""() => ({
              q: document.getElementById('question').value,
              dm: document.getElementById('dm_text').value,
              count: document.getElementById('dmCount').textContent
            })""")
            if draft_state["q"] != "这段感情值得继续吗":
                failures.append(f"八字 question 草稿未恢复：{draft_state}")
            if not draft_state["dm"] or draft_state["count"] != str(len(draft_state["dm"])) + "/400":
                failures.append(f"解梦草稿字数条未同步：{draft_state}")

            # 390×667 首屏负担：高频主 CTA 在视口内且无页面横溢。
            for view, sel in [
                ("bazi", "#submit"), ("qiming", "#qmSubmit"),
                ("taohua", "#thSubmit"), ("renge", "#rgSubmit"),
                ("liuyao", "#lySubmit"), ("tarot", "#trQ1")]:
                page.evaluate(
                    f"() => {{ showView('{view}'); scrollTo(0, 0); }}")
                page.wait_for_timeout(160)
                geom = page.evaluate(
                    f"""() => {{ const r = document.querySelector('{sel}').getBoundingClientRect();
                      return {{ bottom: r.bottom, top: r.top,
                        sw: document.documentElement.scrollWidth, vw: innerWidth }}; }}""")
                print(f"{view} CTA：{geom}")
                if geom["bottom"] > 667 or geom["top"] < 0:
                    failures.append(f"{view} 主 CTA 掉出 390×667 首屏：{geom}")
                if geom["sw"] > geom["vw"]:
                    failures.append(f"{view} 页面横向溢出：{geom}")

            # 八字分钟/出生地已收进更多设置，主表单控键数下降。
            if page.evaluate("() => document.getElementById('minute').closest('details').id") != "baziAdvanced":
                failures.append("minute 未收进 baziAdvanced")
            if page.evaluate("() => !!document.getElementById('location').closest('details')"):
                failures.append("location 不应离开主表单（R4939 外部评测裁决）")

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
        print("probe_round9_mobile_forms FAIL")
        for f in failures:
            print(" -", f)
        return 1
    print("probe_round9_mobile_forms PASS: 表单减负、档案连续与就地纠错达标")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
