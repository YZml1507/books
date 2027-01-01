"""probe_round163_chat_empty_state.py — 聊天空态首屏可读性回归闸。

核心承诺：
1. 晨间/生日问候是自然完整句，不再出现「看看运」「占个彩头」。
2. 夜间/清晨梦入口 chip 用短标签完整显示；完整第一人称问题仍在 data-ask。
3. 390 浅色与 320 深色下，空态 chips 不得依赖省略号才能读完。

退出码：0 全绿；1 有回归；2 环境不可用。
"""
from __future__ import annotations

import http.client
import os
import socket
import subprocess
import sys
import time
from datetime import date

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
try:
    sys.stdout.reconfigure(encoding="utf-8")
except Exception:
    pass

HOUR_PATCH = "Date.prototype.getHours=function(){return 8;};"
GUEST_SEED = "localStorage.setItem('xmguest','1');localStorage.setItem('welcomed','1');"
CHAT_STATE_SCRIPT = """() => {
  const hi = (document.querySelector('.chat-empty-hi') || {}).textContent || '';
  const chips = [...document.querySelectorAll('.chat-empty .chat-chip')].map(x => ({
    text: (x.textContent || '').trim(),
    ask: x.getAttribute('data-ask') || '',
    sw: x.scrollWidth,
    cw: x.clientWidth,
    trunc: x.scrollWidth > x.clientWidth + 1
  }));
  return {
    hi: hi.trim(),
    chips: chips,
    emptyVisible: !!document.querySelector('.chat-empty'),
    noX: document.documentElement.scrollWidth <= window.innerWidth + 1
  };
}"""


def free_port(p: int) -> bool:
    with socket.socket() as s:
        return s.connect_ex(("127.0.0.1", p)) != 0


def main() -> int:
    try:
        from playwright.sync_api import sync_playwright
    except ImportError:
        print('probe_round163_chat_empty_state SKIP-ENV: playwright 未安装')
        return 2
    failures: list[str] = []
    app_src = open(os.path.join(ROOT, 'web/static/app.js'), encoding='utf-8').read()
    for good in (
        "'早啊，先看看今天的运势'",
        "'生日快乐，今天先讨个好彩头'",
        "chips[0].textContent = '讲讲这个梦';",
        "chips[0].setAttribute('data-ask', '我刚做了个梦，想讲给你听');",
    ):
        if good not in app_src:
            failures.append('app.js 缺少 Round163 文案钉扎：' + good)
    for bad in ('新的一天先看看运', '占个彩头', '做了个梦，讲给你听'):
        if bad in app_src:
            failures.append('app.js 旧聊天空态文案回潮：' + bad)

    port = next((p for p in range(9686, 9705) if free_port(p)), None)
    if port is None:
        print('probe_round163_chat_empty_state SKIP-ENV: 无空闲端口')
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
            print('probe_round163_chat_empty_state SKIP-ENV: 服务未就绪')
            return 2

        today = date.today()
        birthday_seed = (
            GUEST_SEED +
            "localStorage.setItem('me',JSON.stringify({y:1990,m:" + str(today.month) +
            ",d:" + str(today.day) + ",h:10,g:'f'}));"
        )
        scenarios = [
            ('morning', GUEST_SEED, '早啊，先看看今天的运势', '讲讲这个梦'),
            ('birthday', birthday_seed, '生日快乐，今天先讨个好彩头', '讲讲这个梦'),
        ]
        with sync_playwright() as pw:
            browser = pw.chromium.launch()
            try:
                for label, width, height, dark in [
                    ('390-light', 390, 844, False),
                    ('320-dark', 320, 568, True),
                ]:
                    for scene, seed, expected_hi, expected_chip in scenarios:
                        ctx = browser.new_context(
                            viewport={'width': width, 'height': height},
                            service_workers='block', timezone_id='Asia/Shanghai',
                            color_scheme='dark' if dark else 'light')
                        ctx.add_init_script(HOUR_PATCH + seed)
                        page = ctx.new_page()
                        errors: list[str] = []
                        page.on('pageerror', lambda e: errors.append(str(e)))
                        page.goto(f'http://127.0.0.1:{port}/', wait_until='load')
                        page.wait_for_timeout(600)
                        page.click('[data-bnav="chat"]')
                        page.wait_for_selector('.chat-empty .chat-chip', timeout=10000)
                        page.wait_for_timeout(300)
                        got = page.evaluate(CHAT_STATE_SCRIPT)
                        print(label, scene, got)
                        if got['hi'] != expected_hi:
                            failures.append(f"{label}/{scene} 问候异常: {got['hi']!r}")
                        if not got['chips'] or got['chips'][0]['text'] != expected_chip:
                            failures.append(f"{label}/{scene} 梦入口短标签异常: {got['chips'][:1]}")
                        elif got['chips'][0]['ask'] != '我刚做了个梦，想讲给你听':
                            failures.append(f"{label}/{scene} 梦入口完整 data-ask 丢失: {got['chips'][0]}")
                        trunc = [c for c in got['chips'] if c['trunc']]
                        if trunc:
                            failures.append(f'{label}/{scene} 空态 chip 仍截断: {trunc}')
                        if not (got['emptyVisible'] and got['noX']):
                            failures.append(f'{label}/{scene} 空态可见性或横向溢出异常: {got}')
                        if errors:
                            failures.append(label + '/' + scene + ' 浏览器异常：' + errors[0][:180])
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
        print('probe_round163_chat_empty_state FAIL')
        for f in failures:
            print('-', f)
        return 1
    print('probe_round163_chat_empty_state PASS: 问候自然完整/梦入口不截断')
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
