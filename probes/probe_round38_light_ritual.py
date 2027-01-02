"""probe_round38_light_ritual.py — 第三十八轮轻仪式页体验闸。

用户可见口径：
  1. 每日一签深链/首访在 82KB 签文懒载时先给本地骨架，失败有本地图重试空态。
  2. 咒语册空册显示 6 个待收格，绝不写 undefined；今日念一遍约 44px。
  3. 签筒/答案书用本地奶油图；标题、翻页/分享/念一遍等结构图标走 SVG。
  4. 问事 chip、抽签、翻页、历史行、分享、木鱼动作触控约 44px 且无继承 margin。
  5. qian/ansb 历史默认折叠但 DOM 完整；打开后回看链不变。
  6. reduced-motion 下摇签/翻页入场无动画但结果仍出现；四视口无横溢。

退出码：0 全绿；1 有回归；2 环境不可用。
"""
from __future__ import annotations

import http.client
import os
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

from probes.probe_round27_chat_hierarchy import free_port  # noqa: E402
from probes.probe_round29_daily_card import expanded_seed  # noqa: E402

VPS = (("desktop", {"width": 1280, "height": 800}),
       ("mobile844", {"width": 390, "height": 844}),
       ("mobile667", {"width": 390, "height": 667}),
       ("narrow568", {"width": 320, "height": 568}))


