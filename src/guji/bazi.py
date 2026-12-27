"""bazi — 纯计算排盘模块（公历 → 四柱 / 日主 / 纳音 / 大运方向）。

输入：出生公历年、月、日、时（24 小时制整数小时）、性别（"男"/"女"）。
输出：Bazi dataclass，含
  - year/month/day/hour 四柱干支（干 + 支）
  - day_master 日主（日干）
  - nayin 各柱纳音（年/月/日/时）
  - dayun_dir 大运顺逆（年干阴阳 × 性别：阳男阴女顺、阴男阳女逆）
  - warn 边界警示（出生时刻距节气 ≤ 30 分钟时提示需人工核对）

实现约束（照项目纪律）：
  * 纯标准库（datetime/math），零新依赖——排盘是坐标换算，不产生任何"新文本"。
  * 月柱以十二"节"（立春/惊蛰/清明/立夏/芒种/小暑/立秋/白露/寒露/立冬/大雪/小寒）
    为界，年柱以立春为界——这是子平法的通行口径，不是按公历月。
  * 1900–2100 节气时刻用 NASA JPL DE440s 离线生成的秒级压缩表；1972 年起
    采用 UTC+8 口径，1972 年前按 GB/T 33661-2017 农历编算采用 UT1+8
    （不把现代原子时 UTC 向前投影）。域外才回落到 Meeus 低精度太阳黄经二分。
    出生时刻落在节前后 30 分钟内时置 warn（边界出生需人工核对，
    不假装出生记录本身精确）。日柱用儒略日数 mod 60。
  * 时柱按"五鼠遁"（日干推子时干）；月干按"五虎遁"（年干推寅月干）。
  * 晚子时口径（R228p 补记/R12 修正）：23:00-24:00 出生**不换日柱**，
    但时柱按次日日干起五鼠遁，保持六十甲子时序连续（丁亥→戊子→己丑）。
    不采用「夜子时日柱归次日」一派；两派在命理上并存，本项目取不换日
    一派并在 warn 里提示——用户若按子初换日派自查，会差一个日柱。
"""
from __future__ import annotations

import calendar
import functools
import math
from dataclasses import dataclass, field
from datetime import datetime, timedelta

from .solar_time import correct_birth_time, shichen_name

GAN = "甲乙丙丁戊己庚辛壬癸"
ZHI = "子丑寅卯辰巳午未申酉戌亥"

# 六十甲子纳音表（甲子=0 起，每两个干支一组）
NAYIN60 = [
    "海中金", "炉中火", "大林木", "路旁土", "剑锋金",   # 甲子..癸酉
    "山头火", "涧下水", "城头土", "白蜡金", "杨柳木",   # 甲戌..癸未
    "泉中水", "屋上土", "霹雳火", "松柏木", "长流水",   # 甲申..癸巳
    "沙中金", "山下火", "平地木", "壁上土", "金箔金",   # 甲午..癸卯
    "覆灯火", "天河水", "大驿土", "钗钏金", "桑柘木",   # 甲辰..癸丑
    "大溪水", "沙中土", "天上火", "石榴木", "大海水",   # 甲寅..癸亥
]

# 二十四节气黄经（度）。月柱取"节"（单数位）：立春315 / 惊蛰345 / 清明15 /
# 立夏45 / 芒种75 / 小暑105 / 立秋135 / 白露165 / 寒露195 / 立冬225 / 大雪255 / 小寒285。
TERM_LONGITUDE = {  # 名称 -> 太阳黄经（度，0 = 春分）
    "小寒": 285, "大寒": 300, "立春": 315, "雨水": 330,
    "惊蛰": 345, "春分": 0,   "清明": 15,  "谷雨": 30,
    "立夏": 45,  "小满": 60,  "芒种": 75,  "夏至": 90,
    "小暑": 105, "大暑": 120, "立秋": 135, "处暑": 150,
    "白露": 165, "秋分": 180, "寒露": 195, "霜降": 210,
    "立冬": 225, "小雪": 240, "大雪": 255, "冬至": 270,
}
# 月柱地支随"节"：立春后寅月 .. 小寒后丑月
JIE_TO_ZHI = {"立春": 2, "惊蛰": 3, "清明": 4, "立夏": 5, "芒种": 6,
              "小暑": 7, "立秋": 8, "白露": 9, "寒露": 10, "立冬": 11,
              "大雪": 0, "小寒": 1}   # 地支索引：0=子 .. 11=亥

