#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""probe_round63_hehun_narrow_form.py — 第六十三轮极窄屏合婚表单回归。

判据：
1. 320px 下年/月/日/性别仍一行，且默认值的 scrollWidth 不超过 clientWidth+1。
2. 「最想问的事」收在 .hh-more 选填抽屉，展开后先于时辰，输入仍随提交发送。
3. 320×568 主 CTA 完整落在底部导航前；390/桌面不回退。
4. 合婚标题不再保留 92px 空位，抽屉关闭态保持紧凑且无横向溢出。

退出码：0 全绿；1 有回归；2 环境不可用。
"""
from __future__ import annotations

import http.client
import json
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


def main() -> int:
    try:
        from playwright.sync_api import sync_playwright
    except ImportError:
        print("probe_round63_hehun_narrow_form SKIP-ENV: playwright 未安装")
        return 2
    app_port = next((p for p in range(8876, 8905) if free_port(p)), None)
    if app_port is None:
        print("probe_round63_hehun_narrow_form SKIP-ENV: 无空闲端口")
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
            print("probe_round63_hehun_narrow_form SKIP-ENV: 服务未就绪")
            return 2
        base = f"http://127.0.0.1:{app_port}"

        audit_js = r"""() => {
          const q=s=>document.querySelector(s), qa=s=>Array.from(document.querySelectorAll(s));
          /* R212：R62/R63 量的是“点改后的完整编辑态”。已建档首层会把
           * 我侧收成摘要；先展开再测原一行生辰/宽度合同。收起态几何由
           * probe_round212_hehun_known_self 专门钉住。 */
          const sd=q('#hhSelfCompact'); if(sd) sd.open=true;
          const R=e=>{if(!e)return null;const x=e.getBoundingClientRect();return{x:x.x,y:x.y,w:x.width,h:x.height,bottom:x.bottom}};
          return {
            ox:document.documentElement.scrollWidth-document.documentElement.clientWidth,
            ctrls:qa('.hh-person input,.hh-person select').map(e=>({
              id:e.id,w:e.getBoundingClientRect().width,sw:e.scrollWidth,cw:e.clientWidth,
              pl:getComputedStyle(e).paddingLeft,val:e.value
            })),
            rows:qa('.hh-person .compact-birth-4').map(row=>({
              ys:[...row.querySelectorAll('.field')].map(e=>Math.round(e.getBoundingClientRect().y)),
              h:row.getBoundingClientRect().height
            })),
            h2Pad:getComputedStyle(q('#view-hehun .card h2')).paddingRight,
            h2H:q('#view-hehun .card h2').getBoundingClientRect().height,
            more:R(q('.hh-more')),summary:q('.hh-more summary')?.innerText.trim(),
            qInside:!!q('.hh-more #hh_question'),qVisible:q('#hh_question')?.checkVisibility()||false,
            submit:R(q('#hhSubmit')),nav:R(q('.bottom-nav')),celeb:R(q('#celebDrawer')),
            fav:R(q('#hhFavRow')),daily:R(q('#hhDailyBox'))
          };
        }"""

        with sync_playwright() as pw:
            browser = pw.chromium.launch()
            for label, vp, theme in (
                ("desktop1280", {"width": 1280, "height": 800}, ""),
                ("mobile390", {"width": 390, "height": 844}, ""),
                ("narrow320", {"width": 320, "height": 568}, ""),
                ("mobile390-dark", {"width": 390, "height": 844}, "dark"),
            ):
                ctx = browser.new_context(viewport=vp)
                seed = expanded_seed()
                # 顺序判据验收的是“已存 CP 的回访态”；R41 后收藏走
                # favorites_mirror_v1 本机镜像。旧 seed 只有 me，两个隐藏
                # 模块永远 0×0，顺序断言实际上不可能通过。
                _fav = [{
                    "id": "local:hehun:1995|5|20|9|女|1992|8|20|14|男|阿雪|TA",
                    "type": "hehun",
                    "ref_id": "1995|5|20|9|女|1992|8|20|14|男|阿雪|TA",
                    "title": "阿雪 × TA",
                    "created_at": "2027-01-01T00:00:00.000Z",
                }]
                seed += "\nlocalStorage.setItem('favorites_mirror_v1'," + \
                    json.dumps(json.dumps(_fav, ensure_ascii=False)) + ");"
                if theme:
                    seed += "\nlocalStorage.setItem('uiTheme','" + theme + "');"
                ctx.add_init_script(seed)
                page = ctx.new_page()
                errors: list[str] = []
                posts: list[str] = []
                page.on("pageerror", lambda e: errors.append(str(e)))
                page.on("request", lambda req: posts.append(req.post_data or "") if "/api/hehun" in req.url and req.method == "POST" else None)
                page.goto(base + "/?view=hehun", wait_until="domcontentloaded")
                page.wait_for_selector("#hhSubmit", timeout=10000)
                page.wait_for_timeout(900)
                d = page.evaluate(audit_js)
                print(label, "round63 form", d)
                if d["ox"] > 0:
                    failures.append(f"{label} 横向溢出：{d['ox']}")
                if d["h2Pad"] != "0px" or d["summary"] != "选填：问题/时辰/昵称":
                    failures.append(f"{label} 标题空位/抽屉文案回归：{d}")
                if not d["qInside"] or d["qVisible"]:
                    failures.append(f"{label} 问句未正确收入选填抽屉：{d}")
                if d["more"]["h"] > 62:
                    failures.append(f"{label} 选填抽屉关闭态过高：{d['more']}")
                for row in d["rows"]:
                    if len(set(row["ys"])) != 1:
                        failures.append(f"{label} 必填生辰未保持一行：{row}")
                for ctl in d["ctrls"]:
                    if label == "narrow320":
                        if ctl["sw"] > ctl["cw"] + 1:
                            failures.append(f"{label} 输入内容被裁切：{ctl}")
                        if ctl["pl"] != "5px":
                            failures.append(f"{label} 窄屏输入 padding 未生效：{ctl}")
                if label == "narrow320" and d["submit"]["bottom"] >= d["nav"]["y"]:
                    failures.append(f"{label} 主 CTA 未完整进入底部导航前：submit={d['submit']} nav={d['nav']}")
                if label.startswith("mobile390") and d["submit"]["bottom"] >= d["nav"]["y"]:
                    failures.append(f"{label} 主 CTA 触碰底部导航：submit={d['submit']} nav={d['nav']}")
                if not (d["submit"]["y"] < d["celeb"]["y"] < d["fav"]["y"] < d["daily"]["y"]):
                    failures.append(f"{label} 主任务/明星/留存顺序回归：{d}")

                page.evaluate("document.querySelector('.hh-more').open=true")
                open_state = page.evaluate(r"""() => {
                  const q=s=>document.querySelector(s), R=e=>e?e.getBoundingClientRect():null;
                  return {q:R(q('#hh_question')),hour:R(q('#hh_a_hour')),
                    qVisible:q('#hh_question')?.checkVisibility()||false};
                }""")
                if not open_state["qVisible"] or not (open_state["q"]["y"] < open_state["hour"]["y"]):
                    failures.append(f"{label} 展开后问句未先于时辰：{open_state}")

                if label == "narrow320":
                    page.fill("#hh_question", "我们能结婚吗")
                    page.fill("#hh_b_year", "1992")
                    page.fill("#hh_b_month", "8")
                    page.fill("#hh_b_day", "20")
                    page.select_option("#hh_a_gender", "女")
                    page.select_option("#hh_b_gender", "男")
                    page.evaluate("document.querySelector('#hhSubmit').click()")
                    page.wait_for_selector("#hhResult .hh-gauge", timeout=15000)
                    payload = {}
                    if posts:
                        try:
                            payload = json.loads(posts[-1])
                        except Exception:
                            payload = {}
                    if payload.get("question") != "我们能结婚吗":
                        failures.append(f"{label} 抽屉内问句未随提交发送：{posts[-1] if posts else '无POST'}")
                if errors:
                    failures.append(label + " 页面 JS 错误：" + " | ".join(errors[:3]))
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
        print("probe_round63_hehun_narrow_form FAIL")
        for f in failures:
            print(" -", f)
        return 1
    print("probe_round63_hehun_narrow_form PASS desktop/mobile/narrow/dark")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
