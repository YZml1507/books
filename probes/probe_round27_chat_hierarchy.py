"""probe_round27_chat_hierarchy.py — 第二十七轮聊天首开与滚动控制闸。

用户可见口径：
  1. 老用户首开聊天先看到可点的开聊 chips；记忆/小工具收进一个 details。
  2. 事实板、一句话日记、记忆话题、创可贴等功能不删除，展开详情仍可达。
  3. 开聊后输入框上方只保留一个 44px 级工具详情条，不再两条工具卡挤对话。
  4. 用户上翻读旧消息时，新 AI 片段不抢滚动；有「回到底部」可恢复跟随。

退出码：0 全绿；1 有回归；2 环境不可用。
"""
from __future__ import annotations

import datetime as dt
import http.client
import json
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


def free_port(p: int) -> bool:
    with socket.socket() as s:
        return s.connect_ex(("127.0.0.1", p)) != 0


def rich_seed(with_event: bool = True) -> str:
    today = dt.date.today()
    old = (today - dt.timedelta(days=3)).isoformat()
    older = (today - dt.timedelta(days=5)).isoformat()
    two_days_ms = int((dt.datetime.now() - dt.timedelta(days=2)).timestamp() * 1000)
    topics = json.dumps([
        {"d": old, "t": "工作选择", "v": 1},
        {"d": old, "t": "感情进展", "v": 1},
        {"d": old, "t": "睡眠质量和人生方向", "v": 1},
    ], ensure_ascii=False)
    lines = [
        "localStorage.setItem('xmguest','1');",
        "localStorage.setItem('birthdayGifted','1');",
        "localStorage.setItem('me',JSON.stringify({y:1995,m:5,d:20,h:9,g:'女',n:'阿雪'}));",
        "localStorage.setItem('chat:topics'," + json.dumps(topics) + ");",
        "localStorage.setItem('usage:last'," + json.dumps(older) + ");",
        "localStorage.setItem('visits'," + json.dumps(older + "," + old + "," + today.isoformat()) + ");",
        "localStorage.setItem('rlast:bazi'," + json.dumps((today - dt.timedelta(days=20)).isoformat()) + ");",
        "localStorage.setItem('moodjar:total','12');",
    ]
    if with_event:
        events = json.dumps([{"k": "明天面试", "ts": two_days_ms, "closed": False, "asked": 0}], ensure_ascii=False)
        lines.append("localStorage.setItem('chat:events'," + json.dumps(events) + ");")
    return "\n".join(lines)