# 五虎遁：年干 -> 寅月天干（月干 = (base + 月支-寅) % 10）
WUHU = {"甲": 2, "己": 2, "乙": 4, "庚": 4, "丙": 6, "辛": 6,
        "丁": 8, "壬": 8, "戊": 0, "癸": 0}   # 值 = 天干索引（丙=2 戊=4 庚=6 壬=8 甲=0）
# 五鼠遁：日干 -> 子时天干
WUSHU = {"甲": 0, "己": 0, "乙": 2, "庚": 2, "丙": 4, "辛": 4,
         "丁": 6, "壬": 6, "戊": 8, "癸": 8}


@dataclass
class Bazi:
    year: str      # 年柱 干支，如 "甲子"
    month: str     # 月柱
    day: str       # 日柱
    hour: str      # 时柱
    day_master: str   # 日主（日干）
    nayin: list          # [年, 月, 日, 时] 纳音
    dayun_dir: str       # "顺" / "逆"
    gender: str = ""     # 性别（F-004 动态标签）
    warn: list = field(default_factory=list)
    meta: dict = field(default_factory=dict)

    def render(self) -> str:
        line = (f"{self.year}年 {self.month}月 {self.day}日 {self.hour}时"
                f"　日主：{self.day_master}　大运：{self.dayun_dir}")
        if self.warn:
            line += "\n⚠ " + "；".join(self.warn)
        return line


# --------------------------------------------------------------------------------------
# 儒略日数（公历 -> JDN，整数，午正起算）与反向
# --------------------------------------------------------------------------------------
def jdn(y: int, m: int, d: int) -> int:
    """公历 y-m-d -> 儒略日数（整数）。Fliegel–Van Flandern 式。"""
    a = (14 - m) // 12
    yy = y + 4800 - a
    mm = m + 12 * a - 3
    return d + (153 * mm + 2) // 5 + 365 * yy + yy // 4 - yy // 100 + yy // 400 - 32045


