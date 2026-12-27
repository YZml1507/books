"""probe_round12_paipan_boundaries.py — 第十二轮排盘正确性回归闸。

覆盖：
  1. 晚子时 23 点日柱不换、时柱按次日日干连续起算。
  2. 未知时辰只按年/月/日三柱进五行/十神/地支/起名；交节日强制提示。
  3. 算命 prompt 不抹掉已知时辰，农历闰月带「闰」。
  4. 合婚大运应期甲乙互换对称；起运公历年按真实日期换算。
  5. 立春界流年、夏令时 0 点、腊月立春后双口径提示、K 线晚年续运。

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
from datetime import datetime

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


def post_json(port: int, path: str, payload: dict) -> tuple[int, dict]:
    conn = http.client.HTTPConnection("127.0.0.1", port, timeout=10)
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


def main() -> int:
    failures: list[str] = []

    # 纯坐标层：立春前流年、交节边界、K 线晚年续运。
    try:
        from guji.bazi import compute, term_time, _jie_time
        from guji.bazi_calc import _yearly_block, calc_kline
        from datetime import timedelta

        b0 = compute(1990, 5, 15, 10, "男")
        yb = _yearly_block(b0, now=datetime(2026, 1, 15, 12))
        print("立春前流年：", yb and (yb.get("ganzhi"), yb.get("liunian_year"), yb.get("note")))
        if not yb or yb.get("ganzhi") != "乙巳" or yb.get("liunian_year") != 2025:
            failures.append(f"立春前流年未按立春界：{yb}")

        lt = term_time(2024, "立春") + timedelta(hours=8)
        before = _jie_time(lt, 2024, after=False)
        print("精确交节逆排边界：", lt, before)
        if before != lt:
            failures.append(f"精确交节逆排仍跳上一节：{before} != {lt}")

        mz = compute(2024, 3, 20, 11, "男", minute=5)
        print("春分中气边界警示：", mz.warn)
        if any("春分" in w and "月柱" in w for w in mz.warn):
            failures.append(f"中气春分仍误报月柱/年柱边界：{mz.warn}")

        kb = compute(1990, 1, 7, 12, "男")
        candles = (calc_kline(kb, 1990) or {}).get("candles") or []
        late = [(c.get("age"), c.get("dayun")) for c in candles[80:82]]
        print("K线 80/81 岁大运：", late)
        if len(late) != 2 or late[0][1] == late[1][1]:
            failures.append(f"K线 81 岁仍复用第 8 运：{late}")
    except Exception as exc:
        failures.append(f"纯坐标层检查异常：{exc}")

    try:
        from playwright.sync_api import sync_playwright
    except ImportError:
        print("probe_round12_paipan_boundaries SKIP-ENV: playwright 未安装")
        return 2
    app_port = next((p for p in range(8620, 8640) if free_port(p)), None)
    if app_port is None:
        print("probe_round12_paipan_boundaries SKIP-ENV: 无空闲端口")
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
            print("probe_round12_paipan_boundaries SKIP-ENV: 服务未就绪")
            return 2

        # 1) 晚子时连续时序。
        rows = []
        for y, m, d, h in ((2024, 5, 1, 22), (2024, 5, 1, 23), (2024, 5, 2, 0)):
            st, body = post_json(app_port, "/api/bazi", {
                "year": y, "month": m, "day": d, "hour": h, "gender": "男"})
            render = (body.get("paipan") or {}).get("render", "")
            rows.append((st, render.split()[3] if len(render.split()) >= 4 else render,
                         (body.get("paipan") or {}).get("warn") or []))
        print("晚子时连续时序：", rows)
        got = [r[1] for r in rows]
        if got[:3] != ["丁亥时", "戊子时", "戊子时"]:
            failures.append(f"晚子时连续时序错误：{got}")
        if "次日子时" not in "；".join(rows[1][2]):
            failures.append(f"晚子时口径提示缺失：{rows[1][2]}")

        # 2) 未知时辰三柱闭环。
        st, unk = post_json(app_port, "/api/bazi", {
            "year": 1992, "month": 11, "day": 8, "hour": 12,
            "hour_known": False, "gender": "女"})
        fe = ((unk.get("calc") or {}).get("five_elements") or {})
        rels = (unk.get("calc") or {}).get("relations") or []
        warm0 = (((unk.get("warm") or {}).get("reply") or [""])[0])
        print("未知时辰三柱：", st, fe, rels, warm0)
        if (st != 200 or "火" not in (fe.get("missing") or [])
                or any("时支" in str(r) for r in rels)
                or len((unk.get("paipan") or {}).get("nayin") or []) != 3
                or "三柱" not in warm0):
            failures.append(f"未知时辰仍被假午时污染：{st} {fe} {rels} {warm0}")

        st, bd = post_json(app_port, "/api/bazi", {
            "year": 1990, "month": 2, "day": 4, "hour": 12,
            "hour_known": False, "gender": "男"})
        warns = (bd.get("paipan") or {}).get("warn") or []
        warm0 = (((bd.get("warm") or {}).get("reply") or [""])[0])
        print("未知时辰交节日：", warns, warm0)
        if (not any("交节日" in w and "年柱" in w for w in warns)
                or "补时辰" not in warm0):
            failures.append(f"未知时辰交节日未强制提示：{warns} {warm0}")

        st, qm = post_json(app_port, "/api/qiming", {
            "surname": "林", "year": 1992, "month": 11, "day": 8,
            "hour": 12, "hour_known": False, "gender": "女"})
        qfe = qm.get("five_elements") or {}
        qsum = qm.get("summary") or ""
        qrender = ((qm.get("bazi") or {}).get("render") or "")
        print("起名三柱：", st, qfe, qsum[:100], qrender.splitlines()[0] if qrender else "")
        if (st != 200 or "火" not in (qfe.get("missing") or [])
                or "戊午" in qsum or "戊午" in qrender or "时辰未知" not in qsum):
            failures.append(f"起名仍按假午时/外露占位柱：{qfe} {qsum} {qrender}")

        # 3) 合婚应期对称。
        base = {"a_year": 1990, "a_month": 5, "a_day": 15, "a_hour": 10,
                "a_gender": "男", "b_year": 1992, "b_month": 8,
                "b_day": 20, "b_hour": 14, "b_gender": "女"}
        swap = {"a_year": 1992, "a_month": 8, "a_day": 20, "a_hour": 14,
                "a_gender": "女", "b_year": 1990, "b_month": 5,
                "b_day": 15, "b_hour": 10, "b_gender": "男"}
        _, ha = post_json(app_port, "/api/hehun", base)
        _, hb = post_json(app_port, "/api/hehun", swap)
        sa = [(d.get("year_start"), d.get("relation")) for d in ha.get("dayun_hits") or []]
        sb = [(d.get("year_start"), d.get("relation")) for d in hb.get("dayun_hits") or []]
        print("合婚大运对称：", sa, sb)
        if not sa or sa != sb:
            failures.append(f"合婚大运甲乙互换不对称：{sa} vs {sb}")

        _, hu = post_json(app_port, "/api/hehun", {
            "a_year": 1990, "a_month": 5, "a_day": 15, "a_hour": 10,
            "a_gender": "男", "b_year": 1992, "b_month": 8,
            "b_day": 20, "b_hour": 12, "b_hour_known": False,
            "b_gender": "女"})
        brender = ((hu.get("b_bazi") or {}).get("render") or "")
        print("合婚未知时辰四柱：", brender)
        if "时辰未知" not in brender or "戊午时" in brender:
            failures.append(f"合婚未知时辰仍外露占位午时：{brender}")

        # 4) 起运公历年按真实出生日期。
        st, life = post_json(app_port, "/api/bazi", {
            "year": 1990, "month": 1, "day": 7, "hour": 12,
            "gender": "男", "scope": "life"})
        lifecalc = life.get("calc") or {}
        first = ((lifecalc.get("dayun") or [{}])[0])
        print("起运首步：", first, lifecalc.get("qi_yun_date"))
        if (first.get("year_start") != 1990
                or lifecalc.get("qi_yun_date") != "1990-07-14"):
            failures.append(
                f"起运公历日期/年份仍按出生年粗算：{first} "
                f"{lifecalc.get('qi_yun_date')}")
        st, ulife = post_json(app_port, "/api/bazi", {
            "year": 1990, "month": 1, "day": 7, "hour": 12,
            "hour_known": False, "gender": "男", "scope": "life"})
        if (ulife.get("calc") or {}).get("qi_yun_date") is not None:
            failures.append("未知时辰仍把占位正午起运日写成精确日期")

        # 5) 夏令时 0 点与腊月立春后提示。
        st, dst = post_json(app_port, "/api/bazi", {
            "year": 1986, "month": 6, "day": 1, "hour": 0, "gender": "男"})
        dw = "；".join((dst.get("paipan") or {}).get("warn") or [])
        print("夏令时 0 点提示：", dw)
        if "时柱也可能是 戊子" in dw or "日柱要核对前一天" not in dw:
            failures.append(f"夏令时 0 点提示仍无效：{dw}")
        st, lc = post_json(app_port, "/api/bazi", {
            "year": 2024, "month": 2, "day": 6, "hour": 12, "gender": "女"})
        lw = "；".join((lc.get("paipan") or {}).get("warn") or [])
        print("腊月立春后提示：", lw)
        if "腊月出生但已过立春" not in lw:
            failures.append(f"腊月立春后双口径提示缺失：{lw}")

        # 6) 前端算命 prompt 保真。
        with sync_playwright() as pw:
            browser = pw.chromium.launch()
            ctx = browser.new_context(viewport={"width": 390, "height": 667})
            ctx.add_init_script(
                "() => { try { localStorage.setItem('xmguest','1'); } catch(e) {} }")
            page = ctx.new_page()
            errors: list[str] = []
            page.on("pageerror", lambda e: errors.append(str(e)))
            page.goto(f"http://127.0.0.1:{app_port}/", wait_until="load")
            page.evaluate("() => localStorage.setItem('xmguest', '1')")
            page.reload(wait_until="load")
            page.wait_for_timeout(900)
            page.evaluate("() => window.__dailyCoverCleanup && window.__dailyCoverCleanup()")
            page.evaluate("() => showView('bazi')")
            for fid, valx in (("year", "1990"), ("month", "5"), ("day", "15"), ("hour", "10")):
                page.fill("#" + fid, valx)
            page.select_option("#gender", "男")
            page.click("#submit")
            if not wait_true(page, "() => !!(LAST_RESULT.bazi && LAST_RESULT.bazi.json)", 15000):
                failures.append("排盘结果未进入 LAST_RESULT")
            else:
                prompt = page.evaluate(
                    "() => _promptText(LAST_RESULT.bazi.json, LAST_RESULT.bazi.body || {})")
                print("已知时辰 prompt：", prompt[:220])
                if "时辰未知" in prompt or "辛巳时" not in prompt:
                    failures.append(f"已知时辰 prompt 被抹掉：{prompt}")
            leap_prompt = page.evaluate("""() => _promptText({
              paipan: {render: '癸卯年 乙卯月 己卯日 己巳时', day_master: '己'},
              calc: {five_elements: {counts: {木:1, 火:1, 土:2, 金:1, 水:1}}}
            }, {year: 2023, month: 2, day: 1, hour: 10, hour_known: true,
                gender: '女', calendar_type: 'lunar', lunar_leap: true})""")
            print("闰月 prompt：", leap_prompt[:140])
            if "闰2月" not in leap_prompt:
                failures.append(f"农历闰月 prompt 漏闰：{leap_prompt}")
            unknown_prompt = page.evaluate("""() => _promptText({
              hour_known: false,
              paipan: {render: '壬申年 辛亥月 戊子日 戊午时　日主：戊　大运：逆'},
              calc: {five_elements: {counts: {木:0.3, 火:0, 土:1.1, 金:1.6, 水:3}}}
            }, {year: 1992, month: 11, day: 8, hour: 12, hour_known: false,
                gender: '女'})""")
            print("未知时辰 prompt：", unknown_prompt[:160])
            if "戊午时" in unknown_prompt or "时辰未知" not in unknown_prompt:
                failures.append(f"未知时辰 prompt 泄露占位午时：{unknown_prompt}")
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
        print("probe_round12_paipan_boundaries FAIL")
        for f in failures:
            print(" -", f)
        return 1
    print("probe_round12_paipan_boundaries PASS: 晚子时/未知时辰/prompt/大运边界全部达标")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