def main() -> int:
    try:
        from playwright.sync_api import sync_playwright
    except ImportError:
        print("probe_round27_chat_hierarchy SKIP-ENV: playwright 未安装")
        return 2
    app_port = next((p for p in range(8785, 8815) if free_port(p)), None)
    if app_port is None:
        print("probe_round27_chat_hierarchy SKIP-ENV: 无空闲端口")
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
    failures: list[str] = []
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
            print("probe_round27_chat_hierarchy SKIP-ENV: 服务未就绪")
            return 2
        base = f"http://127.0.0.1:{app_port}"
        long_text = "这是一段很长的话，用来测试滚动。" * 80
        with sync_playwright() as pw:
            browser = pw.chromium.launch()
            for label, vp in (("desktop", {"width": 1280, "height": 800}),
                              ("mobile844", {"width": 390, "height": 844}),
                              ("mobile667", {"width": 390, "height": 667})):
                ctx = browser.new_context(viewport=vp)
                ctx.add_init_script(rich_seed(with_event=True))
                page = ctx.new_page()
                errors: list[str] = []
                page.on("pageerror", lambda e: errors.append(str(e)))
                page.goto(base, wait_until="domcontentloaded")
                page.wait_for_timeout(1400)
                page.evaluate("() => document.querySelector('.func-chat').click()")
                page.wait_for_timeout(450)
                info = page.evaluate("""() => {
                  const q=s=>document.querySelector(s);
                  const empty=q('#chatEmpty'), tools=q('#chatTools'), chips=q('.chat-empty-chips');
                  const er=empty?empty.getBoundingClientRect():null;
                  const kids=empty?[...empty.children].map(x=>x.className||x.tagName):[];
                  const chipRects=chips?[...chips.querySelectorAll('.chat-chip')].map(x=>{
                    const r=x.getBoundingClientRect();return {text:x.textContent.trim(),top:r.top,bottom:r.bottom,h:r.height};
                  }):[];
                  return {
                    childCount:kids.length,kids,
                    chipsIndex:kids.findIndex(x=>String(x).includes('chat-empty-chips')),
                    toolsIndex:kids.findIndex(x=>String(x).includes('chat-tools')),
                    scrollOverflow:empty?empty.scrollHeight-empty.clientHeight:null,
                    emptyBottom:er?er.bottom:null,
                    chipRects,
                    allChipsVisible:!er||!chipRects.length?false:chipRects.every(r=>r.h>=43.5&&r.top>=er.top-1&&r.bottom<=er.bottom+1),
                    summary:tools?tools.querySelector('summary').textContent:'',summaryH:tools?tools.querySelector('summary').getBoundingClientRect().height:0,
                    toolsClosed:tools?(!tools.open):false,toolsH:tools?tools.getBoundingClientRect().height:0,
                    memInTools:!!(tools&&tools.querySelector('.chat-tools-body .chat-empty-memory')),
                    factsInTools:!!(tools&&tools.querySelector('.chat-tools-body .chat-facts')),
                    journalInTools:!!(tools&&tools.querySelector('.chat-tools-body .chat-journal')),
                    shopInTools:!!(tools&&tools.querySelector('.chat-tools-body .chat-empty-shop')),
                    noteVisible:!!q('.chat-empty-note'),followVisible:!!q('.chat-empty-follow'),
                    duplicateTools:document.querySelectorAll('#chatTools').length,
                    overflowX:document.documentElement.scrollWidth>document.documentElement.clientWidth
                  };
                }""")
                print(label, info)
                if not info["allChipsVisible"]:
                    failures.append(f"{label} 开聊 chips 未完整进入首开可视区：{info}")
                if info["chipsIndex"] < 0 or info["toolsIndex"] < 0 or info["chipsIndex"] > info["toolsIndex"]:
                    failures.append(f"{label} chips/工具详情顺序错误：{info['kids']}")
                if info["scrollOverflow"] is None or info["scrollOverflow"] > 4:
                    failures.append(f"{label} 空态仍有内部滚动溢出：{info['scrollOverflow']}")
                for key in ("memInTools", "factsInTools", "journalInTools", "shopInTools", "toolsClosed"):
                    if not info[key]:
                        failures.append(f"{label} 工具归并缺失 {key}: {info}")
                if "小满记得" not in info["summary"] or info["summaryH"] < 43.5 or info["toolsH"] > 48:
                    failures.append(f"{label} 工具 summary/关闭态高度异常：{info}")
                if not info["followVisible"] or info["noteVisible"]:
                    failures.append(f"{label} 会话型跟进/便签去重异常：{info}")
                if info["duplicateTools"] != 1 or info["overflowX"]:
                    failures.append(f"{label} 工具详情重复或横向溢出：{info}")

                # 开聊后：整个 details 移栽到输入框上方；展开后功能仍真实可达。
                page.evaluate("() => chatBubble('me','我想问问最近工作')")
                page.wait_for_timeout(150)
                after = page.evaluate("""() => {
                  const q=s=>document.querySelector(s);
                  const sc=q('.side-chat'), tools=q('#chatTools'), row=q('.chat-input-row');
                  return {
                    emptyGone:!q('#chatEmpty'), toolsInSide:!!(sc&&tools&&tools.parentNode===sc),
                    beforeInput:!!(tools&&row&&tools.nextElementSibling===row),
                    toolsH:tools?tools.getBoundingClientRect().height:0,
                    factsInTools:!!(tools&&tools.querySelector('.chat-facts')),
                    journalInTools:!!(tools&&tools.querySelector('.chat-journal')),
                    looseFacts:!!(sc&&sc.querySelector(':scope > .chat-facts')),
                    looseJournal:!!(sc&&sc.querySelector(':scope > .chat-journal')),
                    count:document.querySelectorAll('#chatTools').length,
                    flowH:q('#chatFlow')?q('#chatFlow').getBoundingClientRect().height:0,
                    inputVisible:q('#chatInput')?q('#chatInput').getBoundingClientRect().bottom<=innerHeight:false
                  };
                }""")
                print(label + ' afterBubble', after)
                for key in ("emptyGone", "toolsInSide", "beforeInput", "factsInTools", "journalInTools", "inputVisible"):
                    if not after[key]:
                        failures.append(f"{label} 开聊后工具位异常 {key}: {after}")
                if after["looseFacts"] or after["looseJournal"] or after["count"] != 1:
                    failures.append(f"{label} 开聊后仍有散落/重复工具块：{after}")
                if after["toolsH"] > 48 or (label == "mobile667" and after["flowH"] < 390):
                    failures.append(f"{label} 工具条仍挤压对话流：{after}")
                page.evaluate("""() => {
                  document.querySelector('#chatTools').open=true;
                  document.querySelector('.chat-facts').open=true;
                  document.querySelector('.chat-journal').open=true;
                }""")
                page.wait_for_timeout(120)
                access = page.evaluate("""() => ({
                  forgetVisible:!!document.querySelector('.chat-fact-forget')&&document.querySelector('.chat-fact-forget').getBoundingClientRect().height>0,
                  journalInputVisible:!!document.querySelector('#journalInput')&&document.querySelector('#journalInput').getBoundingClientRect().height>0,
                  memoryChipH:document.querySelector('.chat-memory-chip')?document.querySelector('.chat-memory-chip').getBoundingClientRect().height:0,
                  inputVisible:document.querySelector('#chatInput').getBoundingClientRect().bottom<=innerHeight
                })""")
                print(label + ' toolsOpen', access)
                if not access["forgetVisible"] or not access["journalInputVisible"] or access["memoryChipH"] < 43.5 or not access["inputVisible"]:
                    failures.append(f"{label} 展开详情后功能不可达/触控不足：{access}")
                page.evaluate("""() => {
                  document.querySelector('#chatTools').open=false;
                }""")

                # 智能滚动：AI 追加不抢上翻阅读；回底钮恢复跟随。
                lt = json.dumps(long_text)
                page.evaluate(f"() => chatBubble('ai',{lt})")
                page.wait_for_timeout(150)
                first = page.evaluate("""() => {
                  const f=document.querySelector('#chatFlow');
                  return {gap:f.scrollHeight-f.scrollTop-f.clientHeight,hidden:document.querySelector('#chatJump').hidden};
                }""")
                if first["gap"] > 2 or not first["hidden"]:
                    failures.append(f"{label} 贴底时新回复未跟随/回底钮误亮：{first}")
                page.evaluate("() => { document.querySelector('#chatFlow').scrollTop=0; }")
                page.wait_for_timeout(160)
                page.evaluate(f"() => chatBubble('ai',{lt})")
                page.wait_for_timeout(160)
                up = page.evaluate("""() => {
                  const f=document.querySelector('#chatFlow'), b=document.querySelector('#chatJump');
                  const r=b.getBoundingClientRect();
                  return {top:f.scrollTop,gap:f.scrollHeight-f.scrollTop-f.clientHeight,
                    hidden:b.hidden,h:r.height,inputTop:document.querySelector('#chatInput').getBoundingClientRect().top,
                    toolsTop:document.querySelector('#chatTools')?document.querySelector('#chatTools').getBoundingClientRect().top:null,
                    btnBottom:r.bottom};
                }""")
                print(label + ' scrollUp', up)
                if up["top"] > 2 or up["gap"] < 300 or up["hidden"] or up["h"] < 43.5 or up["btnBottom"] > up["inputTop"] + 1:
                    failures.append(f"{label} 上翻后滚动被抢/回底钮异常：{up}")
                if up["toolsTop"] is not None and up["btnBottom"] > up["toolsTop"] + 1:
                    failures.append(f"{label} 回底钮压住工具详情：{up}")
                page.evaluate("() => document.querySelector('#chatJump').click()")
                page.wait_for_timeout(160)
                back = page.evaluate("""() => {
                  const f=document.querySelector('#chatFlow');
                  return {gap:f.scrollHeight-f.scrollTop-f.clientHeight,hidden:document.querySelector('#chatJump').hidden};
                }""")
                if back["gap"] > 2 or not back["hidden"]:
                    failures.append(f"{label} 回到底部失败：{back}")
                # 新话题重建空态：持久化工具不能造成重复 shop id，也不能保持展开。
                page.evaluate("() => _chatEmptyRebuild()")
                page.wait_for_timeout(180)
                rebuilt = page.evaluate("""() => {
                  const q=s=>document.querySelector(s), empty=q('#chatEmpty'), tools=q('#chatTools');
                  return {empty:!!empty,tools:document.querySelectorAll('#chatTools').length,
                    shopIds:document.querySelectorAll('#chatShopLine').length,
                    shopInTools:!!q('#chatTools .chat-empty-shop'),
                    toolsClosed:tools?!tools.open:false,
                    factsInTools:!!q('#chatTools .chat-facts'),journalInTools:!!q('#chatTools .chat-journal')};
                }""")
                print(label + ' rebuilt', rebuilt)
                if not rebuilt["empty"] or rebuilt["tools"] != 1 or rebuilt["shopIds"] != 1 or not rebuilt["shopInTools"] or not rebuilt["toolsClosed"] or not rebuilt["factsInTools"] or not rebuilt["journalInTools"]:
                    failures.append(f"{label} 新话题空态重建异常：{rebuilt}")
                if errors:
                    failures.append(label + " 页面 JS 错误：" + " | ".join(errors[:3]))
                ctx.close()

            # 久归便签但没有可点跟进时，也要保留情感接续且不把 chips 挤出屏。
            ctx = browser.new_context(viewport={"width": 390, "height": 667})
            ctx.add_init_script(rich_seed(with_event=False))
            page = ctx.new_page()
            page.goto(base, wait_until="domcontentloaded")
            page.wait_for_timeout(1400)
            page.evaluate("() => document.querySelector('.func-chat').click()")
            page.wait_for_timeout(450)
            note = page.evaluate("""() => {
              const q=s=>document.querySelector(s), empty=q('#chatEmpty'), er=empty.getBoundingClientRect();
              const chips=[...document.querySelectorAll('.chat-empty-chips .chat-chip')].map(x=>x.getBoundingClientRect());
              return {note:!!q('.chat-empty-note'),follow:!!q('.chat-empty-follow'),
                overflow:empty.scrollHeight-empty.clientHeight,
                chipsVisible:chips.every(r=>r.bottom<=er.bottom+1&&r.height>=43.5),
                shopInTools:!!q('#chatTools .chat-empty-shop')};
            }""")
            print('noteOnly', note)
            if not note["note"] or note["follow"] or not note["chipsVisible"] or note["overflow"] > 4 or not note["shopInTools"]:
                failures.append("久归便签独立态布局异常：" + str(note))
            ctx.close()
            browser.close()
    finally:
        srv.terminate()
        try:
            srv.wait(timeout=5)
        except subprocess.TimeoutExpired:
            srv.kill()
    if failures:
        print("probe_round27_chat_hierarchy FAIL")
        for f in failures:
            print(" -", f)
        return 1
    print("probe_round27_chat_hierarchy PASS")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
