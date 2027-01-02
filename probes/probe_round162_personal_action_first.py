"""probe_round162_personal_action_first.py — 小满留言行动前置回归闸。

核心承诺：
1. 已建档用户的 personal.line 先给「今天适合做什么」，再给命理来源。
2. 术语不删，但不得挡在行动前面；不再回到「日主…：今天适合…」。
3. 日卡大字 summary 与后端 personal.line 同文，窄屏不横向溢出。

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
import urllib.request

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, 'src'))
try:
    sys.stdout.reconfigure(encoding="utf-8")
except Exception:
    pass

# 2027-01-01 为庚日；这些生日覆盖十类日主 × 十神。
CASES = {
    '正官': ('1988-01-01', '乙'), '正财': ('1988-01-03', '丁'),
    '伤官': ('1988-01-05', '己'), '劫财': ('1988-01-07', '辛'),
    '正印': ('1988-01-09', '癸'), '偏财': ('1988-02-01', '丙'),
    '食神': ('1988-02-03', '戊'), '比肩': ('1988-02-05', '庚'),
    '偏印': ('1988-02-07', '壬'), '七杀': ('1988-02-09', '甲'),
}
SEED_BASE = (
    "localStorage.setItem('xmguest','1');"
    "localStorage.setItem('welcomed','1');"
    "localStorage.setItem('me',JSON.stringify({y:1988,m:2,d:5,h:10,g:'f'}));"
    "(function(){var d=new Date(),iso=d.getFullYear()+'-'+String(d.getMonth()+1).padStart(2,'0')+'-'+String(d.getDate()).padStart(2,'0');"
    "localStorage.setItem('dailyRevealed:'+iso,'1');})();"
)
BROWSER_SCRIPT = """async () => {
  const d = new Date();
  const iso = d.getFullYear() + '-' + String(d.getMonth() + 1).padStart(2, '0') +
    '-' + String(d.getDate()).padStart(2, '0');
  const j = await fetch('/api/daily', {
    method: 'POST', headers: {'Content-Type': 'application/json'},
    body: JSON.stringify({date: iso, bday: '1988-02-05'})
  }).then(r => r.json());
  const line = (j.personal || {}).line || '';
  const sum = (document.getElementById('dailySummary') || {}).textContent || '';
  const card = (document.getElementById('dailyCard') || {}).innerText || '';
  return {
    line: line,
    summary: sum,
    same: !!line && sum === line,
    startsAction: sum.indexOf('今天适合') === 0,
    actionBeforeReason: sum.indexOf('今天适合') >= 0 &&
      sum.indexOf('今天适合') < sum.indexOf('你的日主'),
    inCard: !!line && card.includes(line),
    noX: document.documentElement.scrollWidth <= window.innerWidth + 1
  };
}"""


def free_port(p: int) -> bool:
    with socket.socket() as s:
        return s.connect_ex(("127.0.0.1", p)) != 0


def post_daily(port: int, day: str, bday: str) -> dict:
    data = json.dumps({'date': day, 'bday': bday}).encode('utf-8')
    req = urllib.request.Request(
        f'http://127.0.0.1:{port}/api/daily', data=data, method='POST',
        headers={'Content-Type': 'application/json'})
    return json.loads(urllib.request.urlopen(req, timeout=8).read().decode('utf-8'))


def main() -> int:
    try:
        from playwright.sync_api import sync_playwright
    except ImportError:
        print('probe_round162_personal_action_first SKIP-ENV: playwright 未安装')
        return 2
    failures: list[str] = []
    svc_src = open(os.path.join(ROOT, 'web/services.py'), encoding='utf-8').read()
    if '今天适合{_act[0]}。' not in svc_src or \
            '你的日主「{_ug}」遇上今天的「{_dg}」' not in svc_src:
        failures.append('services 未按行动前置形状拼接 personal.line')
    if '碰上今天的「{_dg}」' in svc_src or '（{_god}）：' in svc_src:
        failures.append('services 仍保留旧术语前置拼接')

    port = next((p for p in range(9669, 9686) if free_port(p)), None)
    if port is None:
        print('probe_round162_personal_action_first SKIP-ENV: 无空闲端口')
        return 2
    env = dict(os.environ)
    env['PYTHONPATH'] = os.pathsep.join([ROOT, os.path.join(ROOT, 'src')])
    env['BOOKS_LLM_DISABLE'] = '1'
    env['BOOKS_PAIPAN_HISTORY_DISABLE'] = '1'
    srv = subprocess.Popen(
        [sys.executable, '-m', 'uvicorn', 'web.app:app', '--host', '127.0.0.1',
         '--port', str(port), '--log-level', 'warning'],
        cwd=ROOT, env=env, stdout=subprocess.DEVNULL, stderr=subprocess.STDOUT)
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
            print('probe_round162_personal_action_first SKIP-ENV: 服务未就绪')
            return 2

        from guji.voice import TEN_GOD_ACTION
        seen: dict[str, str] = {}
        for god, (bday, ug) in CASES.items():
            j = post_daily(port, '2027-01-01', bday)
            personal = j.get('personal') or {}
            line = personal.get('line') or ''
            seen[god] = line
            act = (TEN_GOD_ACTION.get(god) or ('', ''))[0]
            expected = (f'今天适合{act}。你的日主「{ug}」遇上今天的「庚」'
                        f'（{god}）。')
            if personal.get('god') != god or line != expected:
                failures.append(f'{god}/{bday} personal.line 异常: {line!r}')
            if not line.startswith('今天适合') or \
                    line.find('今天适合') > line.find('你的日主'):
                failures.append(f'{god}/{bday} 行动未前置: {line!r}')
            if ' × ' in line or '碰上今天' in line:
                failures.append(f'{god}/{bday} 旧格式回潮: {line!r}')
        print('fixed personal lines:', seen)

        with sync_playwright() as pw:
            browser = pw.chromium.launch()
            try:
                for label, width, height, dark in [
                    ('390-light', 390, 844, False),
                    ('320-dark', 320, 568, True),
                ]:
                    ctx = browser.new_context(
                        viewport={'width': width, 'height': height},
                        service_workers='block', timezone_id='Asia/Shanghai',
                        color_scheme='dark' if dark else 'light')
                    ctx.add_init_script(SEED_BASE)
                    page = ctx.new_page()
                    errors: list[str] = []
                    page.on('pageerror', lambda e: errors.append(str(e)))
                    page.goto(f'http://127.0.0.1:{port}/', wait_until='load')
                    # R209：今日牌默认收纳；这里只用它当日卡数据就绪信号，不要求可见。
                    page.wait_for_selector('#dailyTarot .dc-text', state='attached', timeout=15000)
                    page.wait_for_timeout(400)
                    got = page.evaluate(BROWSER_SCRIPT)
                    print(label, got)
                    if not (got['same'] and got['startsAction'] and
                            got['actionBeforeReason'] and got['inCard'] and
                            got['noX']):
                        failures.append(f'{label} 日卡行动前置异常: {got}')
                    if errors:
                        failures.append(label + ' 浏览器异常：' + errors[0][:180])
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
        print('probe_round162_personal_action_first FAIL')
        for f in failures:
            print('-', f)
        return 1
    print('probe_round162_personal_action_first PASS: 小满留言行动前置/术语退后/首屏同文')
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
