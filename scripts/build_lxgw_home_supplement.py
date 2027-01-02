#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""build_lxgw_home_supplement.py — 给 LXGW 首页 curated 字体补字形。

用途：R12 的 lxgwwenkai-home.woff2 是“首页/年度日运”精确库存；文案演进后，
少量首页字会落回 50–60KB 的作者切片。这里只把库存清单中、作者字体真实
含有的字形从同源切片复制进新的版本化 home 字体，不改视觉设计、不重排字体族。

构建依赖（开发/CI）：fontTools + brotli。运行：
  python scripts/build_lxgw_home_supplement.py
"""
from __future__ import annotations

import argparse
import copy
import os
from pathlib import Path

from fontTools.ttLib import TTFont

ROOT = Path(__file__).resolve().parent.parent
LXGW = ROOT / "web" / "static" / "fonts" / "lxgw"
DEFAULT_IN = LXGW / "lxgwwenkai-home.woff2"
DEFAULT_OUT = LXGW / "lxgwwenkai-home-r132.woff2"
DEFAULT_INV = ROOT / "assets-src" / "fonts" / "lxgw-home-extra-r132.txt"


def read_inventory(path: Path) -> list[int]:
    chars: list[str] = []
    for line in path.read_text(encoding="utf-8").splitlines():
        line = line.split("#", 1)[0].strip()
        if line:
            chars.extend(ch for ch in line if not ch.isspace())
    out: list[int] = []
    seen: set[int] = set()
    for ch in chars:
        cp = ord(ch)
        if cp not in seen:
            seen.add(cp)
            out.append(cp)
    return out


def slice_fonts() -> list[tuple[Path, TTFont]]:
    files = sorted(LXGW.glob("lxgwwenkai-regular-subset-*.woff2"))
    if not files:
        raise SystemExit("找不到 LXGW 作者切片")
    return [(p, TTFont(p)) for p in files]


def add_codepoint(base: TTFont, src: TTFont, cp: int, order: list[str],
                  seen: set[str]) -> int:
    """复制一个码点对应字形（含复合组件），返回新增 glyph 数。"""
    scmap = src.getBestCmap()
    if cp not in scmap:
        raise ValueError(f"源字体缺少 U+{cp:04X}")
    added = 0

    def copy_glyph(gname: str) -> None:
        nonlocal added
        if gname in seen:
            return
        glyph = copy.deepcopy(src["glyf"][gname])
        if getattr(glyph, "isComposite", lambda: False)():
            for comp in glyph.components:
                copy_glyph(comp.glyphName)
        base["glyf"].glyphs[gname] = glyph
        base["hmtx"].metrics[gname] = copy.deepcopy(src["hmtx"].metrics[gname])
        if "vmtx" in src and "vmtx" in base:
            base["vmtx"].metrics[gname] = copy.deepcopy(src["vmtx"].metrics[gname])
        seen.add(gname)
        order.append(gname)
        added += 1

    copy_glyph(scmap[cp])
    for table in base["cmap"].tables:
        table.cmap[cp] = scmap[cp]
    return added


def build(inp: Path, out: Path, inv: Path) -> dict:
    cps = read_inventory(inv)
    if any(cp > 0xFFFF for cp in cps):
        raise SystemExit("home 字体目前只有 BMP cmap；补丁清单含补充平面字符")
    base = TTFont(inp)
    bcmap = base.getBestCmap()
    order = list(base.getGlyphOrder())
    seen = set(order)
    sources = slice_fonts()
    missing: list[int] = []
    already: list[int] = []
    copied: list[int] = []
    glyph_added = 0
    for cp in cps:
        if cp in bcmap:
            already.append(cp)
            continue
        hit = next((ft for _p, ft in sources if cp in ft.getBestCmap()), None)
        if hit is None:
            missing.append(cp)
            continue
        glyph_added += add_codepoint(base, hit, cp, order, seen)
        copied.append(cp)
    if missing:
        raise SystemExit("作者切片也缺少这些字符：" +
                         " ".join(f"U+{cp:04X}" for cp in missing))
    if not copied:
        raise SystemExit("清单字符全部已在 home 字体中；请改输入或清单")

    base.glyphOrder = order
    base["glyf"].glyphOrder = order
    base["maxp"].numGlyphs = len(order)
    try:
        base["maxp"].recalc(base)
    except Exception:
        pass
    base["hhea"].numberOfHMetrics = len(order)
    if "vhea" in base:
        base["vhea"].numberOfVMetrics = len(order)
    out.parent.mkdir(parents=True, exist_ok=True)
    base.save(out)
    for _p, ft in sources:
        ft.close()
    base.close()

    chk = TTFont(out)
    cmap = chk.getBestCmap()
    absent = [cp for cp in cps if cp not in cmap]
    report = {
        "output": str(out), "size": os.path.getsize(out),
        "inventory": len(cps), "copiedCodepoints": len(copied),
        "already": len(already), "glyphsAdded": glyph_added,
        "glyphs": chk["maxp"].numGlyphs, "cmap": len(cmap),
        "absent": absent,
    }
    chk.close()
    if absent:
        raise SystemExit("输出字体 cmap 缺字符：" +
                         " ".join(f"U+{cp:04X}" for cp in absent))
    return report


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--input", type=Path, default=DEFAULT_IN)
    ap.add_argument("--output", type=Path, default=DEFAULT_OUT)
    ap.add_argument("--inventory", type=Path, default=DEFAULT_INV)
    args = ap.parse_args()
    report = build(args.input, args.output, args.inventory)
    print("lxgw-home-supplement", report)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
