"""probe_round13_solar_terms.py — 第十三轮节气天文精度回归闸。

覆盖：
  1. 1900–2100 DE440s 压缩表 15 个跨百年秒级锚点。
  2. 表完整性、顺序、域边、域外 Meeus 回退与查询性能。
  3. term_time_cst 统一入口；边界警示不再声称交节本身 ±15min。
  4. voice/services/selftest 曾漏加 UTC→CST 的 2026 立春/寒食回归。
  5. 黄历岁破在立春当日 0 点/23 点保持日粒度一致。

退出码：0 全绿；1 有回归；2 环境不可用。
"""
from __future__ import annotations

import os
import sys
import time
from datetime import date, datetime, timedelta

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
for _p in (ROOT, os.path.join(ROOT, "src")):
    if _p not in sys.path:
        sys.path.insert(0, _p)
try:
    sys.stdout.reconfigure(encoding="utf-8")
except Exception:
    pass


# 1972 年前按 GB/T 33661-2017 现代编算口径使用 UT1+8，不是把现代
# 原子时 UTC 向前投影；因此 1912 寒露比旧“UTC 锚点”晚约 28 秒。
# 日期位另有 HKO 历年公农历对照表和 ytliu DE441 分钟级数据交叉核验。
# 独立分钟级交叉锚：ytliu/ChineseCalendar 的 DE441+GB/T 民用历
# 压缩数据（1972 前 UT1+8、之后 UTC+8）与 HKO 公开分钟口径一致。
# 它只到分钟且跨午夜会四舍五入，所以这里允许 ±35 秒，不用它钉秒。
# 来源：https://github.com/ytliu0/ChineseCalendar （src/sunMoonData.js）
# HKO 日期核验：https://www.hko.gov.hk/tc/gts/time/calendar/text/files/T1911c.txt
#             https://www.hko.gov.hk/tc/gts/time/calendar/text/files/T1951c.txt
MINUTE_ORACLE_CST = [
    (1900, "小寒", datetime(1900, 1, 6, 2, 4)),
    (1911, "立夏", datetime(1911, 5, 7, 0, 0)),
    (1912, "寒露", datetime(1912, 10, 9, 0, 7)),
    (1951, "冬至", datetime(1951, 12, 23, 0, 0)),
    (1976, "立春", datetime(1976, 2, 5, 0, 39)),
    (1981, "大暑", datetime(1981, 7, 23, 6, 40)),
    (2024, "立春", datetime(2024, 2, 4, 16, 27)),
    (2026, "立春", datetime(2026, 2, 4, 4, 2)),
]

ANCHORS_CST = [
    (1912, "寒露", datetime(1912, 10, 9, 0, 6, 42)),
    (1976, "立春", datetime(1976, 2, 5, 0, 39, 27)),
    (1981, "大暑", datetime(1981, 7, 23, 6, 39, 42)),
    (1984, "立春", datetime(1984, 2, 4, 23, 18, 44)),
    (1990, "立春", datetime(1990, 2, 4, 10, 14, 0)),
    (2000, "立春", datetime(2000, 2, 4, 20, 40, 23)),
    (2014, "惊蛰", datetime(2014, 3, 6, 0, 2, 16)),
    (2016, "小暑", datetime(2016, 7, 7, 0, 3, 22)),
    (2024, "立春", datetime(2024, 2, 4, 16, 27, 8)),
    (2024, "春分", datetime(2024, 3, 20, 11, 6, 24)),
    (2024, "小暑", datetime(2024, 7, 6, 22, 20, 3)),
    (2025, "立春", datetime(2025, 2, 3, 22, 10, 28)),
    (2026, "立春", datetime(2026, 2, 4, 4, 2, 8)),
    (2027, "立春", datetime(2027, 2, 4, 9, 46, 18)),
    (2097, "立夏", datetime(2097, 5, 5, 0, 10, 2)),
]


