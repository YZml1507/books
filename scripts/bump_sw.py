#!/usr/bin/env python3
"""把 sw.js 的 CACHE 名与 shell-hash 标记同步到 shell 文件集的当前内容哈希。

用法：改了 web/static/ 下任何壳文件后跑 `python scripts/bump_sw.py`。
selftest 的 sw.shell_hash 闸会强制这一步——不改就直接红。

R230t（R31-P2-11）：此前只哈希 app.js——改 styles.css/index.html/
图标不 bump，老客仍粘旧壳（缓存名没变，SW 不重装）。现在哈希 SHELL
预缓存清单里所有文件的拼接内容；清单本身变了也计入。
"""
import hashlib
import re
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
STATIC = ROOT / "web" / "static"
SW = STATIC / "sw.js"

LINE = re.compile(r"var CACHE = '[^']*';\s*// shell-hash: \S+")
SHELL_LIST = re.compile(r"var SHELL = \[([^\]]*)\]")


# R2345（R63-P2-2）：二线资产（牌面/星座卡/海报底图/字体分片）只走
# 运行时缓存——内容变更不换 CACHE 名 = 老客无限期看旧图。纳入哈希：
# 改这些文件同样必须 bump，SW 重装后运行时缓存随 CACHE 名一起换新。
EXTRA_GLOBS = (
    "tarot/*",
    "cream/zodiac-*.jpg",
    "shared/poster-bg-*.jpg",
    "cream/poster-mascot.png",
    "cream/icon-512-maskable.png",
    # R3317：开运壁纸底图（二线资产）内容变更同样要换 CACHE 名。
    "wallpapers/*.jpg",
    "fonts/lxgw/lxgwwenkai-regular-subset-*.woff2",
    # R169：curated home 字体补字形也属于运行时资产内容变更。
    "fonts/lxgw/lxgwwenkai-home*.woff2",
    # R2349u（R91-P2-5）：og 分享卡此前漏出哈希——换图不 bump，
    # 已装用户/分享爬虫无限期看旧卡。
    "shared/og-card.jpg",
    # R3317-F：vendored 库（qrcode 等懒加载件，libs 躲开 .gitignore vendor/ 排除）更新也要换 CACHE 名。
    "libs/*.js",
    # R3341（审-低）：运行时懒加载的 cream 图族此前不进哈希——
    # 换图不 bump，已装用户 RT 桶无限期看旧图。
    "cream/dream-*.jpg",
    "cream/sign-*.jpg",
    "cream/scene-*.jpg",
    "cream/bear-scene-*.jpg",
    "cream/persona-*.jpg",
    "cream/hehun-bear*.jpg",
    # R3247：明星合盘名单（运行时 fetch /static/celeb.json）同口径。
    "celeb.json",
    # R3396（记账）：soulmate 六张氛围图同病——换图必须换 CACHE 名。
    # R3402 修正：图在 static/soulmate/ 不在 cream/——原 glob 零命中。
    "soulmate/sm-*.jpg",
    # R78（用户实测：守护图腾/灵魂角色卡头插画换透明底）：这两组 PNG
    # 同样是无 ?v 的二线资产（.sm-hero 直接 img src），此前不在哈希里，
    # 换图老客靠 SW 缓存无限期看旧图。补进来。
    "icons/gd-*.png",
    "icons/ic-*.png",
    # R81（用户直报 2026-11-19 第 4 条「水晶，名片这些你都没有用生图
    # 模型（agnes）画出来呀」）：守护水晶/灵魂名片的 agnes 烘图同样走
    # .sm-hero 直链（无 ?v），同口径纳入。
    "img/gem/*.jpg",
    "img/nc/*.jpg",
)


def _extra_paths() -> list[Path]:
    out: list[Path] = []
    for g in EXTRA_GLOBS:
        hits = sorted(STATIC.glob(g))
        # R3402：零命中 glob 是错路径——cream/sm-*.jpg 曾空挂一年。
        # 真删图时请同步删条目，而不是让死 glob 留着骗哈希。
        if not hits:
            raise SystemExit(f"EXTRA_GLOBS 零命中（路径写错或文件已删）：{g}")
        out.extend(hits)
    # R3403：去重且保序——重叠 glob 同件两次入哈希会与 selftest
    # 内嵌表口径分叉；顺序也必须与内嵌表逐组一致（哈希按序拼接）。
    _seen: set[Path] = set()
    _dedup: list[Path] = []
    for _p in out:
        if _p not in _seen:
            _seen.add(_p)
            _dedup.append(_p)
    return _dedup


def _shell_paths(src: str) -> list[Path]:
    m = SHELL_LIST.search(src)
    if not m:
        raise SystemExit("sw.js 里找不到 SHELL 预缓存清单")
    out = []
    for url in re.findall(r"'([^']+)'", m.group(1)):
        if url == "/":
            url = "/static/index.html"
        if url.startswith("/static/"):
            out.append(STATIC / url[len("/static/"):])
    return out


def shell_hash() -> str:
    src = SW.read_text(encoding="utf-8")
    h = hashlib.sha256()
    for p in _shell_paths(src) + _extra_paths():
        h.update(p.name.encode())
        h.update(b"\0")
        # R2349u（R91-P2-5）：缺文件此前按 MISSING 静默计哈希——
        # 核心壳件漏装会让 SW install 失败且闸还绿着。直接报错。
        if not p.exists():
            raise SystemExit(f"壳清单文件缺失：{p.relative_to(STATIC)}")
        h.update(p.read_bytes())
        h.update(b"\0")
    return h.hexdigest()[:12]


def main() -> int:
    h = shell_hash()
    src = SW.read_text(encoding="utf-8")
    new_line = f"var CACHE = 'books-shell-{h}';   // shell-hash: {h}"
    out, n = LINE.subn(new_line, src)
    if n != 1:
        raise SystemExit(f"sw.js 里 shell-hash 行匹配 {n} 处（应恰 1 处）")
    if out == src:
        print(f"已是最新 books-shell-{h}")
        return 0
    SW.write_text(out, encoding="utf-8")
    print(f"CACHE -> books-shell-{h}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
