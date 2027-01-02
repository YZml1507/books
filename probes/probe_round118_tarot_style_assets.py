#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""R118 塔罗风格回归资产回归：15 张高置信错配牌必须保持本轮定稿文件。

语义正确性由人工视觉筛选负责；本探针防止后续误回滚/误覆盖/尺寸破坏，
并防止不同牌面被误复制成同一文件。
"""
import hashlib
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
TAROT = ROOT / "web" / "static" / "tarot"

EXPECTED = {
    "minor-coin-03.jpg": "b97ce82bf3cdffbafabb21a45ab81bd9192b71f3750120891f3f4a85900a090d",
    "minor-coin-04.jpg": "206df99df6bbeb95217dc6d39929f39fd93d6d8044b1f1da028a364cd7254953",
    "minor-coin-08.jpg": "7f8f4391fb33db5a319437eda33e53273eadf88a5a60a73513c2831cd25dc3f5",
    "minor-cup-03.jpg": "af9a8b462313537fd43e10f3e26e79a4667eb6f3db13ab923e05534bb0d713f5",
    "minor-cup-05.jpg": "862d22cb7fd1fdfaa031c2c7bbab3eed1807a76486d66beec33d7e76413bd8b3",
    "minor-sword-03.jpg": "258c27ed0d0c4676773cd7b4b6c266f81a60bc121a8efbaadd674ae55e1d8478",
    "minor-sword-05.jpg": "b91190a6c68cb93f72f36e52740a74d43010d9fcfa70208c8e217b6a97cb134a",
    "minor-sword-06.jpg": "e1381fda672ac526864c17e00eb02ce7ba280c67ea03752c52716e3c19d50d7a",
    "minor-sword-08.jpg": "ac019b500f00cfb8756ac1acbbbcebbef1a7a80e5f51e51713aaff0b0d3b9d42",
    "minor-sword-10.jpg": "6cc925634a1818c286dde1a91c6cc5214c121aacf50975badf81421e7a78cb17",
    "minor-wand-04.jpg": "b36cf70d0cde32a49c1b20a166a5693febb496abcd2f8a8a538eaf9ced426054",
    "minor-wand-05.jpg": "52fea45e82d14c812c94cfd3358475f99b1684ff66f0eff1d2bd596b6c2b8128",
    "minor-wand-06.jpg": "eacd79fb05bc907e1a54c9456cd7a3a2c17e4eb8cd66a428fe35e394fbc91c09",
    "minor-wand-09.jpg": "9b543ba1db2e78e0cad629f1a0163c8142c03e4f8c07f9edfb5c0187aab52d5d",
    "minor-wand-10.jpg": "4bbbcaca694bf7c3f46a0936d9afe279e62e8e3351aeefbd7a3b4ac3f5e5d1ef",
}


def sha256(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        for chunk in iter(lambda: f.read(65536), b""):
            h.update(chunk)
    return h.hexdigest()


def jpeg_size(path: Path) -> tuple[str | None, tuple[int, int] | None]:
    """无 Pillow 依赖的 JPEG 尺寸读取；非 JPEG 返回 (None, None)。"""
    data = path.read_bytes()
    if not data.startswith(b"\xff\xd8"):
        return None, None
    pos = 2
    while pos + 8 < len(data):
        if data[pos] != 0xFF:
            pos += 1
            continue
        marker = data[pos + 1]
        pos += 2
        if marker in (0xD8, 0xD9) or 0xD0 <= marker <= 0xD7:
            continue
        length = int.from_bytes(data[pos:pos + 2], "big")
        if length < 2 or pos + length > len(data):
            break
        if marker in (0xC0, 0xC1, 0xC2, 0xC3, 0xC5, 0xC6, 0xC7,
                      0xC9, 0xCA, 0xCB, 0xCD, 0xCE, 0xCF):
            height = int.from_bytes(data[pos + 3:pos + 5], "big")
            width = int.from_bytes(data[pos + 5:pos + 7], "big")
            return "JPEG", (width, height)
        pos += length
    return "JPEG", None


def main() -> int:
    failures: list[str] = []
    app = (ROOT / "web" / "static" / "app.js").read_text(encoding="utf-8")
    if "var _TAROT_IMG_V = 'r118';" not in app:
        failures.append("app.js tarot image cache version is not r118")
    seen: dict[str, str] = {}
    for name, want in EXPECTED.items():
        path = TAROT / name
        if not path.exists():
            failures.append(f"{name} missing")
            continue
        got = sha256(path)
        if got != want:
            failures.append(f"{name} sha256 drift: {got[:12]} != {want[:12]}")
        if got in seen:
            failures.append(f"{name} duplicate bytes with {seen[got]}")
        seen[got] = name
        fmt, dims = jpeg_size(path)
        if dims != (380, 677) or fmt != "JPEG":
            failures.append(f"{name} bad format/size: {fmt} {dims}")
        size = path.stat().st_size
        if not (20_000 <= size <= 90_000):
            failures.append(f"{name} suspicious byte size: {size}")
    if failures:
        print("probe_round118_tarot_style_assets FAIL:")
        for x in failures:
            print(" -", x)
        return 1
    print("probe_round118_tarot_style_assets PASS: 15 R118 style-regression tarot assets pinned at 380×677 JPEG")
    return 0


if __name__ == "__main__":
    sys.exit(main())
