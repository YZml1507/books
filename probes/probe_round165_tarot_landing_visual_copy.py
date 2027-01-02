"""probe_round165_tarot_landing_visual_copy.py — 塔罗落地首屏图文一致/微文案闸。

核心承诺：
1. 今日参考牌既然亮出牌名，就显示该牌真实牌面；逆位真实倒置，不再用通用牌背冒充。
2. 快速入口与折叠层标题用清楚功能语言，不再出现「仪式感拉满」「凭直觉选一堆」「高级设置」。
3. Round164 的牌名/正逆位/自然 meaning 分层与关键词退层不回潮。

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
  const mf = await fetch('/static/tarot/manifest.json').then(r => r.json()).catch(() => ({}));
  const card = j && j.card || {};
  const im = document.querySelector('.tarot-preview-img');
  const box = document.querySelector('.tarot-preview');
  return {
    tag: document.querySelector('.tarot-preview .sign-card-tag')?.textContent || '',
    name: document.querySelector('.tarot-preview-head strong')?.textContent || '',
    pos: document.querySelector('.tarot-preview-pos')?.textContent || '',
    copy: document.querySelector('.tarot-preview-copy')?.textContent || '',
    text: box?.innerText || '',
    apiName: card.name || '', apiUpright: !!card.upright,
    apiMeaning: card.meaning || '',
    apiKw: card.upright ? (card.upright_kw || '') : (card.reversed_kw || ''),
    img: im?.getAttribute('src') || '', imgClass: im?.className || '',
    imgLoaded: !!(im && im.complete && im.naturalWidth > 0),
    expectFile: mf[card.name || ''] || '',
    quickPick: document.querySelector('#trQPick')?.innerText || '',
    pileSummary: document.querySelector('#pileBlock summary')?.innerText || '',
    advSummary: [...document.querySelectorAll('.tarot-disclosure')]
      .find(x => x !== document.querySelector('#pileBlock') && x !== document.querySelector('#tarotAlbumDrawer'))
      ?.querySelector('summary')?.innerText || '',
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
        print('probe_round165_tarot_landing_visual_copy SKIP-ENV: playwright 未安装')
        return 2
    failures: list[str] = []
    app_src = open(os.path.join(ROOT, 'web/static/app.js'), encoding='utf-8').read()
    css_src = open(os.path.join(ROOT, 'web/static/styles.css'), encoding='utf-8').read()
    html_src = open(os.path.join(ROOT, 'web/static/index.html'), encoding='utf-8').read()
    for good in (
        'R165：既然已经亮明是哪张参考牌',
        'tarotImg(d.name) || \'/static/tarot/card-back.jpg\'',
        'return _ensureTarotManifest().then(function () { return tj; });',
    ):
        if good not in app_src:
            failures.append('app.js 缺少 Round165 真牌面钉扎：' + good)
    for good in (
        '<b>自己抽</b><i>点牌背，亲手选</i></button>',
        '<summary>大众占卜<span class="pile-sub">凭直觉选一叠</span></summary>',
        '<summary>自定义牌阵<span class="pile-sub">牌阵、张数、编号</span></summary>',
    ):
        if good not in html_src:
            failures.append('index.html 缺少 Round165 微文案：' + good)
    for bad in ('仪式感拉满', '凭直觉选一堆', '懂牌阵？展开自己选', '高级设置</span></summary>'):
        if bad in html_src:
            failures.append('index.html 旧网感/含混标签回潮：' + bad)
    if '.tarot-preview-img.is-reversed{transform:rotate(180deg);}' not in css_src:
        failures.append('styles.css 缺少参考牌逆位倒置样式')

    port = next((p for p in range(9725, 9745) if free_port(p)), None)
    if port is None:
        print('probe_round165_tarot_landing_visual_copy SKIP-ENV: 无空闲端口')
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
            print('probe_round165_tarot_landing_visual_copy SKIP-ENV: 服务未就绪')
            return 2

        with sync_playwright() as pw:
            browser = pw.chromium.launch()
            try:
                for label, width, height, dark, force_reversed in [
                    ('390-light', 390, 844, False, False),
                    ('320-dark-reversed', 320, 568, True, True),
                ]:
                    ctx = browser.new_context(
                        viewport={'width': width, 'height': height},
                        service_workers='block', timezone_id='Asia/Shanghai',
                        color_scheme='dark' if dark else 'light')
                    ctx.add_init_script(SEED)
                    page = ctx.new_page()
                    errors: list[str] = []
                    page.on('pageerror', lambda e: errors.append(str(e)))
                    if force_reversed:
                        def _forced(route):
                            route.fulfill(
                                status=200, content_type='application/json',
                                body=json.dumps({
                                    'ok': True,
                                    'card': {
                                        'name': '权杖骑士', 'upright': False,
                                        'meaning': '权杖属火，偏向行动与热忱；象征追着目标跑的那股猛劲，方向看准了再用会更省力',
                                        'reversed_kw': '急冲·分心·先稳住'
                                    }
                                }, ensure_ascii=False))
                        page.route('**/api/tarot/draw', _forced)
                    page.goto(f'http://127.0.0.1:{port}/?view=tarot', wait_until='load')
                    page.wait_for_selector('.tarot-preview-copy', timeout=15000)
                    page.wait_for_function(
                        "() => { const im=document.querySelector('.tarot-preview-img'); return im && im.complete && im.naturalWidth > 0; }",
                        timeout=10000)
                    page.wait_for_timeout(150)
                    got = page.evaluate(AUDIT)
                    print(label, got)
                    if got['tag'] != '今日参考牌':
                        failures.append(f"{label} 参考牌标签异常: {got['tag']!r}")
                    if got['name'] != got['apiName'] or got['copy'] != got['apiMeaning']:
                        failures.append(f"{label} 牌名/牌意与后端不一致: {got}")
                    if got['apiKw'] and got['apiKw'] in got['text']:
                        failures.append(f"{label} 压缩关键词仍进首层说明: {got['apiKw']}")
                    if '还没抽' in got['text']:
                        failures.append(f"{label} 旧“还没抽”回潮: {got['text']!r}")
                    if not got['expectFile'] or got['expectFile'] not in got['img'] or 'card-back.jpg' in got['img']:
                        failures.append(f"{label} 参考牌未显示真实牌面: {got}")
                    if not got['imgLoaded']:
                        failures.append(f"{label} 真实牌面未成功加载: {got}")
                    want_rev = force_reversed or not got['apiUpright']
                    if want_rev != ('is-reversed' in got['imgClass']):
                        failures.append(f"{label} 逆位倒置状态不一致: {got}")
                    if '点牌背，亲手选' not in got['quickPick']:
                        failures.append(f"{label} 自己抽副文案异常: {got['quickPick']!r}")
                    if '凭直觉选一叠' not in got['pileSummary']:
                        failures.append(f"{label} 大众占卜副标题异常: {got['pileSummary']!r}")
                    if '自定义牌阵' not in got['advSummary'] or '牌阵、张数、编号' not in got['advSummary']:
                        failures.append(f"{label} 自定义牌阵标题异常: {got['advSummary']!r}")
                    for bad in ('仪式感拉满', '凭直觉选一堆', '懂牌阵？展开自己选'):
                        if bad in got['quickPick'] + got['pileSummary'] + got['advSummary']:
                            failures.append(f"{label} 旧微文案上屏 {bad}")
                    if not got['noX']:
                        failures.append(f"{label} 横向溢出: {got}")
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
        print('probe_round165_tarot_landing_visual_copy FAIL')
        for f in failures:
            print('-', f)
        return 1
    print('probe_round165_tarot_landing_visual_copy PASS: 真实牌面/逆位/首屏微文案达标')
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
