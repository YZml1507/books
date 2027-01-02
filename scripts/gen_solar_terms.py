#!/usr/bin/env python3
"""离线生成 1900–2100 二十四节气民用历参考时刻压缩表。

开发/审计工具：使用 Skyfield + NASA JPL DE440s 求真春分点太阳视黄经交点。
按 GB/T 33661-2017 的现代编算口径，1972 年及以后输出 UTC+8 对应的
UTC 参考时刻，1972 年前输出 UT1+8 对应的 UT1 参考时刻。生成结果写入
src/guji/solar_terms_data.py；该数据模块运行时只依赖标准库，
Skyfield/numpy 不进入生产运行时依赖。

用法：
    python3 scripts/gen_solar_terms.py

可选环境变量：
    SKYFIELD_DIR   de440s.bsp 缓存目录（默认 ~/.cache/skyfield）
"""
from __future__ import annotations

import base64
import hashlib
import math
import os
import zlib
from datetime import datetime, timedelta, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
OUT = ROOT / "src" / "guji" / "solar_terms_data.py"

START_YEAR = 1900
END_YEAR = 2100
BASE_TS = int(datetime(1900, 1, 1, tzinfo=timezone.utc).timestamp())
DE440S_SHA256 = "c1c7feeab882263fc493a9d5a5b2ddd71b54826cdf65d8d17a76126b260a49f2"

# 公历年内的天文顺序；角度以春分=0°、真春分点视黄经为准。
TERMS: tuple[tuple[str, int, int, int], ...] = (
    ("小寒", 285, 1, 5), ("大寒", 300, 1, 20),
    ("立春", 315, 2, 4), ("雨水", 330, 2, 19),
    ("惊蛰", 345, 3, 5), ("春分", 0, 3, 20),
    ("清明", 15, 4, 5), ("谷雨", 30, 4, 20),
    ("立夏", 45, 5, 5), ("小满", 60, 5, 21),
    ("芒种", 75, 6, 6), ("夏至", 90, 6, 21),
    ("小暑", 105, 7, 7), ("大暑", 120, 7, 23),
    ("立秋", 135, 8, 7), ("处暑", 150, 8, 23),
    ("白露", 165, 9, 8), ("秋分", 180, 9, 23),
    ("寒露", 195, 10, 8), ("霜降", 210, 10, 23),
    ("立冬", 225, 11, 7), ("小雪", 240, 11, 22),
    ("大雪", 255, 12, 7), ("冬至", 270, 12, 22),
)


def _put_varint(value: int, out: bytearray) -> None:
    if value < 0:
        raise ValueError("varint only supports non-negative integers")
    while True:
        byte = value & 0x7F
        value >>= 7
        if value:
            out.append(byte | 0x80)
        else:
            out.append(byte)
            return


def _reference_second(timescale, root: datetime, year: int) -> int:
    """把求根得到的物理时刻转成农历编算使用的民用参考历元秒。"""
    if year >= 1972:
        return math.floor(root.timestamp() + 0.5)
    # 1972 年前现代农历编算用 UT1+8，而不是把今天的原子时 UTC 向前
    # 投影。二者在该年代可差十几至几十秒，跨午夜时会翻节气日期。
    t = timescale.from_datetime(root)
    uy, um, ud, uh, uminute, usec = t.ut1_calendar()
    minute0 = datetime(int(uy), int(um), int(ud), int(uh), int(uminute))
    epoch_seconds = (minute0 - datetime(1970, 1, 1)).total_seconds()
    return math.floor(epoch_seconds + float(usec) + 0.5)


def _solve_second(earth, sun, timescale, year: int, month: int, day: int,
                  target_deg: int) -> int:
    """求目标视黄经穿越点，返回最接近的民用历参考历元秒。"""
    center = datetime(year, month, day, tzinfo=timezone.utc)
    lo = center - timedelta(days=3)
    hi = center + timedelta(days=3)

    def longitude_deg(dt: datetime) -> float:
        t = timescale.from_datetime(dt)
        pos = earth.at(t).observe(sun).apparent()
        return pos.ecliptic_latlon(epoch="date")[1].degrees

    def gap(dt: datetime) -> float:
        return (longitude_deg(dt) - target_deg + 180.0) % 360.0 - 180.0

    # 太阳视黄经约 0.9856°/日且短期近乎线性；从节气常见日期出发，
    # Newton 3–5 次即可收敛到亚秒。失败时才退回 ±3 天二分。
    root = center
    rate_deg_per_hour = 0.98564736 / 24.0
    converged = False
    for _ in range(12):
        root_g = gap(root)
        if abs(root_g) < 1e-8:
            converged = True
            break
        root = root - timedelta(hours=root_g / rate_deg_per_hour)

    if not converged:
        lo_g = gap(lo)
        hi_g = gap(hi)
        if lo_g * hi_g > 0:
            raise RuntimeError(
                f"bracket failed: {year}-{month:02d}-{day:02d} "
                f"target={target_deg} gap=({lo_g},{hi_g})"
            )
        for _ in range(48):
            mid = lo + (hi - lo) / 2
            mid_g = gap(mid)
            if lo_g * mid_g <= 0:
                hi = mid
            else:
                lo, lo_g = mid, mid_g
        root = lo + (hi - lo) / 2
    return _reference_second(timescale, root, year)