def main() -> int:
    try:
        from playwright.sync_api import sync_playwright
    except ImportError:
        print("probe_round38_light_ritual SKIP-ENV: playwright 未安装")
        return 2
    app_port = next((p for p in range(8785, 8815) if free_port(p)), None)
    if app_port is None:
        print("probe_round38_light_ritual SKIP-ENV: 无空闲端口")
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
            print("probe_round38_light_ritual SKIP-ENV: 服务未就绪")
            return 2
        base = f"http://127.0.0.1:{app_port}"
        with sync_playwright() as pw:
            browser = pw.chromium.launch()

            # 1) 签文懒载 pending：第一帧必须是本地骨架，不是空白标题页。
            ctx = browser.new_context(viewport={"width": 390, "height": 844},
                                      service_workers="block")
            ctx.add_init_script(expanded_seed())
            page = ctx.new_page()
            page.route("**/static/qian_data.js*", lambda route: None)
            errors: list[str] = []
            page.on("pageerror", lambda e: errors.append(str(e)))
            page.goto(f"{base}/?view=qian", wait_until="domcontentloaded")
            page.wait_for_selector("#qianBox .qian-loading", timeout=8000)
            loading = page.evaluate(r"""() => {
              const q=s=>document.querySelector(s);
              return {
                img:q('#qianBox .qian-loading-img')?.getAttribute('src')||'',
                text:q('#qianBox')?.textContent||'',
                sk:document.querySelectorAll('#qianBox .qian-sk').length,
                blank:!(q('#qianBox')?.textContent||'').trim()
              };
            }""")
            print("qian loading", loading)
            if errors or not loading["img"].endswith("cream-icon-qian.jpg") or \
                    loading["sk"] != 3 or loading["blank"] or \
                    "签筒正在理签" not in loading["text"]:
                failures.append(f"每日一签懒载骨架缺失：{loading} errors={errors}")
            ctx.close()

            # 3) 四视口：每日一签触控/历史折叠/回看/无横溢。
            for label, vp in VPS:
                ctx = browser.new_context(viewport=vp)
                ctx.add_init_script(expanded_seed())
                page = ctx.new_page()
                errors = []
                page.on("pageerror", lambda e: errors.append(str(e)))
                page.goto(f"{base}/?view=qian", wait_until="domcontentloaded")
                page.wait_for_selector("#qianTube", timeout=10000)
                base_data = page.evaluate(r"""() => {
                  const q=s=>document.querySelector(s), qa=s=>Array.from(document.querySelectorAll(s));
                  const R=n=>{if(!n)return null;const r=n.getBoundingClientRect();return {h:r.height,w:r.width,mt:getComputedStyle(n).marginTop};};
                  return {
                    overflowX:document.documentElement.scrollWidth>document.documentElement.clientWidth,
                    tubeImg:q('.qian-tube-img')?.getAttribute('src')||'',
                    h2Use:q('#view-qian h2 use')?.getAttribute('href')||'',
                    chips:qa('.qian-tpick').map(R),
                    draw:R(q('.qian-draw')),
                    drawUse:q('.qian-draw use')?.getAttribute('href')||'',
                    emoji:/[\u{1F300}-\u{1FAFF}\u{2600}-\u{27BF}]/u.test((q('#qianBox')?.textContent||'')+(q('#view-qian h2')?.textContent||''))
                  };
                }""")
                page.evaluate("document.querySelector('.qian-draw').click()")
                page.wait_for_selector("#qianBox .qian-slip", timeout=8000)
                page.wait_for_timeout(80)
                after = page.evaluate(r"""() => {
                  const q=s=>document.querySelector(s), qa=s=>Array.from(document.querySelectorAll(s));
                  const R=n=>{if(!n)return null;const r=n.getBoundingClientRect();return {h:r.height,w:r.width,mt:getComputedStyle(n).marginTop};};
                  const hist=q('#qianBox details.qian-hist');
                  return {
                    no:q('#qianBox .qian-no')?.textContent||'',
                    share:R(q('[data-qian="share"]')),
                    shareUse:q('[data-qian="share"] use')?.getAttribute('href')||'',
                    det:q('#qianBox .qian-det summary')?.getBoundingClientRect().height||0,
                    histOpen:hist?.open,
                    histRows:qa('#qianBox .qian-hrow').length,
                    histSummary:hist?.querySelector('summary')?.textContent||'',
                    histH:hist?.querySelector('.qian-hrow')?.getBoundingClientRect().height||0,
                    emoji:/[\u{1F300}-\u{1FAFF}\u{2600}-\u{27BF}]/u.test(q('#qianBox')?.textContent||'')
                  };
                }""")
                print(label, "qian", base_data, after)
                if errors:
                    failures.append(f"{label} qian 页面 JS 错误：{errors}")
                if base_data["overflowX"] or base_data["emoji"] or \
                        not base_data["tubeImg"].endswith("cream-icon-qian.jpg") or \
                        base_data["h2Use"] != "#i-scroll" or \
                        base_data["drawUse"] != "#i-scroll":
                    failures.append(f"{label} 每日一签本地视觉/横溢回归：{base_data}")
                if not base_data["chips"] or any(
                        c["h"] < 43.0 or c["mt"] != "0px" for c in base_data["chips"]):
                    failures.append(f"{label} 问事 chip 触控/继承间距回归：{base_data}")
                if not base_data["draw"] or base_data["draw"]["h"] < 43.0 or \
                        base_data["draw"]["mt"] != "0px":
                    failures.append(f"{label} 抽签主动作触控回归：{base_data}")
                if "签" not in after["no"] or after["shareUse"] != "#i-download" or \
                        not after["share"] or after["share"]["h"] < 43.0 or \
                        after["share"]["mt"] != "0px" or after["emoji"]:
                    failures.append(f"{label} 签面/晒签触控与图标回归：{after}")
                if not after["histRows"] or after["histOpen"] or \
                        "条" not in after["histSummary"] or after["det"] < 43.0:
                    failures.append(f"{label} 签历史默认折叠/解曰触控回归：{after}")
                if after["histRows"]:
                    page.evaluate(
                        "document.querySelector('#qianBox details.qian-hist').open=true")
                    hh = page.evaluate(
                        "document.querySelector('#qianBox .qian-hrow')"
                        ".getBoundingClientRect().height")
                    page.evaluate(
                        "document.querySelector('#qianBox .qian-hrow').click()")
                    page.wait_for_selector("#qianBox .qian-review-tag", timeout=5000)
                    review = page.evaluate(
                        "document.querySelector('#qianBox .qian-review-tag use')"
                        "?.getAttribute('href')||''")
                    if hh < 43.0 or review != "#i-calendar":
                        failures.append(f"{label} 签历史回看触控/图标回归：h={hh} use={review}")
                ctx.close()

            # 4) 答案之书：本地书图、触控、折叠历史、reduced-motion 结果仍出。
            for reduce in (False, True):
                ctx = browser.new_context(viewport={"width": 390, "height": 844},
                                          reduced_motion="reduce" if reduce else "no-preference")
                ctx.add_init_script(expanded_seed())
                page = ctx.new_page()
                errors = []
                page.on("pageerror", lambda e: errors.append(str(e)))
                page.goto(f"{base}/?view=ansb", wait_until="domcontentloaded")
                page.wait_for_selector("#ansbQ", timeout=8000)
                before = page.evaluate(r"""() => {
                  const q=s=>document.querySelector(s);
                  const R=n=>{if(!n)return null;const r=n.getBoundingClientRect();return {h:r.height,w:r.width,mt:getComputedStyle(n).marginTop};};
                  return {
                    img:q('.ansb-book-img')?.getAttribute('src')||'',
                    input:R(q('#ansbQ')), flip:R(q('.ansb-flip')),
                    flipUse:q('.ansb-flip use')?.getAttribute('href')||'',
                    h2Use:q('#view-ansb h2 use')?.getAttribute('href')||'',
                    overflowX:document.documentElement.scrollWidth>document.documentElement.clientWidth,
                    emoji:/[\u{1F300}-\u{1FAFF}\u{2600}-\u{27BF}]/u.test((q('#ansbBox')?.textContent||'')+(q('#view-ansb h2')?.textContent||''))
                  };
                }""")
                page.fill("#ansbQ", "要继续吗")
                page.evaluate("document.querySelector('.ansb-flip').click()")
                page.wait_for_selector("#ansbBox .ansb-card", timeout=8000)
                card = page.evaluate(r"""() => {
                  const q=s=>document.querySelector(s), qa=s=>Array.from(document.querySelectorAll(s));
                  const hist=q('#ansbBox details.ansb-hist');
                  const card=q('#ansbBox .ansb-card');
                  const wasOpen=hist?.open;
                  if (hist) hist.open=true;
                  const rowH=q('#ansbBox .ansb-hrow')?.getBoundingClientRect().height||0;
                  if (hist) hist.open=!!wasOpen;
                  return {
                    answer:q('#ansbBox .ansb-answer')?.textContent||'',
                    anim:getComputedStyle(card).animationName,
                    acts:qa('#ansbBox .ansb-acts .ghost').map(b=>({h:b.getBoundingClientRect().height,
                      mt:getComputedStyle(b).marginTop,use:b.querySelector('use')?.getAttribute('href')||''})),
                    histOpen:wasOpen, rows:qa('#ansbBox .ansb-hrow').length,
                    rowH,
                    overflowX:document.documentElement.scrollWidth>document.documentElement.clientWidth,
                    emoji:/[\u{1F300}-\u{1FAFF}\u{2600}-\u{27BF}]/u.test(q('#ansbBox')?.textContent||'')
                  };
                }""")
                print("ansb reduce" if reduce else "ansb", before, card)
                if errors or before["overflowX"] or before["emoji"] or \
                        not before["img"].endswith("cream-icon-ansb.jpg") or \
                        before["h2Use"] != "#i-book" or before["flipUse"] != "#i-book":
                    failures.append(f"答案之书本地视觉/横溢回归 reduce={reduce}: {before} {errors}")
                if not before["input"] or before["input"]["h"] < 43.0 or \
                        not before["flip"] or before["flip"]["h"] < 43.0 or \
                        before["flip"]["mt"] != "0px":
                    failures.append(f"答案之书输入/翻页触控回归 reduce={reduce}: {before}")
                if len(card["answer"]) < 2 or card["overflowX"] or card["emoji"] or \
                        len(card["acts"]) != 2 or any(a["h"] < 43.0 or a["mt"] != "0px" for a in card["acts"]) or \
                        card["acts"][0]["use"] != "#i-book" or card["acts"][1]["use"] != "#i-download":
                    failures.append(f"答案卡/动作触控与图标回归 reduce={reduce}: {card}")
                if card["histOpen"] or not card["rows"] or card["rowH"] < 43.0:
                    failures.append(f"答案历史默认折叠/行触控回归 reduce={reduce}: {card}")
                if reduce and card["anim"] != "none":
                    failures.append(f"reduced-motion 下翻牌入场动画未降级：{card}")
                ctx.close()

            # 5) 咒语册空册：6 个待收格、不写 undefined、念一遍 44px。
            for label, vp in VPS:
                ctx = browser.new_context(viewport=vp)
                ctx.add_init_script(expanded_seed())
                page = ctx.new_page()
                errors = []
                page.on("pageerror", lambda e: errors.append(str(e)))
                page.goto(f"{base}/?view=mantra", wait_until="domcontentloaded")
                page.wait_for_selector("#mantraBookBody .mb-blank", timeout=8000)
                mb = page.evaluate(r"""() => {
                  const q=s=>document.querySelector(s), qa=s=>Array.from(document.querySelectorAll(s));
                  const b=q('#mantraBookBody [data-mb="today"]');
                  return {
                    text:q('#mantraBookBody')?.textContent||'',
                    undefined:(q('#mantraBookBody')?.textContent||'').includes('undefined'),
                    blanks:qa('#mantraBookBody .mb-blank').length,
                    hint:q('#mantraBookBody .mb-hint')?.textContent||'',
                    h:b?.getBoundingClientRect().height||0,
                    mt:b?getComputedStyle(b).marginTop:'',
                    use:b?.querySelector('use')?.getAttribute('href')||'',
                    h2Use:q('#view-mantra h2 use')?.getAttribute('href')||'',
                    overflowX:document.documentElement.scrollWidth>document.documentElement.clientWidth,
                    emoji:/[\u{1F300}-\u{1FAFF}\u{2600}-\u{27BF}]/u.test((q('#mantraBookBody')?.textContent||'')+(q('#view-mantra h2')?.textContent||''))
                  };
                }""")
                print(label, "mantra", mb)
                if errors or mb["undefined"] or mb["blanks"] != 6 or \
                        "6" not in mb["hint"] or "小心心" not in mb["hint"] or \
                        mb["emoji"] or mb["overflowX"] or mb["h2Use"] != "#i-beads":
                    failures.append(f"{label} 空咒语册待收格/undefined/图标回归：{mb} errors={errors}")
                if mb["h"] < 43.0 or mb["mt"] != "0px" or mb["use"] != "#i-beads":
                    failures.append(f"{label} 今日念一遍触控/图标回归：{mb}")
                ctx.close()

            # 6) 敲敲木鱼：紧凑但功能不变，分享 44px、本地图标。
            ctx = browser.new_context(viewport={"width": 390, "height": 844})
            ctx.add_init_script(expanded_seed())
            page = ctx.new_page()
            errors = []
            page.on("pageerror", lambda e: errors.append(str(e)))
            page.goto(f"{base}/?view=muyu", wait_until="domcontentloaded")
            page.wait_for_selector("#muyuBox .muyu-fish", timeout=8000)
            before_n = int(page.evaluate(
                "parseInt((document.querySelector('#muyuStats .muyu-stat-big')||{}).innerText||'0',10)||0"))
            page.evaluate("document.querySelector('#muyuBox .muyu-fish').click()")
            page.wait_for_timeout(180)
            my = page.evaluate(r"""() => {
              const q=s=>document.querySelector(s);
              const share=q('[data-muyu="share"]');
              return {
                count:parseInt((q('#muyuStats .muyu-stat-big')||{}).innerText||'0',10)||0,
                hint:q('.muyu-hint')?.textContent||'',
                fishImg:q('.muyu-fish img')?.getAttribute('src')||'',
                shareH:share?.getBoundingClientRect().height||0,
                shareMt:share?getComputedStyle(share).marginTop:'',
                shareUse:share?.querySelector('use')?.getAttribute('href')||'',
                h2Use:q('#view-muyu h2 use')?.getAttribute('href')||'',
                overflowX:document.documentElement.scrollWidth>document.documentElement.clientWidth,
                emoji:/[\u{1F300}-\u{1FAFF}\u{2600}-\u{27BF}]/u.test((q('#muyuBox')?.textContent||'')+(q('#view-muyu h2')?.textContent||''))
              };
            }""")
            print("muyu", my)
            if errors or my["count"] != before_n + 1 or \
                    not my["fishImg"].endswith("cream-icon-muyu.jpg") or \
                    my["h2Use"] != "#i-knock" or my["shareUse"] != "#i-download" or \
                    my["shareH"] < 43.0 or my["shareMt"] != "0px" or \
                    my["emoji"] or my["overflowX"] or "替你数着" not in my["hint"]:
                failures.append(f"敲敲木鱼计数/分享/图标/紧凑文案回归：{my} errors={errors}")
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
        print("probe_round38_light_ritual FAIL")
        for f in failures:
            print(" -", f)
        return 1
    print("probe_round38_light_ritual PASS")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
