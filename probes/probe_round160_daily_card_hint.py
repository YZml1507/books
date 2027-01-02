"""probe_round160_daily_card_hint.py — 首页今日牌行动提示回归闸。

核心承诺：
1. 22 张大阿卡纳正/逆位都有行动化今日提示（44 条完整映射）。
2. 展开后的首页今日牌一行不再裸端压缩关键词；逆位不被写成坏牌或人格批评。
3. 牌名、位向、牌面与深层牌意保留；窄屏不横向溢出。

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

STATE_SCRIPT = """async () => {
  const d = new Date();
  const iso = d.getFullYear() + '-' + String(d.getMonth() + 1).padStart(2, '0') +
    '-' + String(d.getDate()).padStart(2, '0');
  const j = await fetch('/api/daily?date=' + iso).then(r => r.json());
  const dc = j.daily_card || {};
  const line = document.querySelector('#dailyTarot .dc-text');
  const text = (line || {}).textContent || '';
  return {
    name: dc.name || '',
    upright: !!dc.upright,
    keywords: dc.keywords || '',
    hint: dc.hint || '',
    meaning: dc.meaning || '',
    text: text,
    hasHint: !!dc.hint && text.includes(dc.hint),
    rawShown: !!dc.keywords && dc.keywords !== dc.hint && text.includes(dc.keywords),
    hasFacts: !!dc.name && text.includes(dc.name) &&
      text.includes(dc.upright ? '正位' : '逆位'),
    noX: document.documentElement.scrollWidth <= window.innerWidth + 1
  };
}"""

CARD_SCRIPT = """(expected) => {
  const c = document.querySelector('#tarotCard');
  const txt = (c || {}).textContent || '';
  return {
    open: !!(c && !c.hidden),
    hasImg: !!(c && c.querySelector('img.tc-img')),
    hasName: !!expected.name && txt.includes(expected.name),
    hasMeaning: !!expected.meaning && txt.includes(expected.meaning),
    text: txt
  };
}"""

BANNED = (
    '坏牌', '倒霉', '注定', '命定', '你固执', '你害怕', '你失控',
    '你就是', '能量', '抗拒·胶着·害怕改变', '固执·拖延·白白付出',
    '停滞·突变·失控', '信心受挫·迷惘·灰心',
)


def static_checks(failures: list[str]) -> None:
    from guji.tarot import MAJOR_ARCANA, MAJOR_DAILY_HINTS
    names = {row[0] for row in MAJOR_ARCANA}
    expected = {(name, upright) for name in names for upright in (True, False)}
    if set(MAJOR_DAILY_HINTS) != expected:
        missing = sorted(expected - set(MAJOR_DAILY_HINTS))
        extra = sorted(set(MAJOR_DAILY_HINTS) - expected)
        failures.append(f'44条映射不完整 missing={missing} extra={extra}')
    for key, hint in MAJOR_DAILY_HINTS.items():
        if not (8 <= len(hint) <= 16):
            failures.append(f'{key} 提示长度异常: {hint}')
        if '·' in hint:
            failures.append(f'{key} 仍是压缩关键词形式: {hint}')
        hit = [w for w in BANNED if w in hint]
        if hit:
            failures.append(f'{key} 含禁写词 {hit}: {hint}')


def main() -> int:
    try:
        from playwright.sync_api import sync_playwright
    except ImportError:
        print('probe_round160_daily_card_hint SKIP-ENV: playwright 未安装')
        return 2
    port = next((p for p in range(9632, 9649) if free_port(p)), None)
    if port is None:
        print('probe_round160_daily_card_hint SKIP-ENV: 无空闲端口')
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
        static_checks(failures)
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
            print('probe_round160_daily_card_hint SKIP-ENV: 服务未就绪')
            return 2

        fixed = json.loads(urllib.request.urlopen(
            f'http://127.0.0.1:{port}/api/daily?date=2027-01-01',
            timeout=5).read().decode('utf-8'))
        fdc = fixed.get('daily_card') or {}
        if (fdc.get('name') != '死神' or fdc.get('upright') is not False or
                fdc.get('hint') != '放不下时，先松开一小角'):
            failures.append(f'2027-01-01 死神逆位 hint 异常: {fdc}')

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
                    # R209：今日牌默认收纳；本探针验的是用户展开后看到的提示。
                    page.evaluate("() => { const d=document.getElementById('dailyExtras'); if (d) d.open=true; }")
                    page.wait_for_selector('#dailyTarot .dc-text', timeout=15000)
                    got = page.evaluate(STATE_SCRIPT)
                    print(label, got)
                    if not got['hasHint'] or not got['hint']:
                        failures.append(f'{label} 展开层未显示 hint: {got}')
                    if got['rawShown']:
                        failures.append(f'{label} 展开层仍裸显关键词: {got}')
                    if not got['hasFacts']:
                        failures.append(f'{label} 牌名/位向事实缺失: {got}')
                    if not got['noX']:
                        failures.append(f'{label} 横向溢出: {got}')
                    page.click('#tarotPeekBtn')
                    page.wait_for_selector('#tarotCard:not([hidden])', timeout=5000)
                    card = page.evaluate(CARD_SCRIPT, {
                        'name': got['name'], 'meaning': got['meaning']})
                    print(label, 'card', card)
                    if not (card['open'] and card['hasImg'] and card['hasMeaning']):
                        failures.append(f'{label} 深层牌意缺失: {card}')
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
        print('probe_round160_daily_card_hint FAIL')
        for f in failures:
            print('-', f)
        return 1
    print('probe_round160_daily_card_hint PASS: 今日牌展开层是行动提示，深层牌意保留')
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