def _encode_timestamps(timestamps: list[int]) -> tuple[str, str, int]:
    if len(timestamps) != (END_YEAR - START_YEAR + 1) * len(TERMS):
        raise RuntimeError(f"unexpected count: {len(timestamps)}")
    if any(b <= a for a, b in zip(timestamps, timestamps[1:])):
        raise RuntimeError("timestamps are not strictly increasing")
    raw = bytearray()
    prev = BASE_TS
    for ts in timestamps:
        _put_varint(ts - prev, raw)
        prev = ts
    packed = zlib.compress(bytes(raw), level=9)
    encoded = base64.b85encode(packed).decode("ascii")
    digest = hashlib.sha256(bytes(raw)).hexdigest()
    return encoded, digest, len(raw)


def _wrap_ascii(text: str, width: int = 100) -> str:
    return "\n".join(
        f"    \"{text[i:i + width]}\"" for i in range(0, len(text), width)
    )


def main() -> None:
    try:
        from skyfield.api import Loader, load
    except ImportError as exc:  # pragma: no cover - 开发工具友好报错
        raise SystemExit(
            '缺少开发依赖 skyfield；请先运行：python3 -m pip install "skyfield==1.55"'
        ) from exc
    cache_dir = Path(os.environ.get(
        "SKYFIELD_DIR", str(Path.home() / ".cache" / "skyfield")))
    cache_dir.mkdir(parents=True, exist_ok=True)
    loader = Loader(str(cache_dir))
    kernel_path = cache_dir / "de440s.bsp"
    eph = loader("de440s.bsp")
    digest = hashlib.sha256(kernel_path.read_bytes()).hexdigest()
    if digest != DE440S_SHA256:
        raise SystemExit(
            "de440s.bsp SHA256 与生成基线不一致；"
            "请核对 NASA JPL 内核文件后再重建节气表")
    timescale = load.timescale()
    earth = eph["earth"]
    sun = eph["sun"]

    timestamps: list[int] = []
    for year in range(START_YEAR, END_YEAR + 1):
        for _name, deg, month, day in TERMS:
            timestamps.append(_solve_second(
                earth, sun, timescale, year, month, day, deg))

    encoded, digest, raw_len = _encode_timestamps(timestamps)
    names = ", ".join(repr(name) for name, *_ in TERMS)
    content = f'''"""1900–2100 二十四节气民用历参考时刻压缩表（自动生成，勿手改）。

生成脚本：scripts/gen_solar_terms.py
天文来源：NASA JPL DE440s（1849–2150）+ Skyfield，真春分点太阳视黄经。
时间口径：1972 年及以后为 UTC；1972 年前为 UT1（GB/T 33661-2017
农历编算口径）。为便于压缩，表内整数是把该参考时刻按连续 Gregorian
民用历映射到 1970-01-01 历元后的秒数；1972 年前不是物理 POSIX 时间戳。
编码：按公历年与节气天文顺序排列，相邻差值 varint 后 zlib/base85。
运行时只使用 Python 标准库；Skyfield/numpy 不是生产依赖。
"""
from __future__ import annotations

import base64
import functools
import hashlib
import zlib
from datetime import datetime, timedelta

START_YEAR = {START_YEAR}
END_YEAR = {END_YEAR}
BASE_TS = {BASE_TS}
TERM_ORDER = ({names},)
RAW_SHA256 = "{digest}"
EXPECTED_COUNT = {len(timestamps)}

_PACKED_B85 = (
{_wrap_ascii(encoded)}
)


def _read_varint(buf: bytes, pos: int) -> tuple[int, int]:
    value = 0
    shift = 0
    while True:
        byte = buf[pos]
        pos += 1
        value |= (byte & 0x7F) << shift
        if not byte & 0x80:
            return value, pos
        shift += 7
        if shift > 63:
            raise ValueError("corrupt solar-term varint")


@functools.lru_cache(maxsize=1)
def civil_seconds_table() -> tuple[int, ...]:
    """解包全部节气民用历参考历元秒；进程内只解码一次。"""
    raw = zlib.decompress(base64.b85decode(_PACKED_B85))
    if hashlib.sha256(raw).hexdigest() != RAW_SHA256:
        raise ValueError("corrupt solar-term table digest")
    values: list[int] = []
    pos = 0
    prev = BASE_TS
    while pos < len(raw):
        delta, pos = _read_varint(raw, pos)
        prev += delta
        values.append(prev)
    if len(values) != EXPECTED_COUNT:
        raise ValueError("corrupt solar-term table length")
    return tuple(values)


def civil_second(year: int, name: str) -> int:
    """1900–2100 域内某节气的民用历参考历元秒。"""
    if not START_YEAR <= year <= END_YEAR:
        raise KeyError((year, name))
    term_index = TERM_ORDER.index(name)
    index = (year - START_YEAR) * len(TERM_ORDER) + term_index
    return civil_seconds_table()[index]


def civil_datetime(year: int, name: str) -> datetime:
    """1900–2100 域内某节气的 naive 参考时刻 datetime（秒级）。"""
    return datetime(1970, 1, 1) + timedelta(seconds=civil_second(year, name))
'''
    OUT.write_text(content, encoding="utf-8")
    print(f"wrote {OUT}")
    print(f"count={len(timestamps)} raw={raw_len}B packed={len(encoded)} chars sha256={digest}")
    print(f"sample 2024立春 UTC {datetime.fromtimestamp(timestamps[(2024-START_YEAR)*len(TERMS)+2], timezone.utc)}")
    print(f"sample 1951冬至 reference {datetime(1970, 1, 1) + timedelta(seconds=timestamps[(1951-START_YEAR)*len(TERMS)+23])}")


if __name__ == "__main__":
    main()
