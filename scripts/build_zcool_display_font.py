#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""生成 ZCOOL KuaiLe 标题显示子集。

ZCOOL 只服务品牌字、登录墙标题、h1/h2；正文不是它的消费者。inventory 从
静态标题、动态结果卡标题、明星合盘名单和 safety 标题推导，避免把整份
CJK 字体 preload 给首访用户。

构建依赖只在本机/开发环境需要：fontTools + brotli（pyftsubset）。
运行：python3 scripts/build_zcool_display_font.py

源字体来自 google/fonts 官方仓库的 OFL TTF：
https://github.com/google/fonts/tree/main/ofl/zcoolkuaile
上游 TTF sha256=
812a6fc1fe54b6d73a419245c32dfeba8aa33104d5be90d1cf6af082007cb71d；
仓库内保存为等价的 ZCOOLKuaiLe-Regular.woff2（避免触发 *.ttf 的 Git LFS 规则）。
"""
from __future__ import annotations

import json
import re
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
STATIC = ROOT / "web" / "static"
ASSETS = ROOT / "assets-src" / "fonts"
SOURCE = ASSETS / "ZCOOLKuaiLe-Regular.woff2"
INVENTORY = ASSETS / "zcool-kuaile-needed.txt"
FONT_VERSION = "r130"
OUTPUT = STATIC / "fonts" / f"zcool-kuaile-display-{FONT_VERSION}.woff2"

ASCII_CHARS = (
    "0123456789"
    "abcdefghijklmnopqrstuvwxyz"
    "ABCDEFGHIJKLMNOPQRSTUVWXYZ"
)
PUNCT = " ·—…、。《》「」『』！（），：；？～"

# 静态 h1/h2 之外的固定文案：品牌/登录墙，以及 JS 动态拼出的结果卡 h2。
FIXED_TEXTS = [
    "小满的解忧铺",
    "欢迎来到小满",
    "和「」的合盘",
    "这件事不该靠占卜定",
    "先别急着让牌替你拍板",
    "这个话题不该靠占卜定",
    "八字合婚",
    "桃花运",
    "起名推荐",
    "今日完整解读",
    "排盘结果",
    "六爻卦象",
    "梦翻翻",
    "塔罗占卜",
]


def _strip_tags(html: str) -> str:
    return re.sub(r"<[^>]+>", "", html)


def _static_heading_texts() -> list[str]:
    src = (STATIC / "index.html").read_text(encoding="utf-8")
    return [
        _strip_tags(x)
        for x in re.findall(r"<h[12][^>]*>(.*?)</h[12]>", src, re.S)
    ]


def _safety_titles() -> list[str]:
    src = (ROOT / "src" / "guji" / "safety.py").read_text(encoding="utf-8")
    block = re.search(r"_TITLES\s*=\s*\{(.*?)\n\}", src, re.S)
    if not block:
        raise SystemExit("safety.py 里找不到 _TITLES 块")
    return re.findall(r":\s*[\"']([^\"']+)[\"']", block.group(1))


def _celeb_names() -> list[str]:
    data = json.loads((STATIC / "celeb.json").read_text(encoding="utf-8"))
    return [str(x.get("n") or "") for x in data]


def build_inventory() -> str:
    texts = (
        _static_heading_texts()
        + FIXED_TEXTS
        + _safety_titles()
        + _celeb_names()
    )
    chars = set("".join(texts))
    chars.update(ASCII_CHARS)
    chars.update(PUNCT)
    chars = {c for c in chars if c.strip() or c == " "}
    return "".join(sorted(chars))


def _wrap_chars(chars: str, width: int = 80) -> str:
    return "\n".join(chars[i:i + width] for i in range(0, len(chars), width)) + "\n"


def main() -> int:
    if not SOURCE.exists():
        raise SystemExit(f"缺官方源字体：{SOURCE}")
    chars = build_inventory()
    INVENTORY.write_text(_wrap_chars(chars), encoding="utf-8")
    OUTPUT.parent.mkdir(parents=True, exist_ok=True)
    cmd = [
        "pyftsubset", str(SOURCE),
        f"--text-file={INVENTORY}",
        "--flavor=woff2",
        f"--output-file={OUTPUT}",
        "--no-hinting",
        "--desubroutinize",
    ]
    subprocess.run(cmd, check=True)

    # 构建期自检：输出 cmap 必须覆盖“源字体确实拥有”的库存；否则宁可失败
    # 也不让标题豆腐块上线。官方 ZCOOL 2.001 原本就没有「筊」——现网该字
    # 一直走 serif 回退；把它留在库存里便于未来源字体补齐，但不当作回归。
    try:
        from fontTools.ttLib import TTFont
    except Exception as exc:  # pragma: no cover - 构建环境提示
        raise SystemExit("需要系统 Python 的 fontTools 来校验输出字体") from exc

    def cmap_of(path: Path) -> set[int]:
        font = TTFont(str(path))
        out = set()
        for table in font["cmap"].tables:
            out.update(table.cmap.keys())
        return out

    source_cmap = cmap_of(SOURCE)
    impossible = sorted(c for c in chars if ord(c) not in source_cmap)
    output_cmap = cmap_of(OUTPUT)
    required = [c for c in chars if c not in impossible]
    missing = sorted(c for c in required if ord(c) not in output_cmap)
    if missing:
        raise SystemExit("输出字体缺库存字形：" + "".join(missing))
    if impossible:
        print("源字体本无字形，继续走既有回退：" + "".join(impossible))
    font = TTFont(str(OUTPUT))
    print(
        f"ZCOOL display subset: {len(chars)} chars, "
        f"{len(font.getGlyphOrder())} glyphs, {OUTPUT.stat().st_size} bytes -> {OUTPUT}"
    )
    return 0


if __name__ == "__main__":
    sys.exit(main())
