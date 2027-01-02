#!/usr/bin/env python3
"""R116 离线重绘高置信错配塔罗小牌。

仅资产生产工具：不接入运行时、不保存密钥。密钥从 AGNES_API_KEY 或
AGNES_KEY_FILE 读取；中文站用 AGNES_BASE_URL=https://api.agnes-ai.cn/v1。
输出候选到 /tmp/r116-tarot，人工筛选后才替换 web/static/tarot。
"""
import base64
import os
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from image_gen import gen_agnes

OUT = Path("/tmp/r116-tarot")
RAW = OUT / "raw"
FINAL = OUT / "final"

STYLE = (
    "cute chubby cream plush animal tarot illustration, soft warm cream beige "
    "and pastel lavender palette, children's picture book illustration, kawaii, "
    "thick soft rounded shapes, gentle cozy lighting, clean full-card composition, "
    "no text, no letters, no watermark, no logo, no border"
)

# 牌义核心参考 Waite/现代通用义，画面保留项目奶油系可爱动物重绘口径。
JOBS = {
    "minor-wand-04": "four tall wooden staffs planted in the ground, two on the left and two on the right, flower garlands hanging between them like a festive garden arch, several happy small animals celebrating a warm homecoming beneath, harvest garland, joyful reunion, exactly four visible staffs and no more",
    "minor-wand-05": "five playful small animals in a friendly mock competition, each holding one wooden wand, their five wands crossing in playful chaos, energetic but safe, nobody hurt, exactly five wands and no more",
    "minor-wand-06": "one proud happy bear riding a small pony in a tiny victory parade, holding a wooden wand with a laurel wreath and ribbon, friends applauding, five more upright wands around, success and recognition, exactly six wands and no more",
    "minor-wand-09": "a tired but determined little bunny with a small bandage leaning on one wooden wand, eight upright wands forming a protective fence behind it, brave last stand, exactly nine wands and no more, cozy not scary",
    "minor-wand-10": "one small bear bent forward under a heavy backpack bundle of wooden wands, ten wand tips clearly visible in a fan at the top of the bundle, walking up a gentle hill toward a tiny warm cottage, burden and responsibility, exactly ten wooden wands and no more",
    "minor-cup-03": "three happy animal friends standing in a circle raising three golden cups together in celebration, flowers and confetti, friendship and shared joy, exactly three cups and no more",
    "minor-cup-05": "inventory composition: in the foreground exactly three empty golden cups lying on their sides; behind the small cloaked bunny exactly two full golden cups standing upright side by side; tiny bridge and warm cottage in distance, soft rain clearing, grief with hope, exactly five golden cups total and no extra cup shapes",
    "minor-sword-03": "a large soft heart-shaped cushion pierced by three blunt decorative silver swords, gentle rain clouds, one sad little bunny sitting beside it with a comforting friend, heartbreak and clarity, no blood, exactly three swords and no more",
    "minor-sword-05": "a fox holding three blunt silver swords after a quarrel, two more swords dropped on the ground, two small animal friends walking away disappointed, storm clouds beginning to clear, hollow victory, exactly five swords and no more",
    "minor-sword-06": "a bunny parent and small bunny sitting in a tiny wooden boat, with exactly six blunt silver swords standing upright inside the boat at the bow; count six visible hilts one two three four five six; sailing from rippled water toward calm glowing dawn water, quiet transition and healing, exactly six swords total and no extra sword shapes",
    "minor-sword-08": "a small bunny loosely surrounded by exactly eight blunt silver swords standing in the ground, four swords on the left and four on the right with a clear open path forward, loose blindfold slipping off, ropes loose, self-imposed restriction with a way out, exactly eight swords total and no extra sword shapes",
    "minor-sword-10": "before dawn, a small bear lying face down on a quiet hill looking exhausted after the worst moment, ten blunt silver swords stuck in the ground far behind it in a row, dark clouds breaking with a thin sunrise, painful ending then recovery, no blood, exactly ten swords and no more",
    "minor-coin-03": "three animal craftspeople collaborating at a wooden workbench, one carving a golden pentacle coin, one holding blueprint paper, one advising, cathedral-like workshop arch, three golden pentacle coins visible, teamwork and skill, exactly three pentacles and no more",
    "minor-coin-04": "a cautious little bear sitting stiffly on a treasure box and tightly hugging four golden pentacle coins, one balanced on its head, two in its paws, one under its foot, possessive security, exactly four pentacles and no more",
    "minor-coin-08": "a focused fox craftsperson carving one golden pentacle coin at a workbench; behind it exactly seven finished golden pentacle coins hang in a row, count seven on the rack plus the one being carved equals eight; tools and wood shavings, patient practice and craftsmanship, exactly eight golden pentacle coins total and no extra coin shapes",
}

REF_FILES = [
    Path("web/static/tarot/minor-wand-01.jpg"),
    Path("web/static/tarot/minor-cup-01.jpg"),
    Path("web/static/tarot/minor-sword-01.jpg"),
]


def data_uri(path: Path) -> str:
    return "data:image/jpeg;base64," + base64.b64encode(path.read_bytes()).decode()


def style_refs(enabled: bool) -> list[str] | None:
    if not enabled:
        return None
    return [data_uri(p) for p in REF_FILES if p.exists()]


def generate(name: str, use_refs: bool = True) -> bool:
    prompt = STYLE + ", " + JOBS[name]
    RAW.mkdir(parents=True, exist_ok=True)
    FINAL.mkdir(parents=True, exist_ok=True)
    raw = RAW / f"{name}.png"
    try:
        r = gen_agnes(prompt, str(raw), model="agnes-image-2.5-flash",
                      size="1K", ratio="9:16", images=style_refs(use_refs))
        if not r.get("ok"):
            print(f"FAIL {name}: {r.get('error')}", flush=True)
            return False
        from PIL import Image
        im = Image.open(raw).convert("RGB")
        # 目标牌面规格固定 380×677。9:16 原图先按宽裁到该比例，再 LANCZOS 缩放。
        w, h = im.size
        target_ratio = 380 / 677
        cur = w / h
        if cur > target_ratio:
            nw = int(h * target_ratio)
            x = (w - nw) // 2
            im = im.crop((x, 0, x + nw, h))
        elif cur < target_ratio:
            nh = int(w / target_ratio)
            y = max(0, (h - nh) // 2)
            im = im.crop((0, y, w, min(h, y + nh)))
        im = im.resize((380, 677), Image.LANCZOS)
        out = FINAL / f"{name}.jpg"
        im.save(out, "JPEG", quality=88, optimize=True)
        print(f"OK {name} {out.stat().st_size//1024}KB {r.get('elapsed')}s", flush=True)
        return True
    except Exception as e:
        print(f"FAIL {name}: {type(e).__name__}: {e}", flush=True)
        return False


def main() -> int:
    only = [x for x in sys.argv[1:] if x != "--no-ref"]
    use_refs = "--no-ref" not in sys.argv[1:]
    names = only or list(JOBS)
    os.environ.setdefault("AGNES_BASE_URL", "https://api.agnes-ai.cn/v1")
    ok = 0
    for n in names:
        if n not in JOBS:
            print(f"unknown card {n}", flush=True)
            continue
        ok += int(generate(n, use_refs))
        time.sleep(1)
    print(f"done {ok}/{len(names)}", flush=True)
    return 0 if ok == len(names) else 1


if __name__ == "__main__":
    raise SystemExit(main())
