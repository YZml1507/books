#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""probe_round120_tarot_collection_ledger.py — 第一百二十轮收集永久账本闸。

用户可见口径：
  1. 新抽到的塔罗牌会写进按账户隔离的 `tr:collect:<owner>` 小账本。
  2. 连续抽满 26 条后，最早点亮的牌仍在牌册里。
  3. 镜像即使整份清空/淘汰，牌册收集也不倒退。
  4. 升级前只存在于镜像里的牌会迁移进账本，并尽量保留首次抽牌日期。
  5. 备份导入按并集/最早日期合并，脏形状拒收。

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
import tempfile
import urllib.request

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
for _p in (ROOT, os.path.join(ROOT, "src")):
    if _p not in sys.path:
        sys.path.insert(0, _p)
try:
    sys.stdout.reconfigure(encoding="utf-8")
except Exception:
    pass

PORT_CANDIDATES = list(range(8840, 8870))


def free_port(p: int) -> bool:
    with socket.socket() as s:
        return s.connect_ex(("127.0.0.1", p)) != 0


def main() -> int:
    try:
        from playwright.sync_api import sync_playwright
    except ImportError:
        print("probe_round120_tarot_collection_ledger SKIP-ENV: playwright 未安装")
        return 2
    port = next((p for p in PORT_CANDIDATES if free_port(p)), None)
    if port is None:
        print("probe_round120_tarot_collection_ledger SKIP-ENV: 无空闲端口")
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
            print("probe_round120_tarot_collection_ledger SKIP-ENV: 服务未就绪")
            return 2

        with urllib.request.urlopen(
                f"http://127.0.0.1:{port}/api/paipan/tarot_collection",
                timeout=5) as resp:
            coll = json.loads(resp.read().decode("utf-8"))
        deck = coll.get("deck") or []
        if len(deck) < 30:
            failures.append(f"牌表不足以构造 26 条收集回归：{len(deck)}")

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

            first_name = deck[0] if deck else "权杖1"
            migration = page.evaluate(
                """(name) => {
                  const key = 'paipan_mirror_v1:_guest';
                  const rec = {id:'loc:tarot:old', ts:'2026-12-01T10:00:00.000Z',
                    type:'tarot', name:'塔罗占卜', question:'', result:{draws:[{name}]}};
                  localStorage.setItem(key, JSON.stringify({
                    items:{['loc:tarot:old|2026-12-01T10:00:00.000Z']:rec},
                    details:{['loc:tarot:old|2026-12-01T10:00:00.000Z']:rec},
                    dorder:['loc:tarot:old|2026-12-01T10:00:00.000Z']
                  }));
                  const names = _tarotMirrorNames();
                  const ledger = JSON.parse(localStorage.getItem('tr:collect:_guest') || '{}');
                  localStorage.removeItem(key);
                  localStorage.removeItem('tr:collect:_guest');
                  return {migrated:names.includes(name), date:ledger[name] || ''};
                }""", first_name)
            print(f"镜像迁移：{migration}")
            if not migration["migrated"] or migration["date"] != "2026-12-01":
                failures.append(f"旧镜像牌未按原日期迁入账本：{migration}")

            # 真实抽一张，验证新结果会落到永久小账本。
            page.evaluate("() => showView('tarot')")
            page.wait_for_selector("#trQ1", timeout=10000)
            page.fill("#tr_question", "工作")
            page.evaluate("() => document.getElementById('trQ1').click()")
            page.wait_for_selector("#trResult .tarot-card-inner.flipped", timeout=15000)
            real = page.evaluate(
                """() => {
                  const n = document.querySelector('#trResult .tname')?.textContent || '';
                  const ledger = JSON.parse(localStorage.getItem('tr:collect:_guest') || '{}');
                  return {name:n, lit:!!ledger[n], keys:Object.keys(ledger).length};
                }""")
            print(f"真实首抽入账：{real}")
            if not real["name"] or not real["lit"] or real["keys"] != 1:
                failures.append(f"真实抽牌未写入永久账本：{real}")

            # 再补 25 条新结果。镜像本来就是可淘汰/可清删的证据缓存；
            # 小账本必须独立保住 26 张，不依赖镜像明细还剩几条。
            extra = [n for n in deck if n != real["name"]][:25]
            page.evaluate(
                """async (names) => {
                  const oldTs = _phTsNow;
                  let tick = 0;
                  _phTsNow = () => '2026-12-30T10:00:' + String(tick++).padStart(2, '0') + '+08:00';
                  try {
                    for (let i = 0; i < names.length; i++) {
                      rememberResult('tarot', {
                        seed:'probe' + i, n:1, question:'probe' + i,
                        draws:[{name:names[i], upright:true}]
                      }, 'probe' + i);
                      await new Promise(r => setTimeout(r, 1));
                    }
                  } finally {
                    _phTsNow = oldTs;
                  }
                }""", extra)
            state = page.evaluate(
                """() => {
                  const ledger = JSON.parse(localStorage.getItem('tr:collect:_guest') || '{}');
                  const mirror = JSON.parse(localStorage.getItem('paipan_mirror_v1:_guest') || '{}');
                  const det = Object.values(mirror.details || {}).filter(r => r && r.type === 'tarot');
                  const names = _tarotMirrorNames();
                  return {
                    ledgerCount:Object.keys(ledger).length,
                    ledgerNames:Object.keys(ledger),
                    mirrorTarotDetails:det.length,
                    namesCount:names.length,
                    names
                  };
                }""")
            print(f"26 条后账本/镜像状态：ledger={state['ledgerCount']} mirrorDetails={state['mirrorTarotDetails']} union={state['namesCount']}")
            if state["ledgerCount"] != 26 or state["namesCount"] != 26:
                failures.append(f"26 条后账本或并集数量错：{state}")
            if real["name"] not in state["ledgerNames"] or real["name"] not in state["names"]:
                failures.append("最早点亮的真实首抽在账本/并集中消失")

            # 整份清空镜像也不能让收集倒退。
            page.evaluate(
                """() => localStorage.setItem('paipan_mirror_v1:_guest',
                  JSON.stringify({items:{},details:{},dorder:[]}))""")
            survived = page.evaluate(
                """() => _tarotMirrorNames().length""")
            print(f"清空镜像后并集：{survived}")
            if survived != 26:
                failures.append(f"清空镜像后收集倒退：{survived}")

            # 牌册真实渲染 26 个已点亮格。
            page.click("#tarotMoreBtn")
            page.click("#tarotAlbumDrawer summary")
            page.wait_for_selector("#tarotAlbum button.tarot-cell.got", timeout=10000)
            album = page.evaluate(
                """() => ({
                  got:document.querySelectorAll('#tarotAlbum button.tarot-cell.got').length,
                  text:document.querySelector('.tarot-album-count')?.innerText || ''
                })""")
            print(f"牌册渲染：{album}")
            if album["got"] != 26 or "已点亮 26 / 78" not in album["text"]:
                failures.append(f"牌册未按永久账本渲染 26 张：{album}")

            # 备份导入必须并集合并，不许用旧包覆盖本机后来点亮的牌；
            # 同牌保留更早的首次点亮日，脏形状不得种进账本。
            extra_card = next((n for n in deck if n not in state["ledgerNames"]), "权杖4")
            backup_obj = {
                "kind": "backup", "version": 1,
                "exported_at": "2026-12-30T00:00:00+08:00",
                "records": [], "threads": [],
                "browser": {
                    "tr:collect:_guest": json.dumps({
                        real["name"]: "2026-01-02",
                        extra_card: "2026-01-03",
                    }, ensure_ascii=False)
                },
            }
            with tempfile.NamedTemporaryFile("w", suffix=".json", delete=False,
                                             encoding="utf-8") as bf:
                json.dump(backup_obj, bf, ensure_ascii=False)
                backup_path = bf.name
            # R199 后备份/恢复绑定在账号懒 chunk；用户进排盘历史时才加载。
            page.evaluate("() => showView('history')")
            page.wait_for_function("() => !!window.__acctReady", timeout=8000)
            page.set_input_files("#historyImportFile", backup_path)
            page.wait_for_timeout(700)
            merged = page.evaluate(
                """(args) => {
                  const ledger = JSON.parse(localStorage.getItem('tr:collect:_guest') || '{}');
                  return {count:Object.keys(ledger).length,
                    firstDate:ledger[args.real] || '', extraDate:ledger[args.extra] || ''};
                }""", {"real": real["name"], "extra": extra_card})
            print(f"备份并集导入：{merged}")
            if merged["count"] != 27 or merged["firstDate"] != "2026-01-02" or merged["extraDate"] != "2026-01-03":
                failures.append(f"备份导入未按并集/最早日期合并：{merged}")

            dirty_obj = {
                "kind": "backup", "version": 1,
                "exported_at": "2026-12-30T00:00:00+08:00",
                "records": [], "threads": [],
                "browser": {"tr:collect:_guest": json.dumps({"坏牌": "not-a-date"}, ensure_ascii=False)},
            }
            with tempfile.NamedTemporaryFile("w", suffix=".json", delete=False,
                                             encoding="utf-8") as df:
                json.dump(dirty_obj, df, ensure_ascii=False)
                dirty_path = df.name
            page.set_input_files("#historyImportFile", dirty_path)
            page.wait_for_timeout(700)
            dirty = page.evaluate(
                """() => {
                  const ledger = JSON.parse(localStorage.getItem('tr:collect:_guest') || '{}');
                  return {count:Object.keys(ledger).length, bad:!!ledger['坏牌']};
                }""")
            print(f"脏备份拒收：{dirty}")
            if dirty["count"] != 27 or dirty["bad"]:
                failures.append(f"脏 tr:collect 备份被种入或覆盖原账本：{dirty}")

            # 手动导入别人/旧账号导出的 owner 后缀时，收集事实应并入
            # 当前 owner，而不是写一个当前身份看不见的孤岛键。
            foreign_card = next((n for n in deck if n not in state["ledgerNames"] and n != extra_card), "权杖5")
            foreign_obj = {
                "kind": "backup", "version": 1,
                "exported_at": "2026-12-30T00:00:00+08:00",
                "records": [], "threads": [],
                "browser": {"tr:collect:oldowner": json.dumps({foreign_card: "2026-01-04"}, ensure_ascii=False)},
            }
            with tempfile.NamedTemporaryFile("w", suffix=".json", delete=False,
                                             encoding="utf-8") as ff:
                json.dump(foreign_obj, ff, ensure_ascii=False)
                foreign_path = ff.name
            page.set_input_files("#historyImportFile", foreign_path)
            page.wait_for_timeout(700)
            foreign = page.evaluate(
                """(name) => {
                  const cur = JSON.parse(localStorage.getItem('tr:collect:_guest') || '{}');
                  return {count:Object.keys(cur).length, merged:cur[name] || '',
                    orphan:localStorage.getItem('tr:collect:oldowner')};
                }""", foreign_card)
            print(f"旧 owner 导入重定向：{foreign}")
            if foreign["count"] != 28 or foreign["merged"] != "2026-01-04" or foreign["orphan"] is not None:
                failures.append(f"旧 owner 备份未并入当前 owner：{foreign}")

            # 换主/忘掉共用的镜像清扫链也必须收走收集账本。
            page.evaluate("() => _phMirrorClear()")
            cleared = page.evaluate(
                """() => localStorage.getItem('tr:collect:_guest') === null""")
            if not cleared:
                failures.append("换主/忘掉清扫链未收走 tr:collect:<owner>")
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
        print("probe_round120_tarot_collection_ledger FAIL:")
        for f in failures:
            print(" -", f)
        return 1
    print("probe_round120_tarot_collection_ledger PASS: 新抽入账/26条不丢/清空镜像不倒退/备份并集/owner重定向")
    return 0


if __name__ == "__main__":
    sys.exit(main())
