#!/usr/bin/env python3
"""R123 离线重绘：统一首页陪伴/开运插画风格。

仅资产生产工具：不接入运行时、不保存密钥。密钥只从 AGNES_API_KEY 或
AGNES_KEY_FILE 读取。输出候选到 /tmp/r123-visual-unify，人工筛选后才替换
web/static。目标风格以多数派 wap-00/30/39 为参照：柔软奶油绘本小熊，
不是扁平贴纸，也不是照片级 3D 写实。wap-22 后在 R135 被确认也是跑偏图，
绝不能回捞当风格参照。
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
OUT = Path(os.environ.get("R123_OUT", "/tmp/r123-visual-unify"))
RAW = OUT / "raw"
FINAL = OUT / "final"

STYLE = (
    "soft cream plush picture-book illustration of a chubby cream teddy bear "
    "mascot in the exact same cozy visual family as the reference images: big "
    "round black dot eyes, tiny smile, round ears, blush cheeks, rounded soft "
    "body, warm cream beige and pastel palette, gentle painterly softness, "
    "subtle plush texture, warm diffused light, cozy healing mood, simple "
    "readable composition. Use the reference images only for art style, bear "
    "proportions, palette and lighting; do not copy their composition. No text, "
    "no letters, no watermark, no logo. Not flat vector, no thick black sticker "
    "outline, no matte paper-cut look, not photorealistic, no glassy Pixar-like "
    "3D render, no realistic photographic fur"
)

WAP_JOBS = {
    "wap-30": "vertical portrait, the bear sitting on a small stone bridge at soft dusk holding a glowing paper lantern, snowy village roofs and warm windows in the distance, large calm sky in upper half for text overlay",
    "wap-31": "vertical portrait, the bear wearing a straw hat sitting on warm beach sand, tiny sailboat on a pastel sea horizon, gentle summer light, large calm sky in upper half for text overlay",
    "wap-32": "vertical portrait, the bear walking through falling golden autumn leaves while holding a round glowing paper lantern, warm orange evening, large calm upper sky for text overlay",
    "wap-33": "vertical portrait, the bear wearing a pink knitted scarf standing in soft snow and catching one snowflake on its paw, pale winter light, large calm upper space for text overlay",
    "wap-34": "vertical portrait, one single bear only, no companion animals, the bear with a tiny green backpack walking alone on a winding path through misty pastel green hills, fresh morning, large calm upper space for text overlay",
    "wap-35": "vertical portrait, the bear sleeping curled on a fluffy cloud in a deep blue night sky, crescent moon and tiny stars, dreamy quiet mood, large dark calm upper space for text overlay",
    "wap-36": "vertical portrait, deep blue snowy night, one single bear in a cozy scarf holding a glowing lantern beside a little snow-covered cabin with a warm glowing window, visible falling snow and snow-covered ground, peaceful winter night, large calm dark sky in upper half",
    "wap-38": "vertical portrait, the bear hugging a glowing star while sitting on a smiling crescent moon, soft lavender night sky and tiny stars, dreamy wish mood, large calm upper space",
    "wap-39": "vertical portrait, the bear sitting cross-legged on a rounded pastel hilltop in the lower third, seen from behind at a three-quarter angle, watching a peach and lavender sunrise with a small soft sun, two tiny birds, hopeful new-day mood, large calm upper sky",
}

SCENE_JOBS = {
    "bear-scene-good": "wide landscape scene, the bear stands on a sunny grassy hilltop with arms raised joyfully, big soft golden sun, tiny wildflowers and butterflies, bright warm morning light, cheerful but gentle",
    "bear-scene-sml": "wide cozy scene, the bear sips warm tea sitting at a window seat with soft peach sunset light, a small potted plant and gentle steam curls, contented quiet mood",
    "bear-scene-mid": "wide calm scene, the bear sits quietly on a windowsill looking at a mild plain sky with slow soft clouds, neutral peaceful everyday mood, soft even light",
    "bear-scene-bad": "wide rainy scene, the bear wrapped in a fluffy pink blanket sits inside a small cushion fort by a rain-streaked window holding warm cocoa, rain drops outside, cozy self-care healing mood, not sad or scary",
    "bear-scene-cozy": "wide cozy bedroom scene, one single bear sitting up in a soft pink bed with a warm bedside lamp, moon and stars outside the window, blankets and pillows, safe sleepy self-care mood",
    "bear-scene-lantern": "wide outdoor rainy evening street scene, exactly one single bear only, no second bear and no companion, the bear standing outdoors on wet pavement under a small umbrella while holding a glowing paper lantern, visible rain streaks, warm lantern lights reflecting softly on the wet street, cozy hopeful mood, soft painterly pastel storybook background, simplified shapes, not indoors, not a window scene, not photorealistic, no realistic city detail",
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


def crop_save(raw: Path, name: str, kind: str) -> Path:
    from PIL import Image
    FINAL.mkdir(parents=True, exist_ok=True)
    im = Image.open(raw).convert("RGB")
    w, h = im.size
    if kind == "wap":
        target_ratio = 9 / 16
        out_size = (720, 1280)
    else:
        target_ratio = 4 / 3
        out_size = (960, 720)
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


def generate(name: str, prompt: str, kind: str) -> bool:
    RAW.mkdir(parents=True, exist_ok=True)
    raw = RAW / f"{name}.png"
    ratio = "9:16" if kind == "wap" else "4:3"
    try:
        r = gen_agnes(STYLE + ", " + prompt, str(raw),
                      model="agnes-image-2.5-flash", size="1K", ratio=ratio,
                      images=style_refs(), response_format="b64_json")
        if not r.get("ok"):
            print(f"FAIL {name}: {r.get('error')}", flush=True)
            return False
        out = crop_save(raw, name, kind)
        print(f"OK {name} {out.stat().st_size // 1024}KB {r.get('elapsed')}s", flush=True)
        return True
    except Exception as e:
        print(f"FAIL {name}: {type(e).__name__}: {e}", flush=True)
        return False


def all_jobs() -> dict[str, tuple[str, str]]:
    jobs = {n: (p, "wap") for n, p in WAP_JOBS.items()}
    jobs.update({n: (p, "scene") for n, p in SCENE_JOBS.items()})
    return jobs


def main() -> int:
    jobs = all_jobs()
    names = sys.argv[1:] or list(jobs)
    ok = 0
    for n in names:
        if n not in jobs:
            print(f"unknown asset {n}", flush=True)
            continue
        prompt, kind = jobs[n]
        ok += int(generate(n, prompt, kind))
        time.sleep(1)
    print(f"done {ok}/{len(names)}", flush=True)
    return 0 if ok == len(names) else 1


if __name__ == "__main__":
    raise SystemExit(main())
