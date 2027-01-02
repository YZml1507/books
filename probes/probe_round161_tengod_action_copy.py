"""probe_round161_tengod_action_copy.py — 十神通用行动句回归闸。

核心承诺：
1. 10 条通用行动短语既能接在「今天适合」后，也能单独出现在年运悬停。
2. 不再出现「分担比硬扛顺」语病、「AA」圈层黑话、绕口重复和空泛堆砌。
3. 后端 personal.line、结果页同源文案与前端 `_TEN_GOD_ACT` 镜像一致。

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

EXPECTED = {
    '比肩': '找同伴一起做，把事情分出去一点',
    '劫财': '聚一聚、分摊开销，或清理闲置',
    '食神': '把想法写下来，先做成一小步',
    '伤官': '提一个新方案，或改一版旧稿',
    '偏财': '盘点收入渠道，聊聊可能的合作',
    '正财': '记账、复盘收支，把长期计划推进一点',
    '七杀': '先处理最难、最急的一件事',
    '正官': '按流程办事，把要紧的事确认下来',
    '偏印': '查资料、独立琢磨，随手记下灵感',
    '正印': '请教信得过的人，或翻一翻旧资料',
}
# 2027-01-01 的日天干固定；这些生日分别覆盖十类日主 × 十神。
BIRTHDAYS = {
    '正官': '1988-01-01', '正财': '1988-01-03', '伤官': '1988-01-05',
    '劫财': '1988-01-07', '正印': '1988-01-09', '偏财': '1988-02-01',
    '食神': '1988-02-03', '比肩': '1988-02-05', '偏印': '1988-02-07',
    '七杀': '1988-02-09',
}
BANNED = ('硬扛顺', 'AA', '确认的事确认', '谈谈可能的合作', '看开点', '都会好的')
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
  const card = (document.getElementById('dailyCard') || {}).innerText || '';
  return {
    line: line,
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
        print('probe_round161_tengod_action_copy SKIP-ENV: playwright 未安装')
        return 2
    failures: list[str] = []
    from guji.voice import TEN_GOD_ACTION
    for god, expected in EXPECTED.items():
        got = (TEN_GOD_ACTION.get(god) or ('', ''))[0]
        if got != expected:
            failures.append(f'{god} 行动句漂移: {got!r} != {expected!r}')
        if not (8 <= len(expected) <= 18) or expected.endswith('。'):
            failures.append(f'{god} 长度/标点不适配: {expected}')
        hit = [w for w in BANNED if w in got]
        if hit:
            failures.append(f'{god} 含回潮词 {hit}: {got}')
    app_src = open(os.path.join(ROOT, 'web/static/app.js'), encoding='utf-8').read()
    for god, expected in EXPECTED.items():
        if f"{god}:'{expected}'" not in app_src:
            failures.append(f'前端 _TEN_GOD_ACT 未同步 {god}: {expected}')

    port = next((p for p in range(9652, 9669) if free_port(p)), None)
    if port is None:
        print('probe_round161_tengod_action_copy SKIP-ENV: 无空闲端口')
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
            print('probe_round161_tengod_action_copy SKIP-ENV: 服务未就绪')
            return 2

        seen: dict[str, str] = {}
        for god, bday in BIRTHDAYS.items():
            j = post_daily(port, '2027-01-01', bday)
            personal = j.get('personal') or {}
            got_god = personal.get('god') or ''
            line = personal.get('line') or ''
            seen[god] = line
            want = '今天适合' + EXPECTED[god]
            if got_god != god or want not in line:
                failures.append(f'{god}/{bday} personal.line 异常: {line}')
            if any(w in line for w in BANNED):
                failures.append(f'{god}/{bday} personal.line 回潮: {line}')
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
                    if not got['inCard'] or not got['noX']:
                        failures.append(f'{label} 首页 personal.line/溢出异常: {got}')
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
        print('probe_round161_tengod_action_copy FAIL')
        for f in failures:
            print('-', f)
        return 1
    print('probe_round161_tengod_action_copy PASS: 十神行动句自然/同步/首屏可见')
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
