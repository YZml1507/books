#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""probe_round62_hehun_form_groups.py — 第六十二轮合婚表单分组回归。

判据：
1. 两个必填生辰组必须是 fieldset+legend「我 / TA」，label 不再重复长前缀。
2. 320px 仍保持年月日性别同一行，主 CTA 较 Round62 前显著前移；390px 主 CTA 不被底部导航压住。
3. 「最想问的事」仍在选填抽屉内并先于时辰；提交/二级按钮保持 44px 级触达。
4. 明星合盘先于测过 CP/今日合拍；填写性别后真实提交仍出合拍结果。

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

REF = "1995|5|20|9|女|1992|8|20||男|阿雪|||||"


def seed_with_cp(theme: str = "") -> str:
    fav = json.dumps([{"id": 3901, "type": "hehun", "ref_id": REF, "title": "阿雪 × TA"}], ensure_ascii=False)
    js = expanded_seed() + "\n" + "localStorage.setItem('favorites_mirror_v1'," + json.dumps(fav) + ");"
    if theme:
        js += "localStorage.setItem('uiTheme','" + theme + "');"
    return js


def main() -> int:
    try:
        from playwright.sync_api import sync_playwright
    except ImportError:
        print("probe_round62_hehun_form_groups SKIP-ENV: playwright 未安装")
        return 2
    app_port = next((p for p in range(8876, 8905) if free_port(p)), None)
    if app_port is None:
        print("probe_round62_hehun_form_groups SKIP-ENV: 无空闲端口")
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
            print("probe_round62_hehun_form_groups SKIP-ENV: 服务未就绪")
            return 2
        base = f"http://127.0.0.1:{app_port}"

        audit_js = r"""() => {
          const q=s=>document.querySelector(s), qa=s=>Array.from(document.querySelectorAll(s));
          /* R212：R62/R63 量的是“点改后的完整编辑态”。已建档首层会把
           * 我侧收成摘要；先展开再测原一行生辰/宽度合同。收起态几何由
           * probe_round212_hehun_known_self 专门钉住。 */
          const sd=q('#hhSelfCompact'); if(sd) sd.open=true;
          const R=e=>{if(!e)return null;const x=e.getBoundingClientRect();return{x:x.x,y:x.y,w:x.width,h:x.height,bottom:x.bottom}};
          const people=qa('.hh-person');
          return {
            ox:document.documentElement.scrollWidth-document.documentElement.clientWidth,
            vh:innerHeight,
            people:people.map(fs=>({
              tag:fs.tagName,legend:fs.querySelector('legend')?.textContent.trim(),
              h:R(fs).h,rowH:R(fs.querySelector('.compact-birth-4')).h,
              labels:[...fs.querySelectorAll('.field > label')].map(e=>e.textContent.trim()),
              ys:[...fs.querySelectorAll('.field')].map(e=>Math.round(e.getBoundingClientRect().y)),
              placeholder:fs.querySelector('select option')?.textContent.trim()
            })),
            more:R(q('.hh-more')),qInside:!!q('.hh-more #hh_question'),qVisible:q('#hh_question')?.checkVisibility()||false,
            submit:R(q('#hhSubmit')),save:R(q('#hhSavePartner')),
            celeb:R(q('#celebDrawer')),fav:R(q('#hhFavRow')),daily:R(q('#hhDailyBox')),nav:R(q('.bottom-nav')),
            aw:q('#hh_a_gender')?.getBoundingClientRect().width||0,
            bw:q('#hh_b_gender')?.getBoundingClientRect().width||0,
            saveText:q('#hhSavePartner')?.innerText.trim(),
            drawerText:q('#view-hehun details.pro-drawer summary')?.innerText.trim()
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
                ctx.add_init_script(seed_with_cp(theme))
                ctx.route("**/api/user/prefs*", lambda route: route.fulfill(
                    status=200, content_type="application/json",
                    body=json.dumps({"favorites": []}, ensure_ascii=False)))
                page = ctx.new_page()
                errors: list[str] = []
                page.on("pageerror", lambda e: errors.append(str(e)))
                page.goto(base + "/?view=hehun", wait_until="domcontentloaded")
                page.wait_for_selector("#hhSubmit", timeout=10000)
                page.wait_for_timeout(1100)
                d = page.evaluate(audit_js)
                if d["ox"] > 0:
                    failures.append(f"{label} 合婚横向溢出：{d['ox']}")
                if len(d["people"]) != 2 or [p["legend"] for p in d["people"]] != ["我", "TA"]:
                    failures.append(f"{label} 我/TA fieldset 分组缺失：{d['people']}")
                for pi, person in enumerate(d["people"]):
                    if person["tag"] != "FIELDSET" or person["labels"] != ["出生年", "月", "日", "性别"]:
                        failures.append(f"{label} 第{pi+1}组 label 语义回归：{person}")
                    if person["placeholder"] != "性别":
                        failures.append(f"{label} 第{pi+1}组性别占位回归：{person['placeholder']}")
                    if len(set(person["ys"])) != 1 or person["rowH"] > 74:
                        failures.append(f"{label} 第{pi+1}组未保持一行：{person}")
                if not d["more"] or not d["submit"] or not d["qInside"] or d["qVisible"] or \
                        not (d["more"]["y"] < d["submit"]["y"]):
                    failures.append(f"{label} 选填抽屉/提交顺序回归：{d}")
                if d["submit"]["h"] < 43 or d["save"]["h"] < 43:
                    failures.append(f"{label} 触达高度回归：submit={d['submit']} save={d['save']}")
                if label == "narrow320":
                    if d["submit"]["y"] >= 650:
                        failures.append(f"{label} 主 CTA 前移不足：{d['submit']}")
                    if d["aw"] < 56 or d["bw"] < 56:
                        failures.append(f"{label} 窄屏性别控件过窄：{d['aw']}/{d['bw']}")
                else:
                    if d["aw"] < 90 or d["bw"] < 90:
                        failures.append(f"{label} 性别控件宽度回归：{d['aw']}/{d['bw']}")
                if label.startswith("mobile390") and d["submit"]["bottom"] > d["nav"]["y"]:
                    failures.append(f"{label} 主 CTA 被底部导航压住：submit={d['submit']} nav={d['nav']}")
                if not (d["celeb"]["y"] < d["fav"]["y"] < d["daily"]["y"]):
                    failures.append(f"{label} 明星合盘未先于留存模块：{d}")
                # R78：次行动窄屏不再被导航压住，文案收成「只存 TA 生日」；
                # 「不测/本地」完整含义保留在 title。
                if d["saveText"] != "只存 TA 生日" or d["drawerText"] != "选填：问题/时辰/昵称":
                    failures.append(f"{label} 精简文案回归：{d['saveText']} / {d['drawerText']}")
                if label == "mobile390":
                    page.fill("#hh_b_year", "1992")
                    page.fill("#hh_b_month", "8")
                    page.fill("#hh_b_day", "20")
                    page.select_option("#hh_a_gender", "女")
                    page.select_option("#hh_b_gender", "男")
                    page.evaluate("document.querySelector('#hhSubmit').click()")
                    page.wait_for_selector("#hhResult .hh-gauge", timeout=15000)
                    result = page.evaluate("({gauge:!!document.querySelector('#hhResult .hh-gauge'),ox:document.documentElement.scrollWidth-document.documentElement.clientWidth})")
                    if not result["gauge"] or result["ox"] > 0:
                        failures.append(f"{label} 分组后提交链路回归：{result}")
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
        print("probe_round62_hehun_form_groups FAIL")
        for f in failures:
            print(" -", f)
        return 1
    print("probe_round62_hehun_form_groups PASS desktop/mobile/narrow/dark")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
