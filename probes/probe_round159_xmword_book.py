"""probe_round159_xmword_book.py — 小满寄语册回归闸。

核心承诺：
1. 「小满寄语」不是一次性闪现；每 7 颗小星星开一页，已开页可在手账抽屉里回访。
2. 同一页文案按页码稳定，不按当天轮换；第 8 颗星后第 1 页仍留在册子里。
3. 未开页只显示真实距离，不送假星星、不预制奖励；首屏布局不横向溢出。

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


def seed_prior(n: int) -> str:
    return (
        "(function(){for(var i=1;i<=" + str(n) + ";i++){"
        "var x=new Date();x.setDate(x.getDate()-i);"
        "var k=x.getFullYear()+'-'+String(x.getMonth()+1).padStart(2,'0')+'-'+String(x.getDate()).padStart(2,'0');"
        "localStorage.setItem('checkin:'+k,'顺顺签');}})();"
    )


STATE_SCRIPT = """() => {
  renderCheckin(todayIso());
  const grab = () => {
    const meta = (document.querySelector('#dailyCheckin .checkin-meta') || {}).textContent || '';
    const book = document.querySelector('#dailyCheckin .ck-xmwords');
    const summary = ((book || {}).querySelector ? book.querySelector('summary') : null);
    const opens = Array.from(document.querySelectorAll('#dailyCheckin .ck-xmword.is-open'))
      .map(x => ({
        label: ((x.querySelector('b') || {}).textContent || '').trim(),
        text: ((x.querySelector('p') || {}).textContent || '').trim()
      }));
    const locks = Array.from(document.querySelectorAll('#dailyCheckin .ck-xmword.is-lock'))
      .map(x => ({
        label: ((x.querySelector('b') || {}).textContent || '').trim(),
        text: ((x.querySelector('span') || {}).textContent || '').trim()
      }));
    return {
      meta: meta,
      summary: ((summary || {}).textContent || '').replace(/\\s+/g, ''),
      opens: opens,
      locks: locks,
      openCount: opens.length,
      lockCount: locks.length,
      firstText: opens[0] ? opens[0].text : '',
      secondText: opens[1] ? opens[1].text : '',
      firstNeed: locks[0] ? locks[0].text : '',
      milestoneCount: (meta.match(/小满寄语：/g) || []).length,
      noX: document.documentElement.scrollWidth <= window.innerWidth + 1
    };
  };
  const first = grab();
  renderCheckin(todayIso());
  const second = grab();
  first.stable = first.firstText === second.firstText &&
    first.secondText === second.secondText &&
    first.summary === second.summary;
  return first;
}"""

FIRST = '你来这么多天，我都记住啦'
SECOND = '坚持拆开每一天的人，运气不会太差'
EXPECT = {
    0: {'summary': '小满寄语册：再攒7颗开第一页', 'open': 0, 'lock': 1, 'need': '再攒 7 颗', 'milestone': 0},
    1: {'summary': '小满寄语册：再攒6颗开第一页', 'open': 0, 'lock': 1, 'need': '再攒 6 颗', 'milestone': 0},
    6: {'summary': '小满寄语册：再攒1颗开第一页', 'open': 0, 'lock': 1, 'need': '再攒 1 颗', 'milestone': 0},
    7: {'summary': '小满寄语册（1页）', 'open': 1, 'lock': 1, 'need': '再攒 7 颗', 'milestone': 1},
    8: {'summary': '小满寄语册（1页）', 'open': 1, 'lock': 1, 'need': '再攒 6 颗', 'milestone': 0},
    14: {'summary': '小满寄语册（2页）', 'open': 2, 'lock': 1, 'need': '再攒 7 颗', 'milestone': 1},
}


def main() -> int:
    try:
        from playwright.sync_api import sync_playwright
    except ImportError:
        print('probe_round159_xmword_book SKIP-ENV: playwright 未安装')
        return 2
    port = next((p for p in range(9612, 9629) if free_port(p)), None)
    if port is None:
        print('probe_round159_xmword_book SKIP-ENV: 无空闲端口')
        return 2
    env = dict(os.environ)
    env['PYTHONPATH'] = os.pathsep.join([ROOT, os.path.join(ROOT, 'src')])
    env['BOOKS_LLM_DISABLE'] = '1'
    env['BOOKS_PAIPAN_HISTORY_DISABLE'] = '1'
    srv = subprocess.Popen(
        [sys.executable, '-m', 'uvicorn', 'web.app:app', '--host', '127.0.0.1',
         '--port', str(port), '--log-level', 'warning'],
        cwd=ROOT, env=env, stdout=subprocess.DEVNULL, stderr=subprocess.STDOUT)
    failures: list[str] = []
    try:
        deadline = time.time() + 30
        while time.time() < deadline:
            try:
                c = http.client.HTTPConnection('127.0.0.1', port, timeout=2)
                c.request('GET', '/api/health')
                if c.getresponse().status == 200:
                    break
            except Exception:
                time.sleep(0.3)
        else:
            print('probe_round159_xmword_book SKIP-ENV: 服务未就绪')
            return 2

        with sync_playwright() as pw:
            browser = pw.chromium.launch()
            try:
                for label, width, height, dark in [
                    ('390-light', 390, 844, False),
                    ('320-dark', 320, 568, True),
                ]:
                    for stars, exp in EXPECT.items():
                        ctx = browser.new_context(
                            viewport={'width': width, 'height': height},
                            service_workers='block', timezone_id='Asia/Shanghai',
                            color_scheme='dark' if dark else 'light')
                        ctx.add_init_script(SEED_BASE + (seed_prior(stars) if stars else ''))
                        page = ctx.new_page()
                        errors: list[str] = []
                        page.on('pageerror', lambda e: errors.append(str(e)))
                        page.goto(f'http://127.0.0.1:{port}/', wait_until='load')
                        page.wait_for_selector('#dailyCheckin', state='attached', timeout=10000)
                        page.wait_for_function("typeof renderCheckin==='function'", timeout=10000)
                        page.wait_for_timeout(200)
                        got = page.evaluate(STATE_SCRIPT)
                        print(label, stars, got)
                        if got['summary'] != exp['summary']:
                            failures.append(f"{label} {stars}星 summary: {got}")
                        if got['openCount'] != exp['open'] or got['lockCount'] != exp['lock']:
                            failures.append(f"{label} {stars}星 open/lock: {got}")
                        if got['firstNeed'] != exp['need']:
                            failures.append(f"{label} {stars}星下一页距离: {got}")
                        if got['milestoneCount'] != exp['milestone']:
                            failures.append(f"{label} {stars}星里程碑次数: {got}")
                        if not got['stable'] or not got['noX']:
                            failures.append(f"{label} {stars}星稳定/横向溢出: {got}")
                        if stars >= 7 and got['firstText'] != FIRST:
                            failures.append(f"{label} {stars}星第一页文案: {got}")
                        if stars == 7 and ('小满寄语：' + FIRST) not in got['meta']:
                            failures.append(f"{label} 7星当刻未同步第一页: {got}")
                        if stars == 8 and '小满寄语：' in got['meta']:
                            failures.append(f"{label} 8星主进度仍占位: {got}")
                        if stars == 8 and got['firstText'] != FIRST:
                            failures.append(f"{label} 8星第一页丢失: {got}")
                        if stars == 14:
                            if got['secondText'] != SECOND or got['firstText'] == got['secondText']:
                                failures.append(f"{label} 14星第二页文案: {got}")
                            if ('小满寄语：' + SECOND) not in got['meta']:
                                failures.append(f"{label} 14星当刻未同步第二页: {got}")
                        if errors:
                            failures.append(label + f' {stars}星 浏览器异常：' + errors[0][:180])
                        ctx.close()
            finally:
                browser.close()
    finally:
        srv.terminate()
        try:
            srv.wait(timeout=5)
        except subprocess.TimeoutExpired:
            srv.kill()

    if failures:
        print('probe_round159_xmword_book FAIL')
        for f in failures:
            print('-', f)
        return 1
    print('probe_round159_xmword_book PASS: 7 星寄语稳定可回访')
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
