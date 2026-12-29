#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""probe_round89_voice_tone.py — 第八十九轮用户不舒服措辞回归。

判据：
1. 首页场景入口不再出现「搞钱顺不顺」，改用「财运顺不顺」。
2. 掷筊/六爻/答案之书不再有读心、嘲笑、暴力化或居高临下句式。
3. 聊天空态不默认叫用户「宝」；黄历/木鱼不做性别化或圈层化称呼。
4. 奖励与低能量文案保留庆祝/安慰，但去掉离谱/膜拜/磕一个/摆烂式等过度玩梗。
5. 320×568 下首页、掷筊、答案之书无横向溢出和 JS 错误。

退出码：0 全绿；1 有回归；2 环境不可用。
"""
from __future__ import annotations

import http.client
import os
import subprocess
import sys
import time
from pathlib import Path

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
for _p in (ROOT, os.path.join(ROOT, "src")):
    if _p not in sys.path:
        sys.path.insert(0, _p)
try:
    sys.stdout.reconfigure(encoding="utf-8")
except Exception:
    pass

from probes.probe_round27_chat_hierarchy import free_port  # noqa: E402

OLD_COPY = [
    "搞钱顺不顺", "心里其实有偏向", "你心里其实有数", "其实你心里有答案",
    "心里那个答案就是它", "你其实早就知道了", "神明在笑你", "问的不是真问题",
    "挡了一刀", "自己别拦自己", "这事不对。你心里其实", "状态不对答案就不准",
    "摆烂式养生", "限定签get", "仪式感拿捏", "这毅力离谱了", "离谱但真实",
    "小满给你磕一个", "满月达成，膜拜", "全铺子的姐妹一起敲了", "的宝子",
    "问反了，先问想要什么", "节奏不对再真也难受",
]
NEW_COPY = [
    "财运顺不顺", "拿不定的时候，掷一次筊杯，听听另一种回答。",
    "筊杯都点头了——顺着更踏实的方向走。", "筊杯没有阻拦——如果心里也愿意，就试试看。",
    "笑而不答——换个更具体的问法，明天再来。", "这件事阻力很大。先停一停，把风险想清再决定。",
    "也许你已经有一点倾向", "状态稳一点，答案会更清楚", "低气压天适合低功耗养生",
    "整一周，仪式感稳了", "一百天连签，认真得发光", "百日不间断，小满真心佩服你",
    "今天全铺子的人一起敲了", "限定签到手：今天宇宙偏心你，安心收下好意！",
    "先回到想要什么", "节奏不合时再真诚也容易被误读",
]


def main() -> int:
    failures: list[str] = []
    idx = Path(ROOT, "web/static/index.html").read_text(encoding="utf-8")
    app = Path(ROOT, "web/static/app.js").read_text(encoding="utf-8")
    visible_src = idx + "\n" + app
    old_hits = [x for x in OLD_COPY if x in visible_src]
    missing = [x for x in NEW_COPY if x not in visible_src]
    if old_hits:
        failures.append("旧的不适措辞残留：" + "、".join(old_hits))
    if missing:
        failures.append("新措辞缺失：" + "、".join(missing))
    if "var _who = '';" not in app or "if (_nick) _who = _nick + '，';" not in app:
        failures.append("聊天空态默认亲密称呼去除逻辑缺失")

    try:
        from playwright.sync_api import sync_playwright
    except ImportError:
        print("probe_round89_voice_tone SKIP-ENV: playwright 未安装")
        return 2
    app_port = next((p for p in range(9190, 9225) if free_port(p)), None)
    if app_port is None:
        print("probe_round89_voice_tone SKIP-ENV: 无空闲端口")
        return 2
    env = dict(os.environ)
    env["PYTHONPATH"] = os.pathsep.join([ROOT, os.path.join(ROOT, "src")])
    env["PYTHONIOENCODING"] = "utf-8"
    env["BOOKS_LLM_DISABLE"] = "1"
    srv = subprocess.Popen(
        [sys.executable, "-m", "uvicorn", "web.app:app",
         "--host", "127.0.0.1", "--port", str(app_port),
         "--log-level", "warning"],
        cwd=ROOT, env=env, stdout=subprocess.DEVNULL,
        stderr=subprocess.STDOUT)
    try:
        deadline = time.time() + 90
        while time.time() < deadline:
            try:
                c = http.client.HTTPConnection("127.0.0.1", app_port, timeout=3)
                c.request("GET", "/api/health")
                if c.getresponse().status == 200:
                    break
            except Exception:
                time.sleep(0.5)
        else:
            print("probe_round89_voice_tone SKIP-ENV: 服务未就绪")
            return 2
        base = f"http://127.0.0.1:{app_port}"
        seed = "localStorage.setItem('xmguest','1');localStorage.setItem('welcomed','1');localStorage.setItem('birthdayGifted','1');"

        with sync_playwright() as pw:
            browser = pw.chromium.launch()

            # 首页场景入口：用户点名的「搞」字不再上屏；320px 不溢出。
            ctx = browser.new_context(viewport={"width": 320, "height": 568})
            ctx.add_init_script(seed)
            page = ctx.new_page()
            errors: list[str] = []
            page.on("pageerror", lambda e: errors.append(str(e)))
            page.goto(base + "/", wait_until="domcontentloaded")
            page.wait_for_timeout(1100)
            home = page.evaluate(r"""() => ({
              chip:(document.querySelector('.scene-chip[data-scene="money"]')||{}).innerText||'',
              aria:(document.querySelector('.scene-chip[data-scene="money"]')||{}).getAttribute?.('aria-label')||'',
              ox:document.documentElement.scrollWidth-document.documentElement.clientWidth,
              body:document.body.innerText})""")
            if "财运顺不顺" not in home["chip"] or "搞钱" in home["chip"] or "搞钱" in home["aria"]:
                failures.append(f"首页财运场景入口文案回归：{home}")
            if home["ox"] > 0:
                failures.append(f"首页 320px 横向溢出：{home['ox']}")
            if errors:
                failures.append("首页 JS 错误：" + " | ".join(errors[:3]))
            ctx.close()

            # 掷筊：空态不再是读心句；实际掷出的句子也不含嘲笑/暴力/读心。
            ctx = browser.new_context(viewport={"width": 320, "height": 568})
            ctx.add_init_script(seed)
            page = ctx.new_page()
            errors = []
            page.on("pageerror", lambda e: errors.append(str(e)))
            page.goto(base + "/?view=oracle", wait_until="domcontentloaded")
            page.wait_for_timeout(1000)
            empty = page.evaluate("() => document.querySelector('#orResult')?.innerText||''")
            if "拿不定的时候，掷一次筊杯，听听另一种回答。" not in empty or "心里其实有偏向" in empty:
                failures.append(f"掷筊空态文案回归：{empty}")
            page.fill("#orText", "要不要这周主动开口")
            page.click("#orSubmit")
            page.wait_for_timeout(1350)
            oracle = page.evaluate(r"""() => ({
              text:document.querySelector('#orResult')?.innerText||'',
              ox:document.documentElement.scrollWidth-document.documentElement.clientWidth})""")
            if not any(x in oracle["text"] for x in ("圣筊", "笑筊", "阴筊")):
                failures.append(f"掷筊结果未渲染：{oracle}")
            hit = [x for x in OLD_COPY if x in oracle["text"]]
            if hit:
                failures.append(f"掷筊结果旧口吻残留：{hit} :: {oracle}")
            if oracle["ox"] > 0:
                failures.append(f"掷筊 320px 横向溢出：{oracle['ox']}")
            if errors:
                failures.append("掷筊 JS 错误：" + " | ".join(errors[:3]))
            ctx.close()

            # 答案之书：随机结果也不能出现读心/责备句；页面不溢出。
            ctx = browser.new_context(viewport={"width": 320, "height": 568})
            ctx.add_init_script(seed)
            page = ctx.new_page()
            errors = []
            page.on("pageerror", lambda e: errors.append(str(e)))
            page.goto(base + "/?view=ansb", wait_until="domcontentloaded")
            page.wait_for_timeout(900)
            page.fill("#ansbQ", "要不要报名")
            page.click(".ansb-flip")
            page.wait_for_timeout(1900)
            ansb = page.evaluate(r"""() => ({
              text:document.querySelector('#ansbBox')?.innerText||'',
              ox:document.documentElement.scrollWidth-document.documentElement.clientWidth})""")
            hit = [x for x in OLD_COPY if x in ansb["text"]]
            if hit:
                failures.append(f"答案之书旧口吻残留：{hit} :: {ansb}")
            if ansb["ox"] > 0:
                failures.append(f"答案之书 320px 横向溢出：{ansb['ox']}")
            if errors:
                failures.append("答案之书 JS 错误：" + " | ".join(errors[:3]))
            ctx.close()

            # 聊天空态重建：无昵称不默认叫「宝」；有昵称才用昵称，且带自然停顿。
            for label, mejs, want, reject in (
                ("guest", "", "\n最近有什么心事", "宝最近有什么心事"),
                ("nick", "localStorage.setItem('me',JSON.stringify({n:'阿满',y:1995,m:5,d:20,g:'女'}));", "阿满，最近有什么心事", "宝最近有什么心事"),
            ):
                ctx = browser.new_context(viewport={"width": 390, "height": 667})
                ctx.add_init_script(seed + mejs)
                page = ctx.new_page()
                page.goto(base + "/", wait_until="domcontentloaded")
                page.wait_for_timeout(800)
                txt = page.evaluate(r"""() => {
                  document.querySelectorAll('.chat-empty').forEach(x=>x.remove());
                  chatEmptyGuide();
                  return document.querySelector('.chat-empty')?.textContent||'';
                }""")
                if want not in txt or reject in txt:
                    failures.append(f"聊天空态{label}称呼回归：{txt!r}")
                ctx.close()
            browser.close()
    finally:
        try:
            srv.terminate()
            srv.wait(timeout=5)
        except Exception:
            try:
                srv.kill()
            except Exception:
                pass
    if failures:
        print("probe_round89_voice_tone FAIL")
        for f in failures:
            print(" -", f)
        return 1
    print("probe_round89_voice_tone PASS copy/oracle/ansb/chat/narrow")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
