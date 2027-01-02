#!/usr/bin/env python3
"""R118 离线重绘：把 R116 的 15 张语义修正牌拉回原价绘本/贴纸风。

仅资产生产工具：不接入运行时、不保存密钥。密钥只从 AGNES_API_KEY 或
AGNES_KEY_FILE 读取；web/llm_config.json 是文本 LLM 配置，不能当生图 key。
输出候选到 /tmp/r118-tarot-style，人工筛选后才替换 web/static/tarot。
"""
import base64
import os
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
os.environ.setdefault("AGNES_BASE_URL", "https://api.agnes-ai.cn/v1")
from gen_round116_tarot import JOBS
from image_gen import gen_agnes

OUT = Path(os.environ.get("R118_OUT", "/tmp/r118-tarot-style"))
RAW = OUT / "raw"
FINAL = OUT / "final"
REF_DIR = Path(os.environ.get("R118_REF_DIR", "/tmp/r118-style-refs"))

# R118 用户实测纠偏：R116 的 "cream plush" 出成了米色 3D 毛绒/软写实，
# 与原 63 张牌的紫粉云+金星+粗圆描边绘本/贴纸风断裂。这里把风格写死。
STYLE = (
    "flat 2D cute children's sticker-book tarot illustration in the exact same "
    "visual style as the reference images: lavender purple and pink cloudy sky "
    "background, soft cream clouds, golden yellow stars and sparkles, thick "
    "rounded dark-brown outlines, bright saturated pastel colors, simple cel "
    "shading, whimsical kawaii chubby animal characters, magical cozy picture-book "
    "composition, clean full-card composition, no text, no letters, no watermark, "
    "no logo. Use the reference images only for art style and palette; do not "
    "copy their scene composition, object counts, poses, or actions. Absolutely "
    "no 3D render, no plush toy texture, no realistic fur, no beige monochrome "
    "palette, no photographic lighting, no watercolor realism"
)

# 不把待修旧图当参考：那些图本身就是语义错配来源。每张只用同花色
# 已确认较准确的牌面做风格/物件参照，避免模型继续复刻 hammock 等错场景。
SUIT_REFS = {
    "wand": ["minor-wand-01.jpg", "minor-wand-02.jpg", "minor-wand-03.jpg", "minor-wand-07.jpg"],
    "cup": ["minor-cup-01.jpg", "minor-cup-06.jpg", "minor-cup-09.jpg", "minor-cup-10.jpg"],
    "sword": ["minor-sword-01.jpg", "minor-sword-02.jpg", "minor-sword-07.jpg", "minor-sword-09.jpg"],
    "coin": ["minor-coin-01.jpg", "minor-coin-02.jpg", "minor-coin-07.jpg", "minor-coin-09.jpg"],
}



# R118 对少数高语义风险牌补强“清点式”提示；这些只影响离线生成，不进运行时。
PROMPT_OVERRIDES = {
    "minor-wand-09": "a tired but determined little bunny with a visible small bandage leaning on one wooden wand in its paw; behind it exactly eight upright wooden wands form a protective fence, count the fence wands one two three four five six seven eight; one wand in paw plus eight behind equals nine total, brave last stand, cozy not scary, no extra sticks",
    "minor-sword-05": "a small fox after a playful quarrel holding exactly three blunt silver swords in its arms, count the held swords one two three; exactly two more blunt silver swords lie dropped on the ground, count one two; two small animal friends walking away disappointed, storm clouds beginning to clear, hollow victory, three plus two equals exactly five swords total, no extra sword shapes",
    "minor-sword-10": "before dawn, a small bear lying face down on a quiet hill looking exhausted after the worst moment; far behind it exactly ten slim blunt silver swords stand in one neat row, count ten visible hilts one two three four five six seven eight nine ten; dark clouds breaking with a thin sunrise, painful ending then recovery, no blood, exactly ten swords total and no missing swords",
}

def data_uri(path: Path) -> str | None:
    if not path.exists():
        return None
    return "data:image/jpeg;base64," + base64.b64encode(path.read_bytes()).decode()


def refs_for(name: str) -> list[str]:
    suit = name.split("-")[1]
    refs = [data_uri(REF_DIR / fn) for fn in SUIT_REFS[suit]]
    return [x for x in refs if x]


def postprocess(name: str) -> bool:
    try:
        from PIL import Image
    except Exception:
        print(f"RAW {name}: Pillow unavailable, crop/resize locally", flush=True)
        return False
    raw = RAW / f"{name}.png"
    FINAL.mkdir(parents=True, exist_ok=True)
    im = Image.open(raw).convert("RGB")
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
    print(f"FINAL {name} {out.stat().st_size//1024}KB", flush=True)
    return True


def generate(name: str) -> bool:
    prompt = STYLE + ", " + PROMPT_OVERRIDES.get(name, JOBS[name])
    RAW.mkdir(parents=True, exist_ok=True)
    raw = RAW / f"{name}.png"
    try:
        r = gen_agnes(prompt, str(raw), model="agnes-image-2.5-flash",
                      size="1K", ratio="9:16", images=refs_for(name),
                      response_format="b64_json")
        if not r.get("ok"):
            print(f"FAIL {name}: {r.get('error')}", flush=True)
            return False
        print(f"OK {name} raw {r.get('elapsed')}s", flush=True)
        postprocess(name)
        return True
    except Exception as e:
        print(f"FAIL {name}: {type(e).__name__}: {e}", flush=True)
        return False


def main() -> int:
    names = sys.argv[1:] or list(JOBS)
    ok = 0
    for n in names:
        if n not in JOBS:
            print(f"unknown card {n}", flush=True)
            continue
        ok += int(generate(n))
        time.sleep(1)
    print(f"done {ok}/{len(names)}", flush=True)
    return 0 if ok == len(names) else 1


if __name__ == "__main__":
    raise SystemExit(main())