def main() -> int:
    failures: list[str] = []
    try:
        from guji.bazi import compute, term_time, term_time_cst
        from guji.solar_terms_data import TERM_ORDER, civil_seconds_table

        stamps = civil_seconds_table()
        print("节气表：", len(stamps), "个；首末：",
              datetime(1970, 1, 1) + timedelta(seconds=stamps[0]),
              datetime(1970, 1, 1) + timedelta(seconds=stamps[-1]))
        if len(stamps) != 201 * 24 or len(TERM_ORDER) != 24:
            failures.append(f"节气表数量错误：{len(stamps)}")
        if any(b <= a for a, b in zip(stamps, stamps[1:])):
            failures.append("节气表参考历元秒非严格递增")

        bad = []
        for year, name, expect in ANCHORS_CST:
            got = term_time_cst(year, name)
            delta = (got - expect).total_seconds()
            if abs(delta) > 2:
                bad.append((year, name, got, expect, delta))
        print("15 个 DE440s/民用历锚点最大偏差：", max(
            abs((term_time_cst(y, n) - e).total_seconds())
            for y, n, e in ANCHORS_CST), "秒")
        if bad:
            failures.append(f"DE440s/民用历锚点偏差超 2 秒：{bad}")

        oracle_bad = []
        oracle_max = 0.0
        for year, name, expect in MINUTE_ORACLE_CST:
            got = term_time_cst(year, name)
            delta = (got - expect).total_seconds()
            oracle_max = max(oracle_max, abs(delta))
            if abs(delta) > 35:
                oracle_bad.append((year, name, got, expect, delta))
        print("8 个独立分钟级交叉锚最大偏差：", oracle_max, "秒")
        if oracle_bad:
            failures.append(f"独立分钟级节气交叉锚超差：{oracle_bad}")

        if term_time_cst(2024, "立春") - term_time(2024, "立春") != timedelta(hours=8):
            failures.append("term_time_cst 不是 term_time+8h")
        edge = term_time(1899, "立春")
        if not isinstance(edge, datetime) or edge.year != 1899:
            failures.append(f"1900 前域外回退异常：{edge}")

        start = time.perf_counter()
        for year in range(1980, 2031):
            for name in TERM_ORDER:
                term_time(year, name)
        elapsed = time.perf_counter() - start
        print("1224 次域内查询耗时：", round(elapsed, 4), "秒")
        if elapsed > 0.5:
            failures.append(f"域内节气查询性能回归：{elapsed:.3f}s")

        near = compute(2024, 2, 4, 16, "男", minute=27)
        print("边界提示：", near.warn)
        if not any("出生时刻邻近节气" in w for w in near.warn):
            failures.append(f"交节边界提示缺失：{near.warn}")
        if any("±15分钟精度" in w for w in near.warn):
            failures.append(f"过时 ±15 分钟精度声明仍存在：{near.warn}")
    except Exception as exc:
        failures.append(f"节气坐标层异常：{exc}")

    try:
        from guji import voice
        old_today = voice._today_cn
        try:
            voice._today_cn = lambda: date(2026, 2, 3)
            lines = voice._reply_temporal("今年运势怎么样", {
                "five_elements": {}, "dayun": [], "day_luck": {}}, "甲") or []
        finally:
            voice._today_cn = old_today
        print("2026-02-03 立春前提示：", [x for x in lines if "立春前" in x])
        if not any("立春前其实还在上一年的气场里" in x for x in lines):
            failures.append(f"2026-02-03 立春前提示漏报：{lines}")
    except Exception as exc:
        failures.append(f"voice 立春 CST 回归异常：{exc}")

    try:
        from web.services import _next_named_day
        got, name = _next_named_day("寒食节是哪天", date(2026, 1, 10))
        print("2026 寒食节解析：", got, name)
        if got != date(2026, 4, 4) or name != "寒食节":
            failures.append(f"2026 寒食节 CST 日期错误：{got} {name}")
    except Exception as exc:
        failures.append(f"services 寒食 CST 回归异常：{exc}")

    try:
        from guji.huangli import day_query
        # 1956-02-05 立春且壬寅日冲丙申太岁：是少数能直接钉住
        # 岁破日粒度的一致性强阳性样本。
        a = day_query(datetime(1956, 2, 5, 0))
        b = day_query(datetime(1956, 2, 5, 23))
        print("立春日岁破 0/23 点：", a.get("day_flags"), b.get("day_flags"))
        if (a.get("day_flags") != b.get("day_flags")
                or "岁破" not in (a.get("day_flags") or [])):
            failures.append("立春日岁破日粒度错误："
                            f"{a.get('day_flags')} != {b.get('day_flags')}")
    except Exception as exc:
        failures.append(f"黄历岁破日粒度回归异常：{exc}")

    if failures:
        print("probe_round13_solar_terms FAIL")
        for item in failures:
            print(" -", item)
        return 1
    print("probe_round13_solar_terms PASS")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
