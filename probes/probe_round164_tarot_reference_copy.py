"""probe_round164_tarot_reference_copy.py — 塔罗今日参考牌首读回归闸。

核心承诺：
1. 参考牌标签不再写自相矛盾的「还没抽」。
2. 首层说明不再把正逆位、压缩关键词、meaning 拼成一行字段 dump。
3. 牌名/正逆位/自然牌意分层显示；meaning 与后端同文，关键词不进这段文案。
   Round165 进一步要求真实牌面，本闸只保留“有预览图”的兼容断言。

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

SEED = "localStorage.setItem('xmguest','1');localStorage.setItem('welcomed','1');"
AUDIT = """async () => {
  const src = 'tarot|' + (function(){const d=new Date();return d.getFullYear()+'-'+String(d.getMonth()+1).padStart(2,'0')+'-'+String(d.getDate()).padStart(2,'0');})();
  let seed = 0;
  for (let i = 0; i < src.length; i++) seed = (seed * 31 + src.charCodeAt(i)) >>> 0;
  const j = await fetch('/api/tarot/draw', {method:'POST', headers:{'Content-Type':'application/json'},
    body: JSON.stringify({seed: seed, n: 1, client_date: src.slice(6)})}).then(r => r.json()).catch(() => null);
  const box = document.querySelector('.tarot-preview');
  const txt = box ? box.innerText : '';
  const card = j && j.card || {};
  return {
    tag: (document.querySelector('.tarot-preview .sign-card-tag') || {}).textContent || '',
    name: (document.querySelector('.tarot-preview-head strong') || {}).textContent || '',
    pos: (document.querySelector('.tarot-preview-pos') || {}).textContent || '',
    copy: (document.querySelector('.tarot-preview-copy') || {}).textContent || '',
    text: txt,
    apiName: card.name || '', apiUpright: !!card.upright,
    apiMeaning: card.meaning || '',
    apiKw: card.upright ? (card.upright_kw || '') : (card.reversed_kw || ''),
    img: (document.querySelector('.tarot-preview-img') || {}).getAttribute ?
      document.querySelector('.tarot-preview-img').getAttribute('src') : '',
    invite: (document.querySelector('.tarot-landing') || {}).innerText || '',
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
        print('probe_round164_tarot_reference_copy SKIP-ENV: playwright 未安装')
        return 2
    failures: list[str] = []
    app_src = open(os.path.join(ROOT, 'web/static/app.js'), encoding='utf-8').read()
    css_src = open(os.path.join(ROOT, 'web/static/styles.css'), encoding='utf-8').read()
    for good in (
        '今日参考牌</span>',
        'tarot-preview-head',
        'tarot-preview-copy',
        'R164：参考牌首层不是字段 dump',
    ):
        if good not in app_src:
            failures.append('app.js 缺少 Round164 展示钉扎：' + good)
    for bad in ('今日参考牌 · 还没抽', "'<span> · ' + esc(d.upright ? (d.upright_kw || '')", '(d.meaning ? \'：\' + esc(d.meaning)'):
        if bad in app_src:
            failures.append('app.js 旧参考牌字段拼接回潮：' + bad)
    for good in ('.tarot-preview-head{display:flex;', '.tarot-preview-copy{display:block;'):
        if good not in css_src:
            failures.append('styles.css 缺少 Round164 分层样式：' + good)

    port = next((p for p in range(9705, 9725) if free_port(p)), None)
    if port is None:
        print('probe_round164_tarot_reference_copy SKIP-ENV: 无空闲端口')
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
            print('probe_round164_tarot_reference_copy SKIP-ENV: 服务未就绪')
            return 2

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
                    ctx.add_init_script(SEED)
                    page = ctx.new_page()
                    errors: list[str] = []
                    page.on('pageerror', lambda e: errors.append(str(e)))
                    page.goto(f'http://127.0.0.1:{port}/?view=tarot', wait_until='load')
                    page.wait_for_selector('.tarot-preview-copy', timeout=15000)
                    page.wait_for_timeout(300)
                    got = page.evaluate(AUDIT)
                    print(label, got)
                    expected_pos = '正位' if got['apiUpright'] else '逆位'
                    if got['tag'] != '今日参考牌':
                        failures.append(f"{label} 参考牌标签异常: {got['tag']!r}")
                    if got['name'] != got['apiName'] or got['pos'] != expected_pos:
                        failures.append(f"{label} 牌名/正逆位与后端不一致: {got}")
                    if got['copy'] != got['apiMeaning']:
                        failures.append(f"{label} 自然牌意不是后端 meaning 同文: {got}")
                    if got['apiKw'] and got['apiKw'] in got['text']:
                        failures.append(f"{label} 压缩关键词仍进首层说明: {got['apiKw']}")
                    if '还没抽' in got['text'] or '：' + got['apiMeaning'] in got['text']:
                        failures.append(f"{label} 旧字段拼接痕迹仍在: {got['text']!r}")
                    if '想好要问的事，再点「抽一张」' not in got['invite']:
                        failures.append(f"{label} 底部行动邀请丢失: {got['invite']!r}")
                    if not got['img'] or not got['noX']:
                        failures.append(f"{label} 预览图/横向溢出异常: img={got['img']} noX={got['noX']}")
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
        print('probe_round164_tarot_reference_copy FAIL')
        for f in failures:
            print('-', f)
        return 1
    print('probe_round164_tarot_reference_copy PASS: 参考牌首层自然分层/无关键词 dump')
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