def gregorian(jd: int) -> tuple[int, int, int]:
    """儒略日数 -> 公历 (y, m, d)。Fliegel–Van Flandern 逆变换。

    R6 审查发现此函数原实现返回 F-V 公式的"三月年坐标系中间量"
    (年偏高 ~4799、月偏 9-11)，是 jdn() 文档声称的逆函数地雷。
    修复：采用标准 Fliegel–Van Flandern 逆变换公式。
    """
    j = jd + 32044
    g = j // 146097
    dg = j % 146097
    c = (dg // 36524 + 1) * 3 // 4
    dc = dg - c * 36524
    b = dc // 1461
    db = dc % 1461
    a = (db // 365 + 1) * 3 // 4
    da = db - a * 365
    y = g * 400 + c * 100 + b * 4 + a
    m = (da * 5 + 308) // 153 - 2
    d = da - (m + 4) * 153 // 5 + 122
    # F-V 公式的 y/m 是三月年坐标系中间量，需转回真实公历
    year = y - 4800 + m // 10
    month = m + 3 - 12 * (m // 10)
    day = d + 1
    return year, month, day


# --------------------------------------------------------------------------------------
# 太阳黄经（低精度，Meeus 简化式）与节气时刻求解
# --------------------------------------------------------------------------------------
def _sun_longitude(jde: float) -> float:
    """给定儒略世纪时刻的太阳视黄经（度，[0,360)）。误差约 0.01° ≈ 15 分钟。"""
    t = (jde - 2451545.0) / 36525.0
    l0 = 280.46646 + 36000.76983 * t + 0.0003032 * t * t
    m = math.radians(357.52911 + 35999.05029 * t - 0.0001537 * t * t)
    c = ((1.914602 - 0.004817 * t - 0.000014 * t * t) * math.sin(m)
         + (0.019993 - 0.000101 * t) * math.sin(2 * m)
         + 0.000289 * math.sin(3 * m))
    omega = math.radians(125.04 - 1934.136 * t)
    return (l0 + c - 0.00569 - 0.00478 * math.sin(omega)) % 360.0


def jde_from_dt(dt: datetime) -> float:
    """datetime -> 儒略世纪时刻 JDE（天）。"""
    jd = jdn(dt.year, dt.month, dt.day) - 0.5
    return jd + (dt.hour + dt.minute / 60 + dt.second / 3600) / 24.0


@functools.lru_cache(maxsize=512)
def term_time(year: int, name: str) -> datetime:
    """该公历年内某节气的 naive 民用历参考时刻。

    1900–2100 使用 DE440s 离线生成的秒级表：1972 年起为 UTC，1972 年前
    为 UT1（现代农历编算口径）；域外保留 Meeus 二分回退。调用方不应把它
    当物理 POSIX 时间戳，只应与同日历体系下的民用时刻做加减比较。

    R228b：返回值为纯函数结果（同年同名节气时刻恒定），且
    shensha→_month_zhi_index 每查一天要调它 8 次×36 候选——此前无缓存，
    chat 问一句黄历事项扫 45 天要 ~2.7s。进程内缓存后单日成本降到零头。
    datetime 不可变，跨调用共享安全。

    太阳黄经一年单调经过每个目标角度一次，所以单峰二分即可；为稳妥在
    [year-01-01, year+1-01-01) 内求解，返回命中年份的那次。
    """
    if 1900 <= year <= 2100:
        from .solar_terms_data import civil_datetime as _term_civil_datetime
        return _term_civil_datetime(year, name)
    target = TERM_LONGITUDE[name]
    lo = datetime(year, 1, 1, 0, 0, 0)
    hi = datetime(year + 1, 1, 1, 0, 0, 0)

    def lon_deg(dt: datetime) -> float:
        return _sun_longitude(jde_from_dt(dt))

    # 找目标角度在区间内的一次穿越。gap 用最短角距离归一化到 (-180,180]，
    # 让 360°/0° 边界连续（绕行不再产生虚假符号跳变）。
    def gap(dt: datetime) -> float:
        v = (lon_deg(dt) - target + 180.0) % 360.0 - 180.0
        return v

    lo_g, hi_g = gap(lo), gap(hi)
    if lo_g * hi_g > 0:
        # 未跨越：兜底全区间扫描找真穿越点。
        # gap 归一化后，180° 附近仍有绕行跳变（+177→-178，score≈356），
        # 与 0° 附近的真穿越（score≈4）混在一起。所以记录所有穿越点，
        # 按 score（两端 |gap| 之和）选最小的——真穿越 score 小。
        step = timedelta(days=8)
        candidates: list[tuple[datetime, datetime, float, float, float]] = []
        prev, prev_g = lo, lo_g
        cur = lo + step
        while cur < hi:
            cg = gap(cur)
            if prev_g * cg < 0:
                candidates.append((prev, cur, prev_g, cg, abs(prev_g) + abs(cg)))
            prev, prev_g = cur, cg
            cur += step
        if not candidates:
            return lo
        # 选 score 最小的穿越点作为二分区间（真穿越点，绕行跳变 score≈356）
        prev, cur, lo_g, _, _ = min(candidates, key=lambda c: c[4])
        lo = prev
        hi = cur
        hi_g = gap(hi)
    for _ in range(60):
        mid = lo + (hi - lo) / 2
        mg = gap(mid)
        if lo_g * mg <= 0:
            hi, hi_g = mid, mg
        else:
            lo, lo_g = mid, mg
    return lo + (hi - lo) / 2


def term_time_cst(year: int, name: str) -> datetime:
    """该公历年内某节气的东八区民用时刻（1972 年前为 UT1+8）。"""
    return term_time(year, name) + timedelta(hours=8)


def _is_before(dt: datetime, year: int, name: str) -> bool:
    """dt 是否早于该年该节气时刻（时区按东八区近似处理，见 module 说明）。"""
    t = term_time_cst(year, name)
    return dt < t


# --------------------------------------------------------------------------------------
# 四柱推算
# --------------------------------------------------------------------------------------
def _stem_index(gan: str) -> int:
    return GAN.index(gan)


def day_ganzhi(dt: datetime) -> tuple[str, int]:
    """日柱干支 + 六十甲子索引。基准：JDN 与 60 周期的已知对齐点。"""
    idx = (jdn(dt.year, dt.month, dt.day) + 49) % 60
    return GAN[idx % 10] + ZHI[idx % 12], idx


def hour_ganzhi(day_gan: str, hour: int,
                late_zi_next_day: bool = True) -> str:
    """时柱：五鼠遁。时支 = (hour+1)//2 % 12（23-1 点子时）。

    R12：晚子时不换日柱，但 23 点的时干仍按次日日干起算；否则 23 点
    会倒回当日早子时，六十甲子时序断档。`late_zi_next_day=False` 只用于
    夏令时回拨等已经显式换算出「前一晚 23 点属于哪次日」的对照场景。
    """
    zhi = (hour + 1) // 2 % 12
    eff_gan = day_gan
    if hour == 23 and late_zi_next_day:
        eff_gan = GAN[(GAN.index(day_gan) + 1) % 10]
    gan = (WUSHU[eff_gan] + zhi) % 10
    return GAN[gan] + ZHI[zhi]


def month_ganzhi(year_gan: str, jie_zhi: int) -> str:
    """月柱：五虎遁。jie_zhi = 月支索引（寅=2 .. 丑=1）。

    月序从寅月（正月）起：寅=0, 卯=1, ..., 子=10, 丑=11——即 (jie_zhi - 2) mod 12。
    月干 = 寅月干 + 月序偏移。
    """
    order = (jie_zhi - 2) % 12
    gan = (WUHU[year_gan] + order) % 10
    return GAN[gan] + ZHI[jie_zhi]


def _jie_before(dt: datetime, year: int) -> tuple[str, int] | None:
    """dt 所在的"节"：返回 (节名, 月支索引)。按十二节遍历该年前后的节。"""
    jies = [("立春", 2), ("惊蛰", 3), ("清明", 4), ("立夏", 5), ("芒种", 6),
            ("小暑", 7), ("立秋", 8), ("白露", 9), ("寒露", 10), ("立冬", 11),
            ("大雪", 0), ("小寒", 1)]
    # 收集 [year-1, year+1] 内所有节时刻，取 dt 之前最近的一个
    cands = []
    for y in (year - 1, year, year + 1):
        for name, zhi in jies:
            cands.append((term_time_cst(y, name), name, zhi))
    cands.sort()
    for i in range(len(cands)):
        if cands[i][0] > dt:
            break
    if i == 0:
        return None
    t, name, zhi = cands[i - 1]
    return name, zhi


def _jie_time(dt: datetime, year: int, after: bool) -> datetime | None:
    """dt 之前(after=False)/之后(after=True)最近的"节"时刻（东八区）。

    大运起运用：顺排取出生后最近节，逆排取出生前最近节。
    """
    jies = ["立春", "惊蛰", "清明", "立夏", "芒种", "小暑",
            "立秋", "白露", "寒露", "立冬", "大雪", "小寒"]
    cands = []
    for y in (year - 1, year, year + 1):
        for name in jies:
            cands.append(term_time_cst(y, name))
    cands.sort()
    if after:
        for t in cands:
            if t >= dt:
                return t
        return None
    prev = None
    for t in cands:
        # R12：出生恰好落在交节时刻时，月柱已经切入新节；逆排取「上一个节」
        # 也必须把这个节视为边界本身（0 岁起运），否则错跳回上一个节差 10 岁。
        if t <= dt:
            prev = t
        else:
            break
    return prev


def _dayun_pillars(month_pillar: str, direction: str, count: int = 10) -> list[str]:
    """大运干支序列：月柱起，顺排 +1 / 逆排 -1（六十甲子），每运 10 年。

    例：月柱 丁丑 顺排 → 戊寅 己卯 庚辰…；逆排 → 丙子 乙亥 甲戌…
    """
    g, z = GAN.index(month_pillar[0]), ZHI.index(month_pillar[1])
    step = 1 if direction == "顺" else -1
    out = []
    for k in range(1, count + 1):
        out.append(GAN[(g + step * k) % 10] + ZHI[(z + step * k) % 12])
    return out


def compute(year: int, month: int, day: int, hour: int,
            gender: str = "男", minute: int | None = None,
            time_known: bool = True,
            longitude: float | None = None,
            tz_offset_min: int = 480,
            solar_time_mode: str = "none",
            dst_adjust: bool = False,
            mainland_cn: bool = True,
            place_label: str | None = None) -> Bazi:
    """主入口：公历生日（hour 为 0..23 整数，minute 可选 0..59）-> Bazi。

    R230f（R18-P1-1）：minute 让节气当小时内的出生不再被截到节前一侧
    （此前 dt 恒为 xx:00——立春 17:07 时 17:30 出生取错年柱/月柱）。
    minute 只影响边界判定与起运岁数，时柱仍按整时推（hour_ganzhi 口径不变）。
    time_known=False 只过滤依赖具体时刻的警示；占位时辰仍用于内部排盘。
    """
    minute_input = minute
    minute_val = 0 if minute is None else minute
    dt_input = datetime(year, month, day, hour, minute_val, 0)
    dt = dt_input
    dt_tst = dt_input
    _solar_meta = None
    _corr = None
    if solar_time_mode not in ("none", "true_solar", "mean_solar"):
        raise ValueError("真太阳时模式需为 none/true_solar/mean_solar")
    if solar_time_mode != "none":
        if longitude is None:
            raise ValueError("真太阳时校正需要出生地经度")
        if not time_known:
            solar_time_mode = "none"
        else:
            _corr = correct_birth_time(dt_input, longitude,
                                       tz_offset_min=tz_offset_min,
                                       dst_adjust=dst_adjust)
            # 轴 A：全球同一物理时刻（换算到 UTC+8 民用读数），管节气/起运。
            dt = _corr["cst"]
            # 轴 B：地方太阳时，管日柱/时柱/晚子时。
            dt_tst = (_corr["true_solar"] if solar_time_mode == "true_solar"
                      else _corr["mean_solar"])
            _solar_meta = {
                "mode": solar_time_mode,
                "place_label": place_label or "",
                "input": dt_input.strftime("%Y-%m-%d %H:%M"),
                "cst": dt.strftime("%Y-%m-%d %H:%M"),
                "work": dt_tst.strftime("%Y-%m-%d %H:%M"),
                "longitude": longitude,
                "tz_offset_min": tz_offset_min,
                "dst_adjust_minutes": _corr["dst_adjust_minutes"],
                "eot_minutes": round(_corr["eot_minutes"], 2),
                "longitude_minutes": round(_corr["longitude_minutes"], 2),
                "total_minutes": round((_corr["true_total_minutes"]
                                        if solar_time_mode == "true_solar"
                                        else _corr["mean_total_minutes"]), 2),
                "crossed_midnight": dt_tst.date() != dt_input.date(),
                "changed_shichen": shichen_name(dt_input.hour) != shichen_name(dt_tst.hour),
                "work_year": dt_tst.year, "work_month": dt_tst.month,
                "work_day": dt_tst.day, "work_hour": dt_tst.hour,
                "cst_year": dt.year, "cst_month": dt.month,
                "cst_day": dt.day, "cst_hour": dt.hour,
                "cst_minute": dt.minute,
            }

    # 年柱：立春为界。立春前仍属上一干支年。
    # 干支纪年：公历 (y-4) % 10 / (y-4) % 12（甲子=0 对应公历 4 的倍数年）。
    lichun = term_time_cst(dt.year, "立春")
    if dt < lichun:
        y_idx = ((dt.year - 1 - 4) % 10, (dt.year - 1 - 4) % 12)
    else:
        y_idx = ((dt.year - 4) % 10, (dt.year - 4) % 12)
    year_pillar = GAN[y_idx[0]] + ZHI[y_idx[1]]

    # 月柱：找 dt 之前最近的"节"
    jie = _jie_before(dt, dt.year)
    if jie is None:
        month_pillar = "??"
        warn0 = "无法确定月柱（数据范围外）"
    else:
        month_pillar = month_ganzhi(year_pillar[0], jie[1])
        warn0 = None

    # 日柱 / 时柱
    day_pillar, day_idx = day_ganzhi(dt_tst)
    hour_pillar = hour_ganzhi(day_pillar[0], dt_tst.hour)

    # 纳音
    def nayin_of(gz: str) -> str:
        g, z = GAN.index(gz[0]), ZHI.index(gz[1])
        # 六十甲子序：s ≡ g (mod 10) 且 s ≡ z (mod 12) 的 CRT 解；每两柱一组纳音。
        s = (6 * g - 5 * z) % 60
        return NAYIN60[s // 2 % 30]

    # 大运顺逆：阳年男/阴年女 顺；阴年男/阳年女 逆。阳干 = 甲丙戊庚壬（索引偶数）
    yang_year = y_idx[0] % 2 == 0
    dayun_dir = "顺" if (yang_year and gender == "男") or (not yang_year and gender == "女") \
        else "逆"

    # 起运岁数：出生到最近"节"的天数 ÷ 3 = 岁（3 天起 1 岁）。
    # 顺排取出生后最近节，逆排取出生前最近节（通行规则）。
    if dayun_dir == "顺":
        ref_jie = _jie_time(dt, dt.year, after=True)
    else:
        ref_jie = _jie_time(dt, dt.year, after=False)
    qi_yun_age = None
    qi_yun_date = None
    if ref_jie is not None:
        qi_yun_age = abs((ref_jie - dt).total_seconds()) / 86400 / 3.0  # 岁
        # R12：起运年份不能按「出生年+四舍五入岁数」粗算。传统口径按
        # 三天折一年、一天折四月、一时辰折十天（360 日象征年）换算后，
        # 加回真实出生日期；否则 1 月出生 0.5 岁起运会错报到下一年。
        _units = qi_yun_age * 360.0
        _whole = int(_units)
        _qy, _rem = divmod(_whole, 360)
        _qm, _qd = divmod(_rem, 30)
        _frac_days = _units - _whole + _qd
        _tm = (dt.month - 1) + _qm + _qy * 12
        _yy = dt.year + _tm // 12
        _mm = _tm % 12 + 1
        _dd = min(dt.day, calendar.monthrange(_yy, _mm)[1])
        qi_yun_date = (datetime(_yy, _mm, _dd, dt.hour, dt.minute, dt.second)
                       + timedelta(days=_frac_days)).date().isoformat()
    # 大运干支：月柱起逐运 ±1，每运 10 年（从起运岁开始）
    dayun_pillars = _dayun_pillars(month_pillar, dayun_dir)

    warns = []
    if warn0:
        warns.append(warn0)
    # 边界警示：dt 距最近节 ≤ 30 分钟。
    # R228q：输入粒度是「整点」——节气若落在该小时的 xx:31-:59，整点距
    # >30min 旧判据不告警，但真实出生在后段已跨节。右界放宽到 +90 分钟
    # 覆盖整个小时桶（左界 30min 不变：出生在节气前 30 分钟内才需核）。
    # R230f：minute 给了精确时刻后，左界告警照旧（±30min 真邻近仍提示），
    # 右界窗口在用户已给分钟时可收窄到 ±30min（不再需要整桶告警）。
    near = None
    _right = 1800 if minute_input is not None else 5400
    for y in (dt.year - 1, dt.year, dt.year + 1):
        # R12：只有十二「节」会切换月柱（立春还切年柱）；春分等十二中气
        # 不改变年月柱，不应对用户报「月柱/年柱边界」。
        for name in JIE_TO_ZHI:
            t = term_time_cst(y, name)
            _d = (t - dt).total_seconds()
            if -1800 <= _d <= _right:
                near = (f"{t:%Y-%m-%d %H:%M} {name}", name)
    if near:
        # R13：1900–2100 交节时刻已是 DE440s 秒级表；真正的不确定性
        # 来自用户出生记录只到小时/分钟、钟表误差或口述误差。
        _near_txt, _near_name = near
        _pillars = "年柱/月柱" if _near_name == "立春" else "月柱"
        warns.append(f"出生时刻邻近节气（{_near_txt}），若出生时间只精确到"
                     f"小时/分钟或存在钟表误差，{_pillars}边界需人工核对")
    # R3308（审-中2）：1986-1991 中国实行夏令时——期间时钟拨快 1 小时，
    # 户口本/记忆里的「10 点」实为标准时 9 点，时柱可能差一个时辰。
    # 命中窗口即告警：对照柱不同才点名（同柱则夏令时无影响）。
    _DST_WINDOWS = {
        1986: ((5, 4), (9, 14)), 1987: ((4, 12), (9, 13)),
        1988: ((4, 17), (9, 11)), 1989: ((4, 16), (9, 17)),
        1990: ((4, 15), (9, 16)), 1991: ((4, 14), (9, 15)),
    }
    if mainland_cn and dt.year in _DST_WINDOWS and not dst_adjust:
        (_dsm, _dsd), (_dem, _ded) = _DST_WINDOWS[dt.year]
        if (_dsm, _dsd) <= (dt.month, dt.day) <= (_dem, _ded):
            # R3330（审-低）：过渡日时点豁免——起止当天 02:00 切换，
            # 开始日 0-1 点（尚标准时）与结束日 2 点后（已回标准时）
            # 出生不受影响，不误告警。
            _dst_active = True
            if (dt.month, dt.day) == (_dsm, _dsd) and hour < 2:
                _dst_active = False
            if (dt.month, dt.day) == (_dem, _ded) and hour >= 2:
                _dst_active = False
            _alt_hour = (dt.hour - 1) % 24
            # 钟面 0 点回拨到前一晚 23 点时，晚子时的「次日」就是本盘当日，
            # 所以不能再让 hour_ganzhi 默认再顺移一天。
            _alt_hp = hour_ganzhi(day_pillar[0], _alt_hour,
                                  late_zi_next_day=(dt.hour != 0))
            _alt_mp = month_pillar
            try:
                _aj = _jie_before(dt - timedelta(hours=1), dt.year)
                if _aj:
                    _alt_mp = month_ganzhi(year_pillar[0], _aj[1])
            except Exception:
                pass
            if _dst_active and dt.hour == 0:
                try:
                    _dst_prev_day, _ = day_ganzhi(dt - timedelta(days=1))
                except Exception:
                    _dst_prev_day = "前一天"
                _clock0 = "0 点" if dt.minute == 0 else f"0 点{dt.minute:02d}分"
                _std23 = "23 点" if dt.minute == 0 else f"23 点{dt.minute:02d}分"
                warns.append(
                    f"{dt.year}年这段实行过夏令时（时钟拨快1小时）：如果填的是"
                    f"当时钟面 {_clock0}，标准时其实是前一晚 {_std23}——时柱同为"
                    f"{hour_pillar}，但日柱要核对前一天 {_dst_prev_day}"
                    + (f"；月柱也可能是 {_alt_mp}"
                       if _alt_mp != month_pillar else ""))
            elif _dst_active and (_alt_hp != hour_pillar
                                  or _alt_mp != month_pillar):
                _alt_bits = []
                if _alt_mp != month_pillar:
                    _alt_bits.append(f"月柱也可能是 {_alt_mp}")
                if _alt_hp != hour_pillar:
                    _alt_bits.append(f"时柱也可能是 {_alt_hp}")
                warns.append(
                    f"{dt.year}年这段实行过夏令时（时钟拨快1小时）：如果填的是"
                    f"当时钟面时间，{'、'.join(_alt_bits)}——拿不准就两个都看看")
    if dt_tst.hour == 23:
        _next_day, _ = day_ganzhi(dt_tst + timedelta(days=1))
        warns.append(
            "23点时段属夜子时：本盘日柱按当日、时柱按次日子时连续起算"
            f"（子初换日派会把日柱一并归入次日 {_next_day}）")
    if dt_tst.hour == 0 and dt_tst.minute == 0 and not _corr:
        # R3330（审-低）：0 点跨日边界——记忆里的「0 点」若其实是
        # 前一晚 24 点，日柱就差一天。明示前一日柱候选供人工核对。
        try:
            _pd, _pi = day_ganzhi(dt_tst - timedelta(days=1))
            if _pd != day_pillar:
                warns.append(
                    f"0 点整在跨日边界：如果实际是前一晚 24 点，"
                    f"日柱应取 {_pd}（本盘按 {day_pillar}）")
        except Exception:
            pass
    if _corr and _solar_meta:
        # 未填分钟时，小时桶两端可能跨时辰/跨日；不装作 xx:00 是精确出生。
        if minute_input is None:
            try:
                _c0 = correct_birth_time(dt_input.replace(minute=0), longitude,
                                         tz_offset_min=tz_offset_min,
                                         dst_adjust=dst_adjust)
                _c59 = correct_birth_time(dt_input.replace(minute=59), longitude,
                                          tz_offset_min=tz_offset_min,
                                          dst_adjust=dst_adjust)
                _w0 = (_c0["true_solar"] if solar_time_mode == "true_solar" else _c0["mean_solar"])
                _w59 = (_c59["true_solar"] if solar_time_mode == "true_solar" else _c59["mean_solar"])
                _bits = []
                if shichen_name(_w0.hour) != shichen_name(_w59.hour):
                    _bits.append(f"横跨{shichen_name(_w0.hour)}与{shichen_name(_w59.hour)}")
                if _w0.date() != _w59.date():
                    _bits.append("甚至可能跨日")
                if _bits:
                    warns.append("未填出生分钟：这个小时内真太阳时" + "，".join(_bits) +
                                 "，补上分钟后才适合定盘")
            except Exception:
                pass
        # 距奇数整点（时辰交界）≤15 分钟时，记录误差足以换柱。
        _mins = dt_tst.hour * 60 + dt_tst.minute + dt_tst.second / 60
        _dist = min(abs(_mins - (60 + 120 * k)) for k in range(-1, 13))
        if _dist <= 15:
            warns.append(f"校正后的出生时间离时辰交界只有约{max(1, round(_dist))}分钟，"
                         "出生记录若只精确到刻钟/小时，时柱要人工核对")
        # 平太阳时与视太阳时分叉：这不是程序抖动，是流派口径差异。
        _mean_dt = _corr["mean_solar"]
        if (shichen_name(_mean_dt.hour) != shichen_name(dt_tst.hour)
                or _mean_dt.date() != dt_tst.date()):
            warns.append("均时差边界：只按经度校正与按真太阳时校正会落到不同"
                         "时辰/日期，两派口径都建议对照着看")
        if year <= 1949:
            warns.append("1949年前各地标准时区与钟表基准不统一，真太阳时换算仅供参考")
        if dt_input.date() != dt_tst.date():
            warns.append("真太阳时已跨过午夜：日柱按校正后的日期归属，"
                         "与只看钟表日期的排法会差一天")

    if not time_known:
        warns = [w for w in warns
                 if not (w.startswith("出生时刻邻近节气")
                         or "夏令时" in w
                         or w.startswith("23点")
                         or w.startswith("0 点整"))]
    # R228p续3：年柱双口径提示——立春前但已过正月初一（正月出生）的盘，
    # 「正月初一换年」派与本项目的立春换年派会给出不同年柱，warn 明示。
    try:
        from .lunar import solar_to_lunar
        _lx = solar_to_lunar(dt.year, dt.month, dt.day)
        lichun = term_time_cst(dt.year, "立春")
        _unknown_lichun_day = (not time_known and dt.date() == lichun.date())
        if (_lx.get("month") == 1 and not _lx.get("is_leap")
                and not _unknown_lichun_day):
            if dt < lichun:
                # R230a-7（R13-P2-2）：原文案「正月初一换年派会取上一年」
                # 恰好说反——正月初一派取的是本年（新干支），立春派才取旧年。
                warns.append("正月出生且在立春前：本盘年柱按立春换年"
                             "（正月初一换年派会取本年干支）")
        elif (_lx.get("month") == 12 and not _lx.get("is_leap")
              and dt >= lichun and not _unknown_lichun_day):
            # R12：立春早于春节时，腊月出生已被立春派切入新年干支；与生肖/
            # 称骨的正月初一界并存，必须显式说明，否则同屏看似矛盾。
            warns.append("腊月出生但已过立春：本盘年柱按立春换年"
                         "（正月初一换年派仍取上一年干支）")
    except Exception:
        pass

    return Bazi(
        year=year_pillar, month=month_pillar, day=day_pillar, hour=hour_pillar,
        day_master=day_pillar[0],
        nayin=[nayin_of(year_pillar), nayin_of(month_pillar),
               nayin_of(day_pillar), nayin_of(hour_pillar)],
        dayun_dir=dayun_dir,
        gender=gender,
        warn=warns,
        meta={"gindex_year": y_idx[0] * 12 + y_idx[1],
              "jie": jie[0] if jie else None,
              "jdn": jdn(dt_tst.year, dt_tst.month, dt_tst.day),
              "qi_yun_age": qi_yun_age,        # 起运岁数（约，3天=1岁）
              "qi_yun_date": qi_yun_date,      # 起运公历日期（约）
              "dayun_pillars": dayun_pillars,  # 大运干支（每运10年，预生成10步）
              **({"solar_time": _solar_meta} if _solar_meta else {}),
              },
    )


if __name__ == "__main__":
    print("usage: python -m guji.bazi   (self-test)")
    # 自检：几个已知日柱基准点
    for (y, m, d, h, g) in [(2000, 1, 1, 12, "男"), (1984, 2, 2, 12, "男"),
                            (2024, 2, 10, 12, "女")]:
        b = compute(y, m, d, h, g)
        print(f"{y}-{m:02d}-{d:02d} {h}:00  ->  {b.render()}  纳音 {b.nayin}")
