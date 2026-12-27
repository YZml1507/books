"""真太阳时与离线出生地经度解析（纯标准库）。

时间口径刻意分两条轴：
  * 物理时刻轴：输入钟表时间按 tz_offset_min/dst_adjust 还原 UTC，再换算
    到 UTC+8，用于节气、年/月柱、起运与太阳星座。
  * 地方太阳时轴：UTC + 经度×4分钟 (+ 均时差)，只用于日柱、时柱、
    晚子时与同屏称骨。

均时差采用 NOAA 近似式；精度对分钟级排盘足够。地名表是离线静态 JSON，
不依赖 zoneinfo/tzdata，也不访问外网。
"""
from __future__ import annotations

import json
import math
from datetime import datetime, timedelta
from functools import lru_cache
from pathlib import Path

CN_TZ_OFFSET_MIN = 480
SOLAR_MODES = {"none", "true_solar", "mean_solar"}

# 中国大陆 1986-1991 夏令时（起止日 02:00 切换）。
_CN_DST = {
    1986: ((5, 4), (9, 14)),
    1987: ((4, 12), (9, 13)),
    1988: ((4, 17), (9, 11)),
    1989: ((4, 16), (9, 17)),
    1990: ((4, 15), (9, 16)),
    1991: ((4, 14), (9, 15)),
}


def cn_dst_active(dt: datetime) -> bool:
    """中国大陆 1986–1991 夏令时窗口（naive 钟面时间）。"""
    win = _CN_DST.get(dt.year)
    if not win:
        return False
    (sm, sd), (em, ed) = win
    start = datetime(dt.year, sm, sd, 2, 0)
    end = datetime(dt.year, em, ed, 2, 0)
    return start <= dt < end


def equation_of_time_minutes(dt: datetime) -> float:
    """NOAA 近似均时差（分钟）：视太阳时 - 平太阳时。"""
    leap = dt.year % 4 == 0 and (dt.year % 100 != 0 or dt.year % 400 == 0)
    days = 366 if leap else 365
    hour = dt.hour + dt.minute / 60 + dt.second / 3600
    gamma = 2 * math.pi / days * (dt.timetuple().tm_yday - 1 + (hour - 12) / 24)
    return 229.18 * (
        0.000075
        + 0.001868 * math.cos(gamma)
        - 0.032077 * math.sin(gamma)
        - 0.014615 * math.cos(2 * gamma)
        - 0.040849 * math.sin(2 * gamma)
    )


def correct_birth_time(dt_input: datetime, longitude: float,
                       tz_offset_min: int = CN_TZ_OFFSET_MIN,
                       dst_adjust: bool = False) -> dict:
    """把出生地钟表时间拆成物理时刻轴与地方太阳时轴。

    tz_offset_min 是该地标准时区偏移；dst_adjust=True 表示用户确认填的是
    当时夏令时钟面，先再扣 60 分钟还原标准时/真实 UTC 偏移。
    """
    if not (-180.0 <= longitude <= 180.0):
        raise ValueError("经度需在 -180 到 180 之间")
    if not (-840 <= tz_offset_min <= 840):
        raise ValueError("UTC 偏移需在 -14 到 +14 小时之间")
    actual_offset = tz_offset_min + (60 if dst_adjust else 0)
    utc_dt = dt_input - timedelta(minutes=actual_offset)
    cst_dt = utc_dt + timedelta(minutes=CN_TZ_OFFSET_MIN)
    eot = equation_of_time_minutes(utc_dt)
    mean_solar = utc_dt + timedelta(minutes=longitude * 4)
    true_solar = mean_solar + timedelta(minutes=eot)
    standard_meridian = tz_offset_min * 0.25
    longitude_minutes = (longitude - standard_meridian) * 4
    return {
        "input": dt_input,
        "utc": utc_dt,
        "cst": cst_dt,
        "mean_solar": mean_solar,
        "true_solar": true_solar,
        "longitude": longitude,
        "tz_offset_min": tz_offset_min,
        "actual_offset_min": actual_offset,
        "dst_adjust_minutes": 60 if dst_adjust else 0,
        "eot_minutes": eot,
        "longitude_minutes": longitude_minutes,
        "true_total_minutes": (true_solar - dt_input).total_seconds() / 60,
        "mean_total_minutes": (mean_solar - dt_input).total_seconds() / 60,
    }


def _norm_place(s: str | None) -> str:
    if not s:
        return ""
    out = "".join(str(s).split())
    for suf in ("特别行政区", "自治区", "省", "市"):
        if out.endswith(suf) and len(out) > len(suf) + 1:
            out = out[:-len(suf)]
    return out


@lru_cache(maxsize=1)
def load_places() -> tuple[dict, ...]:
    """加载离线中国地名经度表。字段：p 省/地区，n 地名，lon 经度。"""
    path = Path(__file__).resolve().parents[2] / "web" / "static" / "china_places.json"
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
    except Exception:
        return ()
    return tuple({"p": p, "n": n, "lon": float(lon)}
                 for p, n, lon in raw.get("places", []))


@lru_cache(maxsize=4096)
def resolve_place(text: str | None) -> dict | None:
    """解析结构化候选文本；解析不出时返回 None，绝不猜一个近似地。

    支持三种确定输入：完整候选「四川 成都」、唯一地名「成都」、
    唯一带 suffix 写法「成都市」。重名地名必须带省份消歧。
    """
    raw = (text or "").strip()
    if not raw:
        return None
    key = _norm_place(raw)
    if not key:
        return None
    places = load_places()
    exact = []
    loose = []
    for row in places:
        p, n = row["p"], row["n"]
        full = _norm_place(p + n)
        full_sp = _norm_place(p + " " + n)
        if raw == f"{p} {n}" or key in (full, full_sp):
            exact.append(row)
            continue
        if key == _norm_place(n):
            loose.append(row)
    rows = exact or loose
    if not rows:
        return None
    # 同一实体可能在数据里重复（如重庆/四川历史条目）；经纬度一致时视为一个。
    uniq = {(r["p"], r["n"], round(r["lon"], 4)): r for r in rows}
    coords = {(round(r["lon"], 4), r["n"]) for r in uniq.values()}
    if len(coords) != 1:
        return None
    r = next(iter(uniq.values()))
    return {
        "label": f"{r['p']} {r['n']}",
        "province": r["p"],
        "name": r["n"],
        "lon": r["lon"],
        "tz_offset_min": CN_TZ_OFFSET_MIN,
        "precision": "county-or-city",
        "mainland_cn": r["p"] not in ("香港", "澳门", "台湾"),
    }


def shichen_name(hour: int) -> str:
    return "子丑寅卯辰巳午未申酉戌亥"[((hour + 1) // 2) % 12] + "时"


def fmt_dt(dt: datetime) -> str:
    return dt.strftime("%Y-%m-%d %H:%M")
