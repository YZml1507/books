#!/usr/bin/env python3
"""probe_round134_daily_trust_copy.py — 第一百三十四轮日卡信任/文案闸。

用户可见口径：
1. 已建档用户首屏「今日能量」必须等于后端 personal.energy.score，
   不再和专属提醒里的个人分同卡打架；
2. 用户可见文案不出现机制词「通版」，通用/个性化归属仍说清楚；
3. 日主行动态拼接自然，贵人 tooltip 名实相符，幸运数有标签；
4. 390/320px 日卡首屏不横向溢出。

退出码：0 全绿；1 有回归；2 环境不可用。
"""
from __future__ import annotations

import json
import os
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
from probes.probe_round99_muyu_write_gate import (  # noqa: E402
    start_server, stop_server, wait_ready)


def fail(failures: list[str], msg: str) -> None:
    failures.append(msg)
    print("FAIL:", msg)


def main() -> int:
    app_src = open(os.path.join(ROOT, "web/static/app.js"), encoding="utf-8").read()
    index_src = open(os.path.join(ROOT, "web/static/index.html"), encoding="utf-8").read()
    svc_src = open(os.path.join(ROOT, "web/services.py"), encoding="utf-8").read()
    failures: list[str] = []

    static_checks = {
        "后端个人分接管首屏": "Number(j.personal.energy.score)" in app_src and
            "_hasPersonalEnergy" in app_src,
        "首屏个人标签": "你的今日能量" in app_src,
        "通用轻档位": "_LEVEL_PLAIN" in app_src and "今日通用：" in app_src,
        "通版机制词退出可见串": "今日通版" not in app_src and
            "通版日签" not in app_src and "通版参考" not in app_src,
        "日主行行动前置": "今天适合{_act[0]}。" in svc_src and
            "你的日主「{_ug}」遇上今天的「{_dg}」" in svc_src,
        "流年行自然空格": "{_yy}年是你的" in svc_src and "（流年{_yg}）" in svc_src,
        "贵人 tooltip 修事实": "天乙贵人按今天的天干推成属相" in index_src and
            "方位/时段" not in index_src,
        "幸运数 aria/视觉标签": "幸运数</span>" in app_src and "开运色' + _lc" in app_src,
        "对你章对比文字令牌": "background:rgba(122,86,56,.10); color:var(--primary-ink);" in open(os.path.join(ROOT, "web/static/styles.css"), encoding="utf-8").read(),
    }
    for name, ok in static_checks.items():
        if not ok:
            fail(failures, "静态闸缺失：" + name)
    if failures:
        print("probe_round134_daily_trust_copy FAIL static", failures)
        return 1

    try:
        from playwright.sync_api import sync_playwright
    except ImportError:
        print("probe_round134_daily_trust_copy SKIP-ENV: playwright 未安装")
        return 2
    port = next((p for p in range(10470, 10510) if free_port(p)), None)
    if port is None:
        print("probe_round134_daily_trust_copy SKIP-ENV: 无空闲端口")
        return 2
    srv = start_server(port, False)
    try:
        if not wait_ready(port):
            print("probe_round134_daily_trust_copy SKIP-ENV: 服务未就绪")
            return 2
        base = f"http://127.0.0.1:{port}"
        with sync_playwright() as pw:
            browser = pw.chromium.launch()
            for width, height in ((390, 844), (320, 760)):
                ctx = browser.new_context(viewport={"width": width, "height": height})
                page = ctx.new_page()
                errors: list[str] = []
                page.on("pageerror", lambda e: errors.append(str(e)))
                page.goto(base, wait_until="load")
                page.wait_for_timeout(700)
                if page.locator("#authWall").is_visible():
                    page.click("#acctGuest")
                    page.wait_for_timeout(180)
                page.click("#dailyBirthOpen")
                page.wait_for_timeout(120)
                page.fill('.da-in[data-k="y"]', "1996")
                page.fill('.da-in[data-k="m"]', "02")
                page.fill('.da-in[data-k="d"]', "07")
                page.select_option(".da-gender", "女")
                page.click(".da-btn")
                page.wait_for_timeout(2300)
                info = page.evaluate("""() => {
                  const q=s=>document.querySelector(s);
                  q('#dailyJournal').open = true;
                  q('#djPersonalFold').open = true;
                  const last=window.__lastDaily||{};
                  const score=q('#dailyScore');
                  const personal=q('#dailyPersonal');
                  const cardText=(q('#dailyCard')?.innerText||'')+'\\n'+(q('#dailyJournal')?.innerText||'');
                  return {
                    apiScore:last.personal&&last.personal.energy?last.personal.energy.score:null,
                    scoreText:score?score.innerText:'', scoreStrong:score?score.querySelector('strong')?.textContent:'',
                    scoreTitle:score?score.getAttribute('title'):'',
                    personalText:personal?personal.innerText:'',
                    levelTitle:q('#dailyLevel')?.getAttribute('title')||'',
                    legend:q('#dailyStarsLegend')?.textContent||'',
                    summary:q('#dailySummary')?.textContent||'',
                    chip:q('.lucky-chip')?.innerText||'',
                    chipAria:q('.lucky-chip')?.getAttribute('aria-label')||'',
                    nobleTitle:q('.dm-pair')?.getAttribute('title')||'',
                    cardText,
                    overflow:document.documentElement.scrollWidth-document.documentElement.clientWidth,
                    scoreH:score?score.getBoundingClientRect().height:0,
                    errors:[]
                  };
                }""")
                print(f"viewport {width}", json.dumps({
                    "apiScore": info["apiScore"], "scoreStrong": info["scoreStrong"],
                    "legend": info["legend"], "chip": info["chip"],
                    "overflow": info["overflow"], "scoreH": info["scoreH"],
                }, ensure_ascii=False))
                if str(info["apiScore"]) != str(info["scoreStrong"]):
                    fail(failures, f"{width}px 首屏分不等于后端个人分：{info['apiScore']} vs {info['scoreStrong']}")
                if "你的今日能量" not in info["scoreText"] or "按你的生日" not in info["scoreTitle"]:
                    fail(failures, f"{width}px 首屏个人归属不清：{info}")
                if f"你的今日能量 {info['apiScore']} 分" not in info["personalText"]:
                    fail(failures, f"{width}px 专属提醒分未同数同义：{info['personalText'][:120]}")
                if "通版" in info["cardText"]:
                    fail(failures, f"{width}px 渲染仍见机制词通版")
                if "今日通用：" not in info["legend"] or "今日通用：" not in info["levelTitle"]:
                    fail(failures, f"{width}px 通用归属说明异常：{info['legend']} / {info['levelTitle']}")
                if "通用凶" in info["legend"] or "通用凶" in info["levelTitle"]:
                    fail(failures, f"{width}px 通用档位仍裸奔凶字")
                _sum134 = info["summary"] or ""
                if (not _sum134.startswith("今天适合") or
                        "你的日主「" not in _sum134 or
                        "遇上今天的「" not in _sum134 or
                        _sum134.find("今天适合") > _sum134.find("你的日主「") or
                        " × " in _sum134):
                    fail(failures, f"{width}px 日主行未行动前置：{_sum134[:160]}")
                if "幸运数" not in info["chip"] or "开运色" not in info["chipAria"] or "幸运数" not in info["chipAria"]:
                    fail(failures, f"{width}px 幸运数标签/aria 异常：{info['chip']} / {info['chipAria']}")
                if "天干推成属相" not in info["nobleTitle"] or "方位/时段" in info["nobleTitle"]:
                    fail(failures, f"{width}px 贵人 tooltip 未修正：{info['nobleTitle']}")
                if info["overflow"] > 0:
                    fail(failures, f"{width}px 横向溢出 {info['overflow']}")
                if info["scoreH"] > 92:
                    fail(failures, f"{width}px 首屏读数区过高疑似标签挤压：{info['scoreH']}")
                if errors:
                    fail(failures, f"{width}px 浏览器 JS 错误：{errors[:2]}")
                ctx.close()

            # 旧状态游客（dailyRevealed 已存在但没有生日）仍走通用估算；
            # 文案必须标明归属，不能冒称个人分。
            ctx = browser.new_context(viewport={"width": 390, "height": 844})
            today = time.strftime("%Y-%m-%d", time.localtime())
            ctx.add_init_script(
                "localStorage.clear();localStorage.setItem('xmguest','1');"
                "localStorage.setItem('dailyRevealed:" + today + "','1');")
            page = ctx.new_page()
            page.goto(base, wait_until="load")
            page.wait_for_timeout(1800)
            guest = page.evaluate("""() => {
              const q=s=>document.querySelector(s);
              const score=q('#dailyScore');
              q('#dailyJournal').open=true; q('#djPersonalFold').open=true;
              return {text:score?score.innerText:'',title:score?score.getAttribute('title'):'',
                      cta:q('#dailyPersonalCta')?.innerText||'', all:q('#dailyJournal')?.innerText||''};
            }""")
            print("guest", json.dumps(guest, ensure_ascii=False))
            if "今日通用能量" not in guest["text"] or "你的今日能量" in guest["text"]:
                fail(failures, "游客通用分标签异常：" + guest["text"])
            if "今日通用估算" not in guest["title"]:
                fail(failures, "游客通用分 title 未说明口径：" + guest["title"])
            if "今日通用签" not in guest["cta"] or "通版" in guest["all"]:
                fail(failures, "游客通用签文案异常：" + json.dumps(guest, ensure_ascii=False))
            ctx.close()
            browser.close()
    finally:
        stop_server(srv)

    if failures:
        print("probe_round134_daily_trust_copy FAIL")
        for x in failures:
            print(" -", x)
        return 1
    print("probe_round134_daily_trust_copy PASS")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
