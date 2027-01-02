#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""narrow_lxgw_unicode_ranges.py — 把 LXGW 切片声明收窄到真实 cmap。

作者分片的 unicode-range 是“可能支持”的下载提示：页面只要出现一个落在
声明里的字符，浏览器就下载整份切片；但声明里有 400 个码点在对应字体 cmap
中根本不存在（☾/✕/多数 emoji 等）。这些字符过去也不可能用 LXGW 渲染，
只造成空下载。本脚本把声明改为“原声明 ∩ 字体真实 cmap”，不重排字体族、
不改任何字形；缺失字符仍按原逻辑落系统字体。

用法：
  python scripts/narrow_lxgw_unicode_ranges.py          # 就地重写 lxgw.css
  python scripts/narrow_lxgw_unicode_ranges.py --check  # 只检查，差异时退出 1
"""
from __future__ import annotations

import argparse
import re
import sys
from pathlib import Path

from fontTools.ttLib import TTFont

ROOT = Path(__file__).resolve().parent.parent
CSS = ROOT / "web" / "static" / "fonts" / "lxgw.css"
FONT_ROOT = ROOT / "web" / "static" / "fonts"
FACE_RE = re.compile(r"@font-face\s*\{(.*?)\}", re.S)
URL_RE = re.compile(r"url\('\./(lxgw/lxgwwenkai-regular-subset-[^']+)'\)")
RANGE_RE = re.compile(r"unicode-range\s*:\s*([^;{}\n]+)")
TOKEN_RE = re.compile(r"U\+([0-9a-fA-F]+)(?:-([0-9a-fA-F]+))?")


def parse_ranges(text: str) -> set[int]:
    out: set[int] = set()
    for a, z in TOKEN_RE.findall(text):
        start = int(a, 16)
        end = int(z, 16) if z else start
        out.update(range(start, end + 1))
    return out


def format_ranges(cps: set[int]) -> str:
    vals = sorted(cps)
    if not vals:
        return ""
    runs: list[tuple[int, int]] = []
    start = prev = vals[0]
    for cp in vals[1:]:
        if cp == prev + 1:
            prev = cp
            continue
        runs.append((start, prev))
        start = prev = cp
    runs.append((start, prev))
    return ", ".join(
        f"U+{a:X}" if a == b else f"U+{a:X}-{b:X}" for a, b in runs)


def narrowed_css(text: str) -> tuple[str, dict]:
    stats = {"faces": 0, "declared": 0, "actual": 0, "removed": 0, "empty": 0}

    def repl(match: re.Match) -> str:
        body = match.group(1)
        um = URL_RE.search(body)
        rm = RANGE_RE.search(body)
        if not um or not rm:
            return match.group(0)
        path = FONT_ROOT / um.group(1)
        font = TTFont(path)
        cmap = set(font.getBestCmap())
        font.close()
        declared = parse_ranges(rm.group(1))
        actual = declared & cmap
        stats["faces"] += 1
        stats["declared"] += len(declared)
        stats["actual"] += len(actual)
        stats["removed"] += len(declared - actual)
        if not actual:
            stats["empty"] += 1
        tail = body[rm.end(1):]
        if not tail.endswith("\n"):
            tail += "\n"
        new_body = body[:rm.start(1)] + format_ranges(actual) + tail
        return "@font-face {" + new_body + "}"

    return FACE_RE.sub(repl, text), stats


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--check", action="store_true")
    args = ap.parse_args()
    old = CSS.read_text(encoding="utf-8")
    new, stats = narrowed_css(old)
    print("lxgw-range-narrow", stats,
          "bytes", len(old.encode()), "->", len(new.encode()))
    if args.check:
        if new != old:
            print("lxgw.css 未按真实 cmap 收窄", file=sys.stderr)
            return 1
        return 0
    if new != old:
        CSS.write_text(new, encoding="utf-8")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
