"""probe_round14_huangli_boundaries.py — 第十四轮黄历历法边界回归闸。

覆盖：
  1. facts_huangli 不再把黄道/黑道值神吉凶说反。
  2. 00:01–00:59 不误报「0 点整」；23 点文案明确为时段。
  3. hard_note 透传；交节时间带北京时间；时辰格带时钟范围。
  4. 闰月杨公忌只作异说软提示，不硬裁大事/禁入吉日榜。
  5. hour_known=False 屏蔽占位时辰告警，桃花/合婚补交节日提示。
  6. 2083 23:59:38 立春秒级边界、1988 夏令时翻月柱、立春日双口径。
  7. 2057 远期农历临界不改表：当前产品口径与 lunar-python/紫金山一致。

退出码：0 全绿；1 有回归；2 环境不可用。
"""
from __future__ import annotations

import os
import sys
from datetime import datetime

os.environ.setdefault("BOOKS_LLM_DISABLE", "1")
os.environ.setdefault("BOOKS_PAIPAN_HISTORY_DISABLE", "1")

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
for _p in (ROOT, os.path.join(ROOT, "src")):
    if _p not in sys.path:
        sys.path.insert(0, _p)
try:
    sys.stdout.reconfigure(encoding="utf-8")
except Exception:
    pass


