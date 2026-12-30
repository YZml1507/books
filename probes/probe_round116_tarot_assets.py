#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""R116 塔罗重绘资产回归：15 张高置信错配牌必须保持本轮定稿文件。

语义正确性由人工视觉筛选负责；本探针防止后续误回滚/误覆盖/尺寸破坏，
并防止不同牌面被误复制成同一文件。
"""
import hashlib
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
TAROT = ROOT / "web" / "static" / "tarot"

EXPECTED = {
    "minor-coin-03.jpg": "f2f0817767ad8445cbdee0f7f176649860042e0603e4683c589c4c84c724f49b",
    "minor-coin-04.jpg": "9f00f74e6002b26109bc3bf6d7bd32f22930dc42af89341c3c34c07ae5761b9a",
    "minor-coin-08.jpg": "ab04eabe90bc1bfec06b9de6b752e9e31dd686419f5ddccfc14e212c47894290",
    "minor-cup-03.jpg": "ac6d1d78f071f6284c43ee0ef5210e55ae125c7395b8f86c4ce0cdbde0a0e334",
    "minor-cup-05.jpg": "39a1b8b43ab1c8c139927945974a6b8cf486013a7041195e36d0808e9bd8eac6",
    "minor-sword-03.jpg": "4c054319a5c8718372f3df69ed9aec8a5363192c069ddab6eb1c09f52012c04e",
    "minor-sword-05.jpg": "423b7099cb5514bedb3d083d1232dba17eae32365c297ac1a8918baccfc62a11",
    "minor-sword-06.jpg": "58b935d9ac92b9b7c4db21e392b30ffecbfa77d246da2921081f7b61c6e2493b",
    "minor-sword-08.jpg": "d47f87f6147e103c98d5eede06c1f4ce80f0fee45e4b0cd667db308b61e57678",
    "minor-sword-10.jpg": "c8f892b3c65732f3d0e0b3d2313d94e9e4701fd30a9debcd819829f5cbcdbb08",
    "minor-wand-04.jpg": "cb86f42ce18d58a66659a49bad88b3febd285898e5e96f5e21ea05cca7869ac7",
    "minor-wand-05.jpg": "db80a81b3f3f44e96b70987870eab748e7abdaabdd63caa12041b6fcb08fd135",
    "minor-wand-06.jpg": "5595bfc28e6260ca6ded35af7912f37ef9468cc591760497c73500264685bd54",
    "minor-wand-09.jpg": "7059009a49e99bcb7ce96843de0ef87ab2b759b196d7eaf294546e7c12eb22f3",
    "minor-wand-10.jpg": "e7e9b97ec4f41ef3141d720b832739f7c547dac4a27d1942cf6bbe1c71d0b6d8",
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
        print("probe_round116_tarot_assets FAIL:")
        for x in failures:
            print(" -", x)
        return 1
    print("probe_round116_tarot_assets PASS: 15 regenerated tarot assets pinned at 380×677 JPEG")
    return 0


if __name__ == "__main__":
    sys.exit(main())
