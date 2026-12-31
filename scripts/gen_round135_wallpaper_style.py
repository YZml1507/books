#!/usr/bin/env python3
"""R135 离线重绘：统一三张跑偏开运壁纸的绘本小熊风格。

仅资产生产工具：不接入运行时、不保存密钥。密钥只从 AGNES_API_KEY 或
AGNES_KEY_FILE 读取。输出候选到 /tmp/r135-wallpaper-style，人工筛选后才替换
web/static。目标参考是多数派柔软奶油绘本小熊；wap-22 是本轮要修的跑偏图，
绝不再作为风格参考。
"""
import base64
import os
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
os.environ.setdefault("AGNES_BASE_URL", "https://api.agnes-ai.cn/v1")
from image_gen import gen_agnes

ROOT = Path(__file__).resolve().parents[1]
OUT = Path(os.environ.get("R135_OUT", "/tmp/r135-wallpaper-style"))
RAW = OUT / "raw"
FINAL = OUT / "final"

STYLE = (
    "soft cream plush picture-book illustration of a chubby cream teddy bear "
    "mascot in the exact same cozy visual family as the reference images: big "
    "round black dot eyes, tiny smile, round ears, blush cheeks, rounded soft "
    "body, warm cream beige and pastel palette, gentle painterly softness, "
    "subtle plush texture, warm diffused light, cozy healing mood, simple "
    "readable composition with a finished atmospheric background. Use the "
    "reference images only for art style, bear proportions, palette and "
    "lighting; do not copy their composition. Keep the upper half calm and "
    "uncluttered so product text can overlay it later. No text, no letters, "
    "no watermark, no logo. Not flat vector, no thick black sticker outline, "
    "no matte paper-cut look, not photorealistic, no glassy Pixar-like 3D "
    "render, no realistic photographic fur, no sparse blank clip-art background"
)

WAP_JOBS = {
    "wap-09": (
        "vertical portrait, the bear sitting on a soft grassy hill after rain, "
        "holding a small pastel umbrella while looking up at a large gentle "
        "rainbow arcing behind it, tiny raindrops sparkling in warm returning "
        "sunlight, lush but simple grass and small wildflowers, hopeful fresh "
        "after-rain mood, large calm pastel sky in the upper half"
    ),
    "wap-16": (
        "vertical portrait, the bear sitting in a soft spring meadow and "
        "leaning close to smell one large white daisy, small daisies and warm "
        "bokeh flowers around, tender morning sunlight, painterly grass with "
        "gentle depth, curious peaceful mood, large calm cream sky in the upper half"
    ),
    "wap-22": (
        "vertical portrait, cozy indoor rainy-day scene, the bear sitting on a "
        "wooden windowsill beside a tall rain-streaked window, soft warm cream "
        "walls, gentle grey-blue rain outside, a small warm cup nearby, plush "
        "blanket texture, quiet self-care mood, atmospheric and finished rather "
        "than empty, large calm upper wall area for text overlay"
    ),
}

REFS = [
    ROOT / "web/static/wallpapers/wap-00.jpg",
    ROOT / "web/static/wallpapers/wap-30.jpg",
    ROOT / "web/static/wallpapers/wap-39.jpg",
]


def data_uri(path: Path) -> str | None:
    if not path.exists():
        return None
    return "data:image/jpeg;base64," + base64.b64encode(path.read_bytes()).decode()


def style_refs() -> list[str]:
    return [x for x in (data_uri(p) for p in REFS) if x]


def crop_save(raw: Path, name: str) -> Path:
    from PIL import Image
    FINAL.mkdir(parents=True, exist_ok=True)
    im = Image.open(raw).convert("RGB")
    w, h = im.size
    target_ratio = 9 / 16
    out_size = (720, 1280)
    cur = w / h
    if cur > target_ratio:
        nw = int(h * target_ratio)
        x = (w - nw) // 2
        im = im.crop((x, 0, x + nw, h))
    elif cur < target_ratio:
        nh = int(w / target_ratio)
        y = max(0, (h - nh) // 2)
        im = im.crop((0, y, w, min(h, y + nh)))
    im = im.resize(out_size, Image.LANCZOS)
    out = FINAL / f"{name}.jpg"
    im.save(out, "JPEG", quality=84, optimize=True)
    return out


def generate(name: str, prompt: str, suffix: str = "") -> bool:
    RAW.mkdir(parents=True, exist_ok=True)
    raw = RAW / f"{name}{suffix}.png"
    try:
        r = gen_agnes(STYLE + ", " + prompt, str(raw),
                      model="agnes-image-2.5-flash", size="1K", ratio="9:16",
                      images=style_refs(), response_format="b64_json")
        if not r.get("ok"):
            print(f"FAIL {name}{suffix}: {r.get('error')}", flush=True)
            return False
        out = crop_save(raw, name + suffix)
        print(f"OK {name}{suffix} {out.stat().st_size // 1024}KB {r.get('elapsed')}s", flush=True)
        return True
    except Exception as e:
        print(f"FAIL {name}{suffix}: {type(e).__name__}: {e}", flush=True)
        return False


def main() -> int:
    names = sys.argv[1:] or list(WAP_JOBS)
    ok = 0
    for n in names:
        if n not in WAP_JOBS:
            print(f"unknown asset {n}", flush=True)
            continue
        ok += int(generate(n, WAP_JOBS[n]))
        time.sleep(1)
    print(f"done {ok}/{len(names)}", flush=True)
    return 0 if ok == len(names) else 1


if __name__ == "__main__":
    raise SystemExit(main())
