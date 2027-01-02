"""probe_round24_result_hierarchy.py — 第二十四轮结果页手账化闸。

用户可见口径：
  1. 八字结果先读结论与四柱，再看分享/专业细节；日主人设显示本地小熊插画。
  2. 塔罗分享钮不再借 absolute 飞回标题旁；单牌不出现复数串牌模板。
  3. 异步 AI 解读落在结果卡内部、收口动作之前。
  4. 今日穿搭展开不再被 999px 药丸切字。

退出码：0 全绿；1 有回归；2 环境不可用。
"""
from __future__ import annotations

import datetime as dt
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


def free_port(p: int) -> bool:
    with socket.socket() as s:
        return s.connect_ex(("127.0.0.1", p)) != 0


def main() -> int:
    try:
        from playwright.sync_api import sync_playwright
    except ImportError:
        print("probe_round24_result_hierarchy SKIP-ENV: playwright 未安装")
        return 2
    app_port = next((p for p in range(8760, 8785) if free_port(p)), None)
    if app_port is None:
        print("probe_round24_result_hierarchy SKIP-ENV: 无空闲端口")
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
            print("probe_round24_result_hierarchy SKIP-ENV: 服务未就绪")
            return 2
        base = f"http://127.0.0.1:{app_port}"
        today = dt.date.today().isoformat()
        with sync_playwright() as pw:
            browser = pw.chromium.launch()
            for label, vp in (("desktop", {"width": 1280, "height": 800}),
                              ("mobile844", {"width": 390, "height": 844}),
                              ("mobile667", {"width": 390, "height": 667})):
                ctx = browser.new_context(viewport=vp)
                ctx.add_init_script(
                    "localStorage.setItem('xmguest','1');"
                    "localStorage.setItem('me',JSON.stringify({y:1998,m:5,d:21,h:10,g:'女',n:'阿雪'}));"
                    "localStorage.setItem('dailyRevealed:" + today + "','1');"
                    "localStorage.setItem('checkin:" + today + "','安');")
                page = ctx.new_page()
                errors: list[str] = []
                page.on("pageerror", lambda e: errors.append(str(e)))
                page.goto(base, wait_until="domcontentloaded")
                page.wait_for_timeout(1000)

                # ── 八字：速览/人设/正文优先，分享与细看后置。
                page.evaluate("() => showView('bazi')")
                page.wait_for_timeout(160)
                try:
                    page.select_option("#gender", "女")
                except Exception:
                    pass
                page.click("#submit")
                page.wait_for_selector(".bazi-result-card", timeout=10000)
                page.wait_for_timeout(500)
                binfo = page.evaluate("""() => {
                  const q=s=>document.querySelector(s);
                  const y=e=>e?e.getBoundingClientRect().top+scrollY:null;
                  const card=q('.bazi-result-card'), warm=q('.bazi-result-card .warm-wrap');
                  const img=q('.bazi-persona-img');
                  const acts=q('.bazi-result-card .result-share-actions');
                  const detail=q('.result-detail-zone');
                  const txt=(q('.bazi-persona-nick')||{}).textContent||'';
                  return {
                    deco:!!q('.bazi-result-card .deco-banner.deco-bazi'),
                    cardY:y(card), warmY:y(warm), warmRel:warm&&card?y(warm)-y(card):null,
                    actionsY:y(acts), detailY:y(detail),
                    imgSrc:img?img.getAttribute('src'):null,
                    imgOk:!!img && img.complete && img.naturalWidth>40,
                    imgBox:img?img.getBoundingClientRect().toJSON():null,
                    persona:txt,
                    hi:(q('.bazi-persona-hi')||{}).textContent||'',
                    dupIntro:card && txt ? card.innerText.includes('你是「'+txt+'」') : false,
                    pillar:!!q('.bazi-pillar-strip .pill'),
                    detailKids:detail?{
                      paipan:!!detail.querySelector('.paipan-fold'),
                      plate:!!detail.querySelector('.plate-fold'),
                      pro:!!detail.querySelector('.warm-pro-fold'),
                      kline:!!detail.querySelector('.kline-fold')
                    }:null,
                    sharePosition:acts?getComputedStyle(acts).position:null,
                    actionIds:[...document.querySelectorAll('.bazi-result-card .result-share-actions button')].map(b=>b.id),
                    personaMap:(()=>{const want={'甲':'wood','乙':'wood','丙':'fire','丁':'fire','戊':'earth','己':'earth','庚':'metal','辛':'metal','壬':'water','癸':'water'};return Object.entries(want).filter(([k,v])=>!window._BAZI_PERSONAS||!window._BAZI_PERSONAS[k]||window._BAZI_PERSONAS[k].art!==v).map(x=>x[0]);})()
                  };
                }""")
                print(label, "bazi", binfo)
                if binfo["deco"]:
                    failures.append(f"{label} 八字纯装饰 banner 仍占首屏")
                if not binfo["imgOk"] or not (binfo["imgSrc"] or "").startswith("/static/cream/persona-"):
                    failures.append(f"{label} 日主人设插画未加载：{binfo}")
                if binfo["personaMap"]:
                    failures.append(f"{label} 日干到五行插画映射错误：{binfo['personaMap']}")
                if not binfo["hi"].startswith("高光时刻："):
                    failures.append(f"{label} 人设高光时刻未并入卡片：{binfo}")
                if binfo["dupIntro"]:
                    failures.append(f"{label} 正文仍原句复述人设开场：{binfo}")
                if not binfo["pillar"]:
                    failures.append(f"{label} 四柱速览缺失")
                if binfo["warmRel"] is None or binfo["warmRel"] > 620:
                    failures.append(f"{label} 八字正文仍被挤出首屏前置区：{binfo['warmRel']}")
                if binfo["actionsY"] is None or binfo["warmY"] is None or binfo["actionsY"] <= binfo["warmY"]:
                    failures.append(f"{label} 八字分享动作未后置到正文后：{binfo}")
                ids = binfo.get("actionIds") or []
                if len(ids) != len(set(ids)):
                    failures.append(f"{label} 八字结果动作 id 重复：{ids}")
                if "saZoneToggle" in ids and "shareBazi" in ids and ids.index("saZoneToggle") > ids.index("shareBazi"):
                    failures.append(f"{label} 读盘动作仍排在分享海报后：{ids}")
                if binfo["detailY"] is None or binfo["actionsY"] is None or binfo["detailY"] <= binfo["actionsY"]:
                    failures.append(f"{label} 细看命盘分组未落在分享动作后：{binfo}")
                if not binfo["detailKids"] or not all(binfo["detailKids"].values()):
                    failures.append(f"{label} 细看命盘分组缺折叠件：{binfo['detailKids']}")

                # ── 塔罗三牌：分享视觉位置在尾部，牌面高度一致，AI 手工插槽进卡内。
                page.evaluate("() => showView('tarot')")
                page.wait_for_timeout(160)
                page.fill("#tr_question", "这段感情怎么走？")
                page.click("#trQ3")
                page.wait_for_selector(".tarot-result-card", timeout=10000)
                page.wait_for_timeout(400)
                t3 = page.evaluate("""() => {
                  const q=s=>document.querySelector(s), qa=s=>[...document.querySelectorAll(s)];
                  const y=e=>e?e.getBoundingClientRect().top+scrollY:null;
                  const card=q('.tarot-result-card'), grid=q('.tarot-grid'), share=q('#shareTarot');
                  insertAiPolish('trResult','这是一段测试补充。');
                  const ai=q('#trResult .ai-polish'), tail=q('.tarot-result-card .tail-hook');
                  return {
                    shareY:y(share), gridY:y(grid), gridH:grid?grid.getBoundingClientRect().height:0,
                    sharePos:share?getComputedStyle(share).position:null,
                    shareInCard:!!(share && share.closest('.tarot-result-card')),
                    aiInCard:!!(ai && ai.closest('.tarot-result-card')),
                    aiBeforeTail:!!(ai && tail && (y(ai)+ai.getBoundingClientRect().height <= y(tail)+2)),
                    tartHeights:qa('.tarot-grid-three .tart').map(e=>Math.round(e.offsetHeight)),
                    warmY:y(q('.tarot-result-card .warm-wrap')),
                    crossY:y(q('.tarot-result-card .cross-ref')),
                    deep:!!q('.tarot-deep')
                  };
                }""")
                print(label, "tarot3", t3)
                if t3["sharePos"] == "absolute" or t3["shareY"] is None or t3["shareY"] < t3["gridY"] + t3["gridH"]:
                    failures.append(f"{label} 塔罗分享钮仍飞回顶部/压在牌阵前：{t3}")
                if not t3["aiInCard"]:
                    failures.append(f"{label} 异步 AI 解读仍落在塔罗卡外：{t3}")
                if t3["crossY"] is not None and t3["warmY"] is not None and t3["crossY"] < t3["warmY"]:
                    failures.append(f"{label} 塔罗串台提示仍压在核心解读前：{t3}")
                if t3["tartHeights"] and max(t3["tartHeights"]) - min(t3["tartHeights"]) > 2:
                    failures.append(f"{label} 三牌插画高度仍参差：{t3['tartHeights']}")

                # ── 塔罗单牌：不出现复数串牌和“第1张”冗余标签。
                page.fill("#tr_question", "今天适合表白吗？")
                page.click("#trQ1")
                page.wait_for_timeout(700)
                t1 = page.evaluate("""() => {
                  const q=s=>document.querySelector(s), y=e=>e?e.getBoundingClientRect().top+scrollY:null;
                  return {
                    deep:!!q('.tarot-result-card .tarot-deep'),
                    pos:(q('.tarot-result-card .tarot-pos')||{}).textContent||'',
                    draws:document.querySelectorAll('.tarot-result-card .tarot-cell').length,
                    warmY:y(q('.tarot-result-card .warm-wrap')),
                    crossY:y(q('.tarot-result-card .cross-ref')),
                    crossText:(q('.tarot-result-card .cross-ref')||{}).textContent||''
                  };
                }""")
                print(label, "tarot1", t1)
                if t1["deep"]:
                    failures.append(f"{label} 单牌仍出现复数串牌模板：{t1}")
                if "第1张" in t1["pos"]:
                    failures.append(f"{label} 单牌仍标第1张：{t1}")
                if t1["crossY"] is not None and t1["warmY"] is not None and t1["crossY"] < t1["warmY"]:
                    failures.append(f"{label} 单牌串台提示仍压在核心解读前：{t1}")
                if "多数正位" in t1["crossText"] or "正逆各半" in t1["crossText"]:
                    failures.append(f"{label} 单牌串台仍用复数比例口吻：{t1}")

                # ── 今日穿搭：展开时外层不再是巨型 999px 药丸。
                page.evaluate("() => showView('home')")
                page.wait_for_timeout(500)
                outfit = page.evaluate("""() => {
                  const item=document.querySelector('#dailyOutfit');
                  const det=item && item.querySelector('.outfit-kit');
                  if (!item || !det) return {present:false};
                  det.open=true;
                  const cs=getComputedStyle(item), r=item.getBoundingClientRect().toJSON();
                  return {present:true, radius:cs.borderBottomLeftRadius,
                    width:r.width, height:r.height, cls:item.className};
                }""")
                print(label, "outfit", outfit)
                if outfit["present"]:
                    try:
                        radius = float(str(outfit["radius"]).replace("px", ""))
                        if radius > 30:
                            failures.append(f"{label} 穿搭展开仍是药丸/椭圆：{outfit}")
                    except Exception:
                        pass
                    if outfit["width"] < 250:
                        failures.append(f"{label} 穿搭展开未整行铺开：{outfit}")
                if errors:
                    failures.append(label + " 页面 JS 错误：" + " | ".join(errors[:3]))
                ctx.close()
            browser.close()
    finally:
        srv.terminate()
        try:
            srv.wait(timeout=5)
        except subprocess.TimeoutExpired:
            srv.kill()
    if failures:
        print("probe_round24_result_hierarchy FAIL")
        for f in failures:
            print(" -", f)
        return 1
    print("probe_round24_result_hierarchy PASS")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