def main() -> int:
    failures: list[str] = []

    try:
        from guji import llm_polish
        from guji.huangli import day_query, find_good_days, hour_zhishen
        from guji.lunar import solar_to_lunar

        q1 = day_query(datetime(2026, 4, 10))
        q2 = day_query(datetime(2026, 4, 11))
        f1 = [x for x in llm_polish.facts_huangli(q1) if x.startswith("值神：")]
        f2 = [x for x in llm_polish.facts_huangli(q2) if x.startswith("值神：")]
        print("值神事实：", f1, f2)
        if f1 != ["值神：司命（黄道·吉）"]:
            failures.append(f"司命黄道仍被误读：{f1}")
        if f2 != ["值神：勾陈（黑道·凶）"]:
            failures.append(f"勾陈黑道仍被误读：{f2}")

        hours = hour_zhishen(datetime(2025, 7, 27))
        print("时辰范围首末：", hours[0], hours[-1])
        if hours[0].get("clock") != "23:00–00:59" or hours[0].get("boundary") != "跨日":
            failures.append(f"子时跨日范围缺失：{hours[0]}")
        if hours[1].get("clock") != "01:00–02:59":
            failures.append(f"丑时时钟范围错误：{hours[1]}")

        leap = day_query(datetime(2025, 7, 27))
        print("闰月杨公忌：", leap.get("day_flags"), leap.get("yi"), leap.get("hard_note"))
        if "杨公忌（闰月异说）" not in (leap.get("day_flags") or []):
            failures.append(f"闰月异说软提示缺失：{leap.get('day_flags')}")
        if "杨公忌" in (leap.get("day_flags") or []) or leap.get("hard_note"):
            failures.append(f"闰月杨公忌仍被硬裁：{leap.get('day_flags')} {leap.get('hard_note')}")
        if "嫁娶" not in (leap.get("yi") or []):
            failures.append(f"闰月异说仍误删大事宜项：{leap.get('yi')}")
        good = find_good_days(datetime(2025, 7, 27), datetime(2025, 7, 27), "婚嫁")
        if [g.get("date") for g in good] != ["2025-07-27"]:
            failures.append(f"闰月异说仍被吉日榜禁入：{good}")

        # 2057-09-28/29 是远期 ΔT 午夜临界：HKO/sxtwl 与紫金山/lunar-python
        # 口径分歧。产品当前明确采用 lunar-python/紫金山侧，不能因单侧 HKO
        # 文本表误改成另一派。
        a = solar_to_lunar(2057, 9, 28)
        b = solar_to_lunar(2057, 9, 29)
        print("2057 临界口径：", a, b)
        if (a["month"], a["day"]) != (8, 30) or (b["month"], b["day"]) != (9, 1):
            failures.append(f"2057 远期临界表被意外改动：{a} {b}")
    except Exception as exc:
        failures.append(f"黄历坐标层异常：{exc}")

    try:
        from guji.bazi import compute

        exact = compute(2024, 5, 2, 0, "男", minute=0)
        minute = compute(2024, 5, 2, 0, "男", minute=1)
        late = compute(2024, 5, 2, 23, "男", minute=30)
        print("午夜提示：", exact.warn, minute.warn, late.warn)
        if not any("0 点整在跨日边界" in w for w in exact.warn):
            failures.append(f"00:00 整点跨日提示缺失：{exact.warn}")
        if any("0 点整" in w for w in minute.warn):
            failures.append(f"00:01 仍误报 0 点整：{minute.warn}")
        if not any("23点时段属夜子时" in w for w in late.warn):
            failures.append(f"23 点时段文案缺失：{late.warn}")

        dst = compute(1988, 8, 7, 16, "男", minute=10)
        print("夏令时翻月提示：", dst.warn)
        if not any("月柱也可能是 己未" in w for w in dst.warn):
            failures.append(f"夏令时回拨翻月柱漏提示：{dst.warn}")

        unknown = compute(2024, 6, 5, 12, "男", minute=0, time_known=False)
        print("未知时辰底层告警：", unknown.warn)
        if any(w.startswith(("出生时刻邻近节气", "0 点整", "23点")) or "夏令时" in w
               for w in unknown.warn):
            failures.append(f"time_known=False 仍泄露占位时刻告警：{unknown.warn}")
    except Exception as exc:
        failures.append(f"排盘边界层异常：{exc}")

    try:
        from web import schemas as web_sch
        from web import services as web_svc
        web_svc.retrieve_fast = lambda *a, **kw: []

        hl = web_svc.huangli("2025-02-02")
        print("hard_note 透传：", hl.get("hard_note"))
        if hl.get("hard_note") != "日值四绝，大事勿用（小事可为）":
            failures.append(f"hard_note 未透传：{hl.get('hard_note')}")

        hl24 = web_svc.huangli("2024-02-04")
        print("立春双口径：", hl24.get("year_note"), hl24.get("term_today"))
        if "今天16:27（北京时间）前为癸卯年、后为甲辰年" not in (hl24.get("year_note") or ""):
            failures.append(f"立春日真实交节双口径缺失：{hl24.get('year_note')}")
        if (hl24.get("term_today") or {}).get("tz") != "北京时间":
            failures.append(f"交节时间未标注北京时间：{hl24.get('term_today')}")

        boundary = web_svc._unknown_hour_term_boundary(2083, 2, 3, "男")
        print("2083 秒级边界：", boundary)
        if "交立春" not in boundary or "23:59" not in boundary:
            failures.append(f"2083 23:59:38 立春漏检：{boundary!r}")

        req = web_sch.BaziRequest(year=2024, month=6, day=5, hour=12,
                                  hour_known=False, gender="男")
        resp = web_svc.bazi(req)
        print("八字未知时辰告警：", resp["paipan"]["warn"])
        if resp["paipan"]["warn"] != ["没填时辰又正逢交节日：12:09:54（北京时间）交芒种，月柱可能随时辰翻转，先别当定盘。"]:
            failures.append(f"八字未知时辰告警不精确：{resp['paipan']['warn']}")

        lreq = web_sch.BaziRequest(year=2024, month=2, day=4, hour=12,
                                   hour_known=False, gender="男")
        lresp = web_svc.bazi(lreq)
        print("立春未知时辰告警：", lresp["paipan"]["warn"])
        if lresp["paipan"]["warn"] != ["没填时辰又正逢立春交节日：16:27:08（北京时间）交立春，年柱、月柱和大运顺逆都可能随时辰翻转，先别当定盘。"]:
            failures.append(f"立春未知时辰告警混入占位时辰口径：{lresp['paipan']['warn']}")

        treq = web_sch.BaziRequest(year=2024, month=2, day=4, hour=12,
                                   hour_known=False, gender="男")
        tresp = web_svc.taohua(treq)
        print("桃花未知时辰告警：", tresp["warn"], tresp["warm"]["reply"][0])
        if not any("16:27:08（北京时间）交立春" in w for w in tresp["warn"]):
            failures.append(f"桃花交节日未知时辰漏提示：{tresp['warn']}")
        if "大方向不变" in (tresp["warm"]["reply"][0] or ""):
            failures.append(f"桃花交节日仍错误声称大方向不变：{tresp['warm']['reply'][0]}")

        hreq = web_sch.HehunRequest(
            a_year=1990, a_month=2, a_day=4, a_hour=12, a_gender="男",
            a_hour_known=False,
            b_year=1990, b_month=5, b_day=10, b_hour=12, b_gender="女",
            b_hour_known=True)
        hresp = web_svc.hehun(hreq)
        print("合婚未知时辰告警：", hresp["warn"])
        if not any(w.startswith("A 盘：没填时辰又正逢立春交节日") for w in hresp["warn"]):
            failures.append(f"合婚交节日未知时辰漏提示：{hresp['warn']}")
    except Exception as exc:
        failures.append(f"services 编排层异常：{exc}")

    if failures:
        print("\nprobe_round14_huangli_boundaries FAIL")
        for item in failures:
            print(" -", item)
        return 1
    print("\nprobe_round14_huangli_boundaries PASS")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
