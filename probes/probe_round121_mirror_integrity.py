#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""probe_round121_mirror_integrity.py — 第一百二十一轮排盘镜像可靠性闸。

用户可见口径：
  1. 快速连续排同类盘时，本机 loc 占位记录不互相吞掉。
  2. 云端行到达后仍就近接管对应 loc 占位，不把一批连排塌成一条。
  3. details LRU 25 条帽在写前并集后仍有效，被淘汰详情不复活。
  4. 另一 tab/另一批新写入的详情仍能通过并集保留。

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
for _p in (ROOT, os.path.join(ROOT, "src")):
    if _p not in sys.path:
        sys.path.insert(0, _p)
try:
    sys.stdout.reconfigure(encoding="utf-8")
except Exception:
    pass

PORT_CANDIDATES = list(range(8870, 8900))


def free_port(p: int) -> bool:
    with socket.socket() as s:
        return s.connect_ex(("127.0.0.1", p)) != 0


def main() -> int:
    try:
        from playwright.sync_api import sync_playwright
    except ImportError:
        print("probe_round121_mirror_integrity SKIP-ENV: playwright 未安装")
        return 2
    port = next((p for p in PORT_CANDIDATES if free_port(p)), None)
    if port is None:
        print("probe_round121_mirror_integrity SKIP-ENV: 无空闲端口")
        return 2

    env = dict(os.environ)
    env["PYTHONPATH"] = os.pathsep.join([ROOT, os.path.join(ROOT, "src")])
    env["PYTHONIOENCODING"] = "utf-8"
    env["BOOKS_LLM_DISABLE"] = "1"
    env["BOOKS_PAIPAN_HISTORY_DISABLE"] = "1"
    srv = subprocess.Popen(
        [sys.executable, "-m", "uvicorn", "web.app:app",
         "--host", "127.0.0.1", "--port", str(port), "--log-level", "warning"],
        cwd=ROOT, env=env, stdout=subprocess.DEVNULL, stderr=subprocess.STDOUT)
    failures: list[str] = []
    try:
        deadline = time.time() + 90
        while time.time() < deadline:
            try:
                c = http.client.HTTPConnection("127.0.0.1", port, timeout=3)
                c.request("GET", "/api/health")
                if c.getresponse().status == 200:
                    break
            except Exception:
                time.sleep(0.5)
        else:
            print("probe_round121_mirror_integrity SKIP-ENV: 服务未就绪")
            return 2

        seed = (
            "localStorage.setItem('xmguest','1');"
            "localStorage.setItem('welcomed','1');"
            "localStorage.setItem('me',JSON.stringify({y:1990,m:5,d:15,h:10,g:'f'}));"
        )
        with sync_playwright() as pw:
            browser = pw.chromium.launch()
            ctx = browser.new_context(
                viewport={"width": 320, "height": 700}, service_workers="block",
                timezone_id="Asia/Shanghai")
            ctx.add_init_script(seed)
            page = ctx.new_page()
            errors: list[str] = []
            page.on("pageerror", lambda e: errors.append(str(e)))
            page.goto(f"http://127.0.0.1:{port}/", wait_until="load")
            page.wait_for_function("() => typeof rememberResult === 'function'", timeout=15000)

            # 1) 三条同类 loc 快速连排：本地占位不得互吞。
            rapid = page.evaluate(
                """async () => {
                  localStorage.removeItem('paipan_mirror_v1:_guest');
                  localStorage.removeItem('paipan_mirror_del_v1:_guest');
                  const oldTs = _phTsNow;
                  const times = ['2026-12-30T10:00:00+08:00','2026-12-30T10:00:30+08:00','2026-12-30T10:01:00+08:00'];
                  let ix = 0;
                  _phTsNow = () => times[ix++];
                  try {
                    for (let i = 0; i < 3; i++) {
                      rememberResult('tarot', {seed:'rapid'+i, n:1, draws:[{name:'愚人',upright:true}]}, 'rapid'+i);
                      await new Promise(r => setTimeout(r, 1));
                    }
                  } finally { _phTsNow = oldTs; }
                  const m = JSON.parse(localStorage.getItem('paipan_mirror_v1:_guest') || '{}');
                  return {
                    items:Object.keys(m.items || {}).length,
                    details:Object.keys(m.details || {}).length,
                    ids:Object.values(m.items || {}).map(x => x.id)
                  };
                }""")
            print(f"快速连排：{rapid}")
            if rapid["items"] != 3 or rapid["details"] != 3 or len(set(rapid["ids"])) != 3:
                failures.append(f"loc 快速连排互吞/撞键：{rapid}")

            # 2) 一条云端行只接管最接近的一个 loc；其余连排仍在。
            cloud_one = page.evaluate(
                """() => {
                  const m = _phMirrorLoad();
                  const locs = Object.values(m.items).filter(x => String(x.id || '').indexOf('loc:') === 0)
                    .sort((a,b) => String(a.ts).localeCompare(String(b.ts)));
                  const target = locs[1];
                  const cloud = Object.assign({}, target, {id:'cloud-1', ts:target.ts});
                  _phMirrorList(m, [cloud]);
                  _phMirrorSave(m);
                  const after = _phMirrorLoad();
                  return {
                    items:Object.keys(after.items || {}).length,
                    locs:Object.values(after.items || {}).filter(x => String(x.id || '').indexOf('loc:') === 0).length,
                    clouds:Object.values(after.items || {}).filter(x => x.id === 'cloud-1').length,
                    details:Object.keys(after.details || {}).length,
                    tomb:after.del && after.del[target.id] === target.ts
                  };
                }""")
            print(f"单条云端归并：{cloud_one}")
            if (cloud_one["items"] != 3 or cloud_one["locs"] != 2 or
                    cloud_one["clouds"] != 1 or cloud_one["details"] != 3 or
                    not cloud_one["tomb"]):
                failures.append(f"云端行未一对一接管 loc 或摘碑未持久化：{cloud_one}")

            # 3) 26 条后详情帽=25；再保存一次，被淘汰首条不得借并集复活。
            lru = page.evaluate(
                """async () => {
                  localStorage.removeItem('paipan_mirror_v1:_guest');
                  localStorage.removeItem('paipan_mirror_del_v1:_guest');
                  const oldTs = _phTsNow;
                  let ix = 0;
                  _phTsNow = () => {
                    const minute = String(ix).padStart(2, '0');
                    ix++;
                    return '2026-12-30T10:' + minute + ':00+08:00';
                  };
                  let firstKey = '';
                  try {
                    for (let i = 0; i < 26; i++) {
                      rememberResult('tarot', {seed:'lru'+i, n:1, draws:[{name:'愚人',upright:true}]}, 'lru'+i);
                      if (i === 0) {
                        const m0 = _phMirrorLoad();
                        firstKey = Object.keys(m0.details || {})[0] || '';
                      }
                      await new Promise(r => setTimeout(r, 1));
                    }
                  } finally { _phTsNow = oldTs; }
                  const before = _phMirrorLoad();
                  _phMirrorSave(before);
                  const after = _phMirrorLoad();
                  return {
                    firstKey,
                    beforeCount:Object.keys(before.details || {}).length,
                    afterCount:Object.keys(after.details || {}).length,
                    firstBefore:!!before.details[firstKey],
                    firstAfter:!!after.details[firstKey],
                    evictAfter:!!(after.evict && after.evict[firstKey]),
                    items:Object.keys(after.items || {}).length
                  };
                }""")
            print(f"LRU 复活闸：{lru}")
            if (lru["beforeCount"] != 25 or lru["afterCount"] != 25 or
                    lru["firstBefore"] or lru["firstAfter"] or not lru["evictAfter"] or lru["items"] != 26):
                failures.append(f"LRU 帽失效或淘汰详情复活：{lru}")

            # 4) 另一批新写详情仍能在下一次并集保存中保留（且整体仍受 25 帽）。
            concurrent = page.evaluate(
                """() => {
                  const stale = _phMirrorLoad();
                  const remoteBatch = _phMirrorLoad();
                  const rec = {id:'loc:tarot:remote', ts:'2026-12-30T11:00:00+08:00',
                    type:'tarot', name:'塔罗占卜', question:'', result:{draws:[{name:'魔术师',upright:true}]},
                    result_summary:{}};
                  _phMirrorList(remoteBatch, [rec]);
                  _phMirrorDetail(remoteBatch, rec);
                  _phMirrorSave(remoteBatch);
                  _phMirrorSave(stale);
                  const merged = _phMirrorLoad();
                  const remoteKey = 'loc:tarot:remote|2026-12-30T11:00:00+08:00';
                  return {
                    remote:!!merged.details[remoteKey],
                    count:Object.keys(merged.details || {}).length,
                    items:Object.keys(merged.items || {}).length
                  };
                }""")
            print(f"并发新增保留：{concurrent}")
            if not concurrent["remote"] or concurrent["count"] != 25:
                failures.append(f"并发新增被 evict/LRU 误杀：{concurrent}")

            if errors:
                failures.append("页面 JS 错误：" + " | ".join(errors[:3]))
            ctx.close()
            browser.close()
    finally:
        srv.terminate()
        try:
            srv.wait(timeout=8)
        except Exception:
            srv.kill()

    if failures:
        print("probe_round121_mirror_integrity FAIL:")
        for f in failures:
            print(" -", f)
        return 1
    print("probe_round121_mirror_integrity PASS: loc不互吞/云端一对一/LRU不复活/并发新增保留")
    return 0


if __name__ == "__main__":
    sys.exit(main())
