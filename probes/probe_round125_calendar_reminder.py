#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""R125 日历提醒恢复回归。

判据：
1. 「把铺子留在手边」展开后提醒卡可见，开张提醒是可逆 toggle；两个入口状态同步。
2. 用户可选 08:30/12:30/21:00；软提醒不得把已选钟点重置回 21:00，也不得偷写未选择的日历时间偏好。
3. `dailyIcs` 产出真实 xiaoman-remind.ics：CRLF、固定 UID、明天起
   每日 30 次、15 分钟事件、VALARM、UTF-8 折叠行不超过 75 octets。
4. 320px/桌面无横向溢出，提醒相关控件命中高度不低于 44px。
"""
import http.client
import json
import os
from pathlib import Path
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

BASE_SEED = (
    "localStorage.clear();"
    "localStorage.setItem('xmguest','1');"
    "localStorage.setItem('welcomed','1');"
    "localStorage.setItem('birthdayGifted','1');"
    "localStorage.setItem('me',JSON.stringify({y:1990,m:5,d:15,h:10,g:'f',n:'阿雪'}));"
)

AUDIT = r"""() => {
  const q=s=>document.querySelector(s);
  const qa=s=>[...document.querySelectorAll(s)];
  const R=e=>{if(!e)return null;const r=e.getBoundingClientRect();return{x:+r.x.toFixed(1),y:+r.y.toFixed(1),b:+r.bottom.toFixed(1),h:+r.height.toFixed(1),w:+r.width.toFixed(1),vis:e.checkVisibility()}};
  const row=q('#notifySoftRow'), soft=q('#notifySoftAsk'), cal=q('#dailyIcs');
  return {
    ox:document.documentElement.scrollWidth-document.documentElement.clientWidth,
    rowHidden:!!(row&&row.hidden),
    soft:soft?{...R(soft),txt:soft.textContent,pressed:soft.getAttribute('aria-pressed'),title:soft.title}:null,
    cal:cal?{...R(cal),txt:cal.textContent}:null,
    times:qa('.notify-time-opt').map(b=>({...R(b),txt:b.textContent,t:b.dataset.t,pressed:b.getAttribute('aria-pressed')})),
    note:(row&&row.querySelector('p')||{textContent:''}).textContent,
    remindKey:localStorage.getItem('remind:1'),
    timeKey:localStorage.getItem('notify:time'),
    checkinRemind:(q('#checkinRemind')||{textContent:''}).textContent
  };
}"""


def start_server():
    app_port = next((p for p in range(9936, 9975) if free_port(p)), None)
    if app_port is None:
        raise RuntimeError("无空闲端口")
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
    deadline = time.time() + 90
    while time.time() < deadline:
        try:
            c = http.client.HTTPConnection("127.0.0.1", app_port, timeout=3)
            c.request("GET", "/api/health")
            if c.getresponse().status == 200:
                return srv, f"http://127.0.0.1:{app_port}"
        except Exception:
            time.sleep(0.5)
    srv.terminate()
    raise RuntimeError("服务未就绪")


def open_page(browser, base, width=320, height=568, color_scheme="light"):
    ctx = browser.new_context(
        viewport={"width": width, "height": height}, service_workers="block",
        timezone_id="Asia/Shanghai", locale="zh-CN", color_scheme=color_scheme)
    ctx.add_init_script(BASE_SEED)
    page = ctx.new_page()
    errors = []
    page.on("pageerror", lambda e: errors.append(str(e)))
    page.goto(base + "/", wait_until="domcontentloaded")
    # R128：提醒控件收进「把铺子留在手边」折叠区；像用户一样先展开，
    # 再验证 Round125 的真实日历/软提醒能力。
    page.wait_for_selector("#retentionDrawer", timeout=10000)
    if not page.evaluate("() => document.getElementById('retentionDrawer')?.open"):
        page.click("#retentionDrawer > summary")
    page.wait_for_selector("#dailyIcs", state="visible", timeout=10000)
    page.wait_for_timeout(900)
    return ctx, page, errors


def unfold_ics(text):
    lines = text.split("\r\n")
    out = []
    for line in lines:
        if not line:
            continue
        if line.startswith(" ") and out:
            out[-1] += line[1:]
        else:
            out.append(line)
    return lines, out


def main() -> int:
    try:
        from playwright.sync_api import sync_playwright
    except ImportError:
        print("probe_round125_calendar_reminder SKIP-ENV: playwright 未安装")
        return 2
    failures = []
    try:
        srv, base = start_server()
    except RuntimeError as exc:
        print("probe_round125_calendar_reminder SKIP-ENV:", exc)
        return 2
    try:
        with sync_playwright() as pw:
            browser = pw.chromium.launch()
            ctx, page, errors = open_page(browser, base, width=320, height=568)
            st = page.evaluate(AUDIT)
            print("initial", json.dumps(st, ensure_ascii=False))
            if errors:
                failures.append(f"初始场景 JS错误：{errors[:2]}")
            if st["ox"] > 0:
                failures.append(f"320px 横向溢出 {st['ox']}")
            if st["rowHidden"] or not st["soft"] or not st["cal"]:
                failures.append(f"提醒卡/按钮未露出：{st}")
            if not st["soft"] or st["soft"]["txt"] != "打开铺子时提醒我" or st["soft"]["pressed"] != "false":
                failures.append(f"开张提醒初始状态错误：{st['soft']}")
            if not st["cal"] or "21:00" not in st["cal"]["txt"]:
                failures.append(f"日历按钮默认钟点错误：{st['cal']}")
            hit = [x for x in st["times"] if x["t"] == "21:00"]
            if len(st["times"]) != 3 or not hit or hit[0]["pressed"] != "true":
                failures.append(f"时间 chips 初始态错误：{st['times']}")
            for row in [st["soft"], st["cal"]] + st["times"]:
                if row and row["h"] < 43.5:
                    failures.append(f"提醒控件触控高度不足：{row}")
            if "不用通知权限" not in st["note"] or "不能发系统通知" not in st["note"]:
                failures.append(f"诚实边界说明缺失：{st['note']}")

            # 先验默认路径：只开「开张提醒」不该偷偷写入日历时间偏好；
            # 21:00 只是日历按钮的内存默认值，不是一个已选的日历承诺。
            page.click("#notifySoftAsk")
            page.wait_for_timeout(350)
            st = page.evaluate(AUDIT)
            print("soft-on-default", json.dumps(st, ensure_ascii=False))
            if st["remindKey"] != "1" or st["timeKey"] is not None or "21:00" not in st["cal"]["txt"]:
                failures.append(f"软提醒默认开启偷写日历时间：{st}")
            page.click("#notifySoftAsk")
            page.wait_for_timeout(300)
            st = page.evaluate(AUDIT)
            if st["remindKey"] is not None or st["timeKey"] is not None:
                failures.append(f"软提醒默认关闭后状态污染：{st}")

            page.click('.notify-time-opt[data-t="08:30"]')
            page.wait_for_timeout(300)
            st = page.evaluate(AUDIT)
            print("time-selected", json.dumps(st, ensure_ascii=False))
            if st["timeKey"] != "08:30" or "08:30" not in st["cal"]["txt"]:
                failures.append(f"选择 08:30 未同步：{st}")
            hit = [x for x in st["times"] if x["t"] == "08:30"]
            if not hit or hit[0]["pressed"] != "true":
                failures.append(f"08:30 pressed 状态错误：{st['times']}")

            page.click("#notifySoftAsk")
            page.wait_for_timeout(500)
            st = page.evaluate(AUDIT)
            print("soft-on", json.dumps(st, ensure_ascii=False))
            if st["remindKey"] != "1" or st["timeKey"] != "08:30":
                failures.append(f"软提醒开启误改时间/状态：{st}")
            if st["soft"]["txt"] != "打开提醒已开" or st["soft"]["pressed"] != "true":
                failures.append(f"底部软提醒开启态未同步：{st['soft']}")
            if st["checkinRemind"] != "打开提醒已开":
                failures.append(f"手账提醒开启态未同步：{st['checkinRemind']}")
            if st["rowHidden"]:
                failures.append("开启软提醒后整行被隐藏，日历入口消失")

            page.click("#notifySoftAsk")
            page.wait_for_timeout(500)
            st = page.evaluate(AUDIT)
            print("soft-off", json.dumps(st, ensure_ascii=False))
            if st["remindKey"] is not None or st["soft"]["pressed"] != "false":
                failures.append(f"软提醒关闭失败：{st}")
            if st["checkinRemind"] != "打开铺子时提醒我":
                failures.append(f"手账提醒关闭态未同步：{st['checkinRemind']}")

            expected_dt = page.evaluate("""() => {
              const d=new Date(); d.setDate(d.getDate()+1);
              const p=n=>String(n).padStart(2,'0');
              return d.getFullYear()+p(d.getMonth()+1)+p(d.getDate());
            }""")
            page.click('.notify-time-opt[data-t="08:30"]')
            page.wait_for_timeout(120)
            with page.expect_download(timeout=10000) as dl_info:
                page.click("#dailyIcs")
            download = dl_info.value
            if download.suggested_filename != "xiaoman-remind.ics":
                failures.append(f"ics 文件名错误：{download.suggested_filename}")
            path = download.path()
            raw = Path(path).read_bytes()
            text = raw.decode("utf-8")
            lines, unfolded = unfold_ics(text)
            print("ics-lines", json.dumps(unfolded, ensure_ascii=False))
            if "\n" in text.replace("\r\n", "") or "\r" in text.replace("\r\n", ""):
                failures.append("ics 存在裸 CR/LF，未全量使用 CRLF")
            too_long = [(len(x.encode("utf-8")), x[:40]) for x in lines if len(x.encode("utf-8")) > 75]
            if too_long:
                failures.append(f"ics 物理行超过 75 octets：{too_long[:3]}")
            required = [
                "BEGIN:VCALENDAR",
                "VERSION:2.0",
                "PRODID:-//xiaoman//books//CN",
                "BEGIN:VEVENT",
                "UID:xiaoman-daily-remind@books",
                "DTSTART:" + expected_dt + "T083000",
                "DTEND:" + expected_dt + "T084500",
                "RRULE:FREQ=DAILY;COUNT=30",
                "SUMMARY:小满喊你来领今日签",
                "DESCRIPTION:今天的运势和开运色更新啦，来看看小满给你留了什么话～",
                "BEGIN:VALARM",
                "ACTION:DISPLAY",
                "TRIGGER:PT0M",
                "END:VALARM",
                "END:VEVENT",
                "END:VCALENDAR",
            ]
            for needle in required:
                if needle not in unfolded:
                    failures.append(f"ics 缺行：{needle}")
            if not any(x.startswith("DTSTAMP:") and x.endswith("Z") for x in unfolded):
                failures.append("ics DTSTAMP 不是 UTC Z 格式")
            if ("URL:" + base + "/") not in unfolded:
                failures.append(f"ics 未把日历事项链回当前铺子：{unfolded}")
            if errors:
                failures.append(f"交互/下载场景 JS错误：{errors[:2]}")

            page2 = ctx.new_page()
            errors2 = []
            page2.on("pageerror", lambda exc: errors2.append(str(exc)))
            page2.goto(base + "/", wait_until="domcontentloaded")
            page2.wait_for_selector("#retentionDrawer", timeout=15000)
            if not page2.evaluate("() => document.getElementById('retentionDrawer')?.open"):
                page2.click("#retentionDrawer > summary")
            page2.wait_for_selector("#notifySoftRow:not([hidden])", state="visible", timeout=15000)
            page2.wait_for_timeout(600)
            page.click('.notify-time-opt[data-t="12:30"]')
            page2.wait_for_timeout(500)
            cross = page2.evaluate("""() => ({
              time: localStorage.getItem('notify:time'),
              cal: document.getElementById('dailyIcs')?.textContent || '',
              pressed: document.querySelector('.notify-time-opt[data-t="12:30"]')?.getAttribute('aria-pressed')
            })""")
            print("cross-tab-time", json.dumps(cross, ensure_ascii=False))
            if cross["time"] != "12:30" or "12:30" not in cross["cal"] or cross["pressed"] != "true":
                failures.append(f"提醒钟点跨 tab 未同步：{cross}")
            page2.click("#notifySoftAsk")
            page.wait_for_timeout(500)
            cross = page.evaluate(AUDIT)
            print("cross-tab-remind", json.dumps({
                "remindKey": cross["remindKey"], "soft": cross["soft"],
                "checkinRemind": cross["checkinRemind"]}, ensure_ascii=False))
            if cross["remindKey"] != "1" or not cross["soft"] or cross["soft"]["pressed"] != "true":
                failures.append(f"软提醒跨 tab 未同步：{cross}")
            if errors2:
                failures.append(f"跨 tab 第二页 JS错误：{errors2[:2]}")
            ctx.close()

            # R200：名字可以说清，但行为也必须是真的——开启后当天首次
            # 打开弹一次可解释 toast，同日刷新不重复；已经抽过签则不打扰。
            ctx = browser.new_context(
                viewport={"width": 390, "height": 700}, service_workers="block",
                timezone_id="Asia/Shanghai", locale="zh-CN")
            ctx.add_init_script(
                "localStorage.setItem('xmguest','1');"
                "localStorage.setItem('welcomed','1');"
                "localStorage.setItem('remind:1','1');")
            page = ctx.new_page()
            errors = []
            page.on("pageerror", lambda exc: errors.append(str(exc)))
            page.goto(base + "/", wait_until="load")
            page.wait_for_timeout(2300)
            firing = page.evaluate("""() => ({
              texts:[...document.querySelectorAll('.toast-item')].map(x=>x.innerText),
              shown:localStorage.getItem('remind:shown'),
              today:(()=>{const d=new Date();return d.getFullYear()+'-'+String(d.getMonth()+1).padStart(2,'0')+'-'+String(d.getDate()).padStart(2,'0')})()
            })""")
            print("actual-open-remind", json.dumps(firing, ensure_ascii=False))
            if not any("你开了打开提醒：今天还没抽，抽一签吧" in x for x in firing["texts"]):
                failures.append(f"打开提醒当天首开未弹出可解释toast：{firing}")
            if firing["shown"] != firing["today"]:
                failures.append(f"打开提醒同日防重复标记错误：{firing}")
            page.reload(wait_until="load")
            page.wait_for_timeout(2000)
            again = page.evaluate("() => [...document.querySelectorAll('.toast-item')].map(x=>x.innerText)")
            print("same-day-reload", json.dumps(again, ensure_ascii=False))
            if any("你开了打开提醒" in x for x in again):
                failures.append(f"打开提醒同日刷新重复弹出：{again}")
            page.evaluate("""() => {
              const d=new Date();
              const iso=d.getFullYear()+'-'+String(d.getMonth()+1).padStart(2,'0')+'-'+String(d.getDate()).padStart(2,'0');
              localStorage.setItem('checkin:'+iso,'摸鱼运');
              localStorage.removeItem('remind:shown');
            }""")
            page.reload(wait_until="load")
            page.wait_for_timeout(2000)
            drawn = page.evaluate("() => [...document.querySelectorAll('.toast-item')].map(x=>x.innerText)")
            print("already-drawn", json.dumps(drawn, ensure_ascii=False))
            if any("你开了打开提醒" in x for x in drawn):
                failures.append(f"已抽今日签仍被打开提醒打扰：{drawn}")
            if errors:
                failures.append(f"打开提醒实测 JS错误：{errors[:2]}")
            ctx.close()

            ctx, page, errors = open_page(
                browser, base, width=1280, height=800, color_scheme="dark")
            st = page.evaluate(AUDIT)
            print("desktop-dark", json.dumps(st, ensure_ascii=False))
            if errors:
                failures.append(f"桌面深档 JS错误：{errors[:2]}")
            if st["ox"] > 0:
                failures.append(f"桌面深档横向溢出 {st['ox']}")
            if not st["soft"] or not st["cal"] or len(st["times"]) != 3:
                failures.append(f"桌面深档提醒卡结构缺失：{st}")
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
        print("probe_round125_calendar_reminder FAIL")
        for f in failures:
            print("-", f)
        return 1
    print("probe_round125_calendar_reminder PASS")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
