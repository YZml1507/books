"""probe_round157_reward_coherence.py — 打卡奖励闭环一致性浏览器回归闸。

核心承诺：
1. 「小满寄语」只作为 7 星里程碑奖励名；日常身份反馈不能冒用。
2. 进度文案明确说出剩余颗数与下一奖励，不用含糊的「有……的话」。
3. 功课章计数本身就是进度，不再折算/展示无用途的「缘力」积分。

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
try:
    sys.stdout.reconfigure(encoding="utf-8")
except Exception:
    pass


def free_port(p: int) -> bool:
    with socket.socket() as s:
        return s.connect_ex(("127.0.0.1", p)) != 0


SEED_BASE = (
    "localStorage.setItem('xmguest','1');"
    "localStorage.setItem('welcomed','1');"
    "localStorage.setItem('me',JSON.stringify({y:1990,m:5,d:15,h:10,g:'f'}));"
    "(function(){var d=new Date(),iso=d.getFullYear()+'-'+String(d.getMonth()+1).padStart(2,'0')+'-'+String(d.getDate()).padStart(2,'0');"
    "localStorage.setItem('dailyRevealed:'+iso,'1');})();"
)
SEED_SIX_CHECKIN = (
    "(function(){for(var i=1;i<=6;i++){var x=new Date();x.setDate(x.getDate()-i);"
    "var k=x.getFullYear()+'-'+String(x.getMonth()+1).padStart(2,'0')+'-'+String(x.getDate()).padStart(2,'0');"
    "localStorage.setItem('checkin:'+k,'顺顺签');}})();"
)
SEED_WQ_DONE2 = (
    "(function(){var dow=(new Date().getDay()+6)%7,mon=new Date();mon.setDate(mon.getDate()-dow);"
    "for(var i=0;i<2;i++){var x=new Date(mon);x.setDate(x.getDate()-i*7);"
    "var k=x.getFullYear()+'-'+String(x.getMonth()+1).padStart(2,'0')+'-'+String(x.getDate()).padStart(2,'0');"
    "localStorage.setItem('wq:'+k,'1');}})();"
)
SEED_WQ_OPEN1 = (
    "(function(){var dow=(new Date().getDay()+6)%7,mon=new Date();mon.setDate(mon.getDate()-dow-7);"
    "var k=mon.getFullYear()+'-'+String(mon.getMonth()+1).padStart(2,'0')+'-'+String(mon.getDate()).padStart(2,'0');"
    "localStorage.setItem('wq:'+k,'1');})();"
)

CHECKIN_SCRIPT = """async () => {
  const out = {};
  renderCheckin(todayIso());
  const btn = document.querySelector('#dailyCheckin .checkin-opt.ck-back') ||
    document.querySelector('#dailyCheckin .checkin-opt');
  if (btn) btn.click();
  await new Promise(r => setTimeout(r, 350));
  const ck = document.querySelector('#dailyCheckin');
  const txt = ck ? ck.innerText : '';
  const meta = (ck && ck.querySelector('.checkin-meta') || {}).textContent || '';
  const ident = (ck && ck.querySelector('.ck-identity') || {}).textContent || '';
  out.meta = meta;
  out.identity = ident;
  out.noX = document.documentElement.scrollWidth <= window.innerWidth + 1;
  out.progressOne = meta.includes('已攒 1 颗') &&
    meta.includes('再攒 6 颗解锁「小满寄语」');
  out.progressClear = !meta.includes('颗有小满的话');
  out.milestoneShown = txt.includes('小满寄语：');
  out.milestoneOnce = (txt.match(/小满寄语：/g) || []).length === 1;
  out.noLegacyRewardName = !txt.includes('小满的话');
  out.identitySeparate = !!ident.trim() &&
    !ident.includes('小满的话') && !ident.includes('小满寄语');
  return out;
}"""

QUEST_SCRIPT = """async () => {
  renderCheckin(todayIso());
  await new Promise(r => setTimeout(r, 100));
  const ck = document.querySelector('#dailyCheckin');
  const quest = (ck && ck.querySelector('.ck-quest') || {}).textContent || '';
  const txt = ck ? ck.innerText : '';
  return {
    quest: quest,
    noX: document.documentElement.scrollWidth <= window.innerWidth + 1,
    doneStampOnly: quest.includes('攒了 2 枚功课章'),
    doneStreakKept: quest.includes('连满 2 周'),
    openProgressShown: quest.includes('已攒 1 枚功课章'),
    noYuanli: !txt.includes('缘力')
  };
}"""

POSTER_SCRIPT = """async () => {
  if (typeof buildShareData !== 'function') {
    await new Promise((res, rej) => {
      const s = document.createElement('script');
      s.src = '/static/app_poster.js';
      s.onload = res; s.onerror = rej;
      document.head.appendChild(s);
    });
  }
  const s = buildShareData('checkin', {
    streak: 7,
    pick: '顺顺签',
    _wqLine: '小功课已盖戳：收拾房间的一个小角落',
    _wqStamp: 2
  });
  const lines = (s && s.lines) || [];
  return {
    hasShare: !!s,
    stampLine: lines.some(r => r.k === '功课章' && r.v === '累计 2 枚'),
    noYuanli: !lines.some(r => String(r.k).includes('缘力') || String(r.v).includes('缘力')),
    lines: lines
  };
}"""


def static_source_ok() -> tuple[bool, list[str]]:
    bad = []
    for rel in ("web/static/app.js", "web/static/app_poster.js"):
        src = open(os.path.join(ROOT, rel), encoding="utf-8").read()
        if "缘力" in src:
            bad.append(rel + " 仍含缘力")
        if "小满的话" in src:
            bad.append(rel + " 仍含旧奖励名")
    return not bad, bad


def main() -> int:
    try:
        from playwright.sync_api import sync_playwright
    except ImportError:
        print("probe_round157_reward_coherence SKIP-ENV: playwright 未安装")
        return 2
    port = next((p for p in range(9580, 9596) if free_port(p)), None)
    if port is None:
        print("probe_round157_reward_coherence SKIP-ENV: 无空闲端口")
        return 2
    env = dict(os.environ)
    env["PYTHONPATH"] = os.pathsep.join([ROOT, os.path.join(ROOT, "src")])
    env["BOOKS_LLM_DISABLE"] = "1"
    env["BOOKS_PAIPAN_HISTORY_DISABLE"] = "1"
    srv = subprocess.Popen(
        [sys.executable, "-m", "uvicorn", "web.app:app", "--host", "127.0.0.1",
         "--port", str(port), "--log-level", "warning"],
        cwd=ROOT, env=env, stdout=subprocess.DEVNULL, stderr=subprocess.STDOUT)
    failures: list[str] = []
    try:
        deadline = time.time() + 30
        while time.time() < deadline:
            try:
                c = http.client.HTTPConnection("127.0.0.1", port, timeout=2)
                c.request("GET", "/api/health")
                if c.getresponse().status == 200:
                    break
            except Exception:
                time.sleep(0.3)
        else:
            print("probe_round157_reward_coherence SKIP-ENV: 服务未就绪")
            return 2

        with sync_playwright() as pw:
            browser = pw.chromium.launch()
            try:
                for label, width, height, dark in [
                    ("390-light", 390, 844, False),
                    ("320-dark", 320, 568, True),
                ]:
                    def new_page(extra=""):
                        ctx = browser.new_context(
                            viewport={"width": width, "height": height},
                            service_workers="block", timezone_id="Asia/Shanghai",
                            color_scheme="dark" if dark else "light")
                        ctx.add_init_script(SEED_BASE + extra)
                        page = ctx.new_page()
                        errors: list[str] = []
                        page.on("pageerror", lambda e: errors.append(str(e)))
                        page.goto(f"http://127.0.0.1:{port}/", wait_until="load")
                        page.wait_for_selector("#dailyCheckin", state="attached", timeout=10000)
                        page.wait_for_timeout(300)
                        return ctx, page, errors

                    # 1 星进度态：下一奖励必须被明确命名，且不能提前露出。
                    ctx, page, errors = new_page()
                    got = page.evaluate(CHECKIN_SCRIPT)
                    print(label + " progress", got)
                    for key in ("progressOne", "progressClear", "identitySeparate",
                                "noLegacyRewardName", "noX"):
                        if got.get(key) is not True:
                            failures.append(f"{label} 1星进度态 {key}: {got}")
                    if got.get("milestoneShown"):
                        failures.append(f"{label} 1星提前露出小满寄语: {got}")
                    if errors:
                        failures.append(label + " progress 浏览器异常：" + errors[0][:180])
                    ctx.close()

                    # 第 7 星达成态：只出现一条小满寄语，身份反馈不撞名。
                    ctx, page, errors = new_page(SEED_SIX_CHECKIN)
                    got = page.evaluate(CHECKIN_SCRIPT)
                    print(label + " milestone", got)
                    for key in ("milestoneShown", "milestoneOnce", "identitySeparate",
                                "noLegacyRewardName", "noX"):
                        if got.get(key) is not True:
                            failures.append(f"{label} 7星达成态 {key}: {got}")
                    if errors:
                        failures.append(label + " milestone 浏览器异常：" + errors[0][:180])
                    ctx.close()

                    # 已盖 2 周：只保留功课章计数，不再出现缘力。
                    ctx, page, errors = new_page(SEED_WQ_DONE2)
                    got = page.evaluate(QUEST_SCRIPT)
                    print(label + " quest-done", got)
                    for key in ("doneStampOnly", "doneStreakKept", "noYuanli", "noX"):
                        if got.get(key) is not True:
                            failures.append(f"{label} 功课完成态 {key}: {got}")
                    if errors:
                        failures.append(label + " quest-done 浏览器异常：" + errors[0][:180])
                    ctx.close()

                    # 本周未盖但历史有 1 章：进度仍用章数表达。
                    ctx, page, errors = new_page(SEED_WQ_OPEN1)
                    got = page.evaluate(QUEST_SCRIPT)
                    print(label + " quest-open", got)
                    for key in ("openProgressShown", "noYuanli", "noX"):
                        if got.get(key) is not True:
                            failures.append(f"{label} 功课进行态 {key}: {got}")
                    if errors:
                        failures.append(label + " quest-open 浏览器异常：" + errors[0][:180])
                    ctx.close()

                    # 分享图数据行同源：功课章/枚，不再出现缘力/点。
                    ctx, page, errors = new_page()
                    got = page.evaluate(POSTER_SCRIPT)
                    print(label + " poster", got)
                    for key in ("hasShare", "stampLine", "noYuanli"):
                        if got.get(key) is not True:
                            failures.append(f"{label} 海报奖励行 {key}: {got}")
                    if errors:
                        failures.append(label + " poster 浏览器异常：" + errors[0][:180])
                    ctx.close()
            finally:
                browser.close()
    finally:
        srv.terminate()
        try:
            srv.wait(timeout=5)
        except subprocess.TimeoutExpired:
            srv.kill()

    ok, bad = static_source_ok()
    if not ok:
        failures.extend(bad)
    if failures:
        print("probe_round157_reward_coherence FAIL")
        for f in failures:
            print("-", f)
        return 1
    print("probe_round157_reward_coherence PASS: 奖励名不撞车/进度承诺清楚/空心积分退场")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
