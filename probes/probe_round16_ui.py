"""R16 真太阳时浏览器闭环回归：候选提示、收据、未解析与自定义经度。"""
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
        print("probe_round16_ui SKIP-ENV: playwright 未安装")
        return 2
    app_port = next((p for p in range(8660, 8680) if free_port(p)), None)
    if app_port is None:
        print("probe_round16_ui SKIP-ENV: 无空闲端口")
        return 2
    env = dict(os.environ)
    env["PYTHONPATH"] = os.pathsep.join([ROOT, os.path.join(ROOT, "src")])
    env["PYTHONIOENCODING"] = "utf-8"
    env["BOOKS_LLM_DISABLE"] = "1"
    srv = subprocess.Popen(
        [sys.executable, "-m", "uvicorn", "web.app:app", "--host", "127.0.0.1",
         "--port", str(app_port), "--log-level", "warning"],
        cwd=ROOT, env=env, stdout=subprocess.DEVNULL, stderr=subprocess.STDOUT)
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
            print("probe_round16_ui SKIP-ENV: 服务未就绪")
            return 2

        with sync_playwright() as pw:
            browser = pw.chromium.launch()
            ctx = browser.new_context(viewport={"width": 390, "height": 667})
            ctx.add_init_script("() => { try { localStorage.setItem('xmguest','1'); } catch(e) {} }")
            page = ctx.new_page()
            errors: list[str] = []
            page.on("pageerror", lambda e: errors.append(str(e)))
            base = f"http://127.0.0.1:{app_port}"
            page.goto(base + "/", wait_until="load")
            page.evaluate("() => localStorage.setItem('xmguest','1')")
            page.reload(wait_until="load")
            page.wait_for_timeout(800)
            page.evaluate("() => window.__dailyCoverCleanup && window.__dailyCoverCleanup()")
            page.evaluate("() => { showView('bazi'); document.getElementById('baziAdvanced').open = true; }")

            if not wait_true(page, "() => document.querySelectorAll('#placeOptions option').length >= 2500", 10000):
                failures.append("离线地名 datalist 未加载到 2500+ 候选")

            # 成都候选：11:15 校正成巳时，收据可见且可展开。
            page.select_option("#gender", "女")
            page.fill("#year", "1990")
            page.fill("#month", "6")
            page.fill("#day", "15")
            page.fill("#hour", "11")
            page.fill("#minute", "15")
            page.fill("#custom_lon", "")
            page.select_option("#tz_offset_hours", "480")
            page.fill("#location", "成都")
            page.wait_for_timeout(200)
            hint = page.locator("#locationHint").inner_text()
            if "已认出" not in hint or "成都" not in hint:
                failures.append(f"候选地名提示未识别：{hint}")
            with page.expect_response(lambda r: r.request.method == "POST" and r.url.rstrip("/").endswith("/api/bazi"), timeout=15000) as resp_info:
                page.click("#submit")
            if not resp_info.value.ok:
                failures.append(f"成都排盘接口失败：{resp_info.value.status}")
            if not wait_true(page, "() => !!document.querySelector('#result .solar-receipt-ok')", 10000):
                failures.append("真太阳时收据未渲染")
            else:
                receipt = page.locator("#result .solar-receipt-ok").inner_text()
                if "细算时辰" not in receipt or "时辰变了" not in receipt:
                    failures.append(f"收据摘要不完整：{receipt[:160]}")
                page.locator("#result .solar-receipt-ok summary").click()
                detail = page.locator("#result .solar-receipt-ok").inner_text()
                if "细算后" not in detail or "经度" not in detail or "均时差" not in detail or "行政区中心近似" not in detail:
                    failures.append(f"收据明细不完整：{detail[:220]}")
                body = page.locator("#result").inner_text()
                if "时辰变了" not in detail or "己巳" not in body and "巳时" not in body:
                    failures.append("结果页未体现成都午时翻巳时")

            # 未识别地名：不挡排盘，但明示未参与校正。
            page.fill("#location", "老家")
            with page.expect_response(lambda r: r.request.method == "POST" and r.url.rstrip("/").endswith("/api/bazi"), timeout=15000):
                page.click("#submit")
            if not wait_true(page, "() => !!document.querySelector('#result .solar-receipt:not(.solar-receipt-ok)')", 10000):
                failures.append("未识别出生地收据未渲染")
            else:
                txt = page.locator("#result .solar-receipt").inner_text()
                if "暂时认不出" not in txt or "直接排" not in txt:
                    failures.append(f"未识别收据文案不对：{txt}")

            # 非法自定义经度：前端就地拦截，不发 API。
            sent = {"n": 0}
            page.on("request", lambda req: sent.__setitem__("n", sent["n"] + 1)
                    if req.method == "POST" and req.url.rstrip("/").endswith("/api/bazi") else None)
            page.fill("#custom_lon", "999")
            page.click("#submit")
            page.wait_for_timeout(600)
            if sent["n"]:
                failures.append("非法自定义经度仍发出排盘请求")
            if not page.evaluate("() => document.getElementById('custom_lon').validity.rangeOverflow"):
                failures.append("非法自定义经度未触发本地范围校验")

            # 纽约自定义经度+UTC-5：收据与海外物理时刻轴都上屏。
            page.fill("#location", "纽约")
            page.fill("#custom_lon", "-74.01")
            page.select_option("#tz_offset_hours", "-300")
            page.fill("#year", "2024")
            page.fill("#month", "2")
            page.fill("#day", "4")
            page.fill("#hour", "4")
            page.fill("#minute", "0")
            with page.expect_response(lambda r: r.request.method == "POST" and r.url.rstrip("/").endswith("/api/bazi"), timeout=15000) as ny_resp:
                page.click("#submit")
            if not ny_resp.value.ok:
                failures.append(f"纽约自定义排盘接口失败：{ny_resp.value.status}")
            else:
                try:
                    ny_json = ny_resp.value.json()
                    ny_render = ny_json.get("paipan", {}).get("render", "")
                    ny_st = ny_json.get("paipan", {}).get("solar_time", {})
                    if not ny_render.startswith("甲辰年 丙寅月"):
                        failures.append(f"纽约自定义结果年月柱不正确：{ny_render}")
                    if ny_st.get("cst") != "2024-02-04 17:00":
                        failures.append(f"纽约物理时刻轴不正确：{ny_st}")
                except Exception as exc:
                    failures.append(f"纽约响应解析失败：{exc}")
            if not wait_true(page, "() => !!document.querySelector('#result .solar-receipt-ok')", 10000):
                failures.append("纽约自定义收据未渲染")

            if errors:
                failures.append("页面 JS 错误：" + " | ".join(errors[:3]))
            browser.close()
    finally:
        srv.terminate()
        try:
            srv.wait(timeout=5)
        except Exception:
            srv.kill()
    if failures:
        print("probe_round16_ui FAIL:")
        for f in failures:
            print(" -", f)
        return 1
    print("probe_round16_ui PASS: 候选提示/收据/未解析/自定义海外闭环全部达标")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
