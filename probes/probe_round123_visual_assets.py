#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""R123 首页陪伴/开运插画资产回归。

视觉风格由人工对照筛选负责；本探针防止后续误回滚、误覆盖、尺寸破坏、
同名缓存不刷新，以及bear-scene 脱出版本化 URL helper。
"""
import datetime as dt
import hashlib
import http.client
import os
import subprocess
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
for _p in (str(ROOT), str(ROOT / "src")):
    if _p not in sys.path:
        sys.path.insert(0, _p)

from probes.probe_round27_chat_hierarchy import free_port, rich_seed  # noqa: E402
WAP = ROOT / "web" / "static" / "wallpapers"
CREAM = ROOT / "web" / "static" / "cream"

WAP_EXPECTED = {
    "wap-09.jpg": "ed3f68c8eb4874c88684c473bc6e795868cf8f04c044c2a38ccf6612b1f55cd0",
    "wap-16.jpg": "330212b3197fed2aefcc07e51e305839a0c24e5c052d1456daf167dcf45c5382",
    "wap-22.jpg": "1b45dc4ec65786a4d819428e9d79c7d21a8aa0ee18baa9ed8637cad9d474aeed",
    "wap-30.jpg": "a2cc655d27a5390d3a44ed6932c36ebe8f860eeeefccf586c0721aaa4bdd3f38",
    "wap-31.jpg": "f868685b09692eba342256d63e31f1d1fc13ff4859c4557bfb602ce2a0f420ce",
    "wap-32.jpg": "63e0de533f299ecc9a7d689c25ffbd71dead949d843320a84027bc7e488e4dfc",
    "wap-33.jpg": "b3584ecad63025986c7683ce03b4a333a1c025a55f819defb9ea3de5b35d04f3",
    "wap-34.jpg": "75189ae70429cad2649ce4975edd3f81279396c757e599d79d63319bc4b2ecff",
    "wap-35.jpg": "e77c09766f32f5432d8b4457500aba150bbdc2b3bf7082a59beb8f01d1619550",
    "wap-36.jpg": "a51ffca776437684a5339afbefd170491175c9dc5c31b55a9a80fae6d816c9ef",
    "wap-38.jpg": "0bcc8e1a070a5cf79234dc21b57f5d76dd40a18d1485bd488dd3ecd7024b0b07",
    "wap-39.jpg": "83844b42c4a66f0bb40ec9db932b093386e38eed33cbfb0b40624cf212cfdfa0",
}

SCENE_EXPECTED = {
    "bear-scene-good.jpg": "27fd0305f8d8cc870f8d6ea95753263c774396dd68e28a0a8b3636f62ad61c43",
    "bear-scene-sml.jpg": "1170f3eb6c48b91e1fe32697bafb3396dc4d4cb729212b2dd8b66b0714eb8f4d",
    "bear-scene-mid.jpg": "bf82a172c7aaef59eb53d595ebfe3cd862236358eb85d92cb02eea299bb3b9ca",
    "bear-scene-bad.jpg": "8f1e2cf049dfe7296d5139e0fbac5681bb67d1c63895f46bd8931cee6921d512",
    "bear-scene-cozy.jpg": "4ce193542d63ce26f135c1b94724a9cfa6bb5ba6a308a9fa9fc616acc037d24c",
    "bear-scene-lantern.jpg": "b650185d44c3bf9b690f5e16d5ac40238913676e78b2507655dff4e194bbc946",
}


def sha256(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        for chunk in iter(lambda: f.read(65536), b""):
            h.update(chunk)
    return h.hexdigest()


def jpeg_size(path: Path) -> tuple[str | None, tuple[int, int] | None]:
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


def check_family(base: Path, expected: dict[str, str], dims: tuple[int, int],
                 min_bytes: int, max_bytes: int, failures: list[str]) -> None:
    seen: dict[str, str] = {}
    for name, want in expected.items():
        path = base / name
        if not path.exists():
            failures.append(f"{name} missing")
            continue
        got = sha256(path)
        if got != want:
            failures.append(f"{name} sha256 drift: {got[:12]} != {want[:12]}")
        if got in seen:
            failures.append(f"{name} duplicate bytes with {seen[got]}")
        seen[got] = name
        fmt, got_dims = jpeg_size(path)
        if fmt != "JPEG" or got_dims != dims:
            failures.append(f"{name} bad format/size: {fmt} {got_dims}")
        size = path.stat().st_size
        if not (min_bytes <= size <= max_bytes):
            failures.append(f"{name} suspicious byte size: {size}")


def main() -> int:
    failures: list[str] = []
    app = (ROOT / "web" / "static" / "app.js").read_text(encoding="utf-8")
    if "var _WAP_IMG_V = 'r135';" not in app:
        failures.append("wallpaper cache version is not r135")
    if "var _BEAR_SCENE_V = 'r123';" not in app:
        failures.append("bear scene cache version is not r123")
    if "_bearSceneUrl(_lvImg)" not in app:
        failures.append("daily level image does not use versioned bearSceneUrl")
    if app.count("/static/cream/bear-scene-") != 1:
        failures.append("bear-scene URL appears outside the versioned helper")
    for marker in ("{ k: '晴山坡', url: _bearSceneUrl('good') }",
                   "{ k: '灰窗台', url: _bearSceneUrl('mid') }",
                   "{ k: '暖茶窗', url: _bearSceneUrl('sml') }"):
        if marker not in app:
            failures.append("mood jar scene label drift: " + marker)
    check_family(WAP, WAP_EXPECTED, (720, 1280), 25_000, 180_000, failures)
    check_family(CREAM, SCENE_EXPECTED, (960, 720), 25_000, 180_000, failures)
    if failures:
        print("probe_round123_visual_assets FAIL:")
        for x in failures:
            print(" -", x)
        return 1

    try:
        from playwright.sync_api import sync_playwright
    except ImportError:
        print("probe_round123_visual_assets SKIP-ENV: playwright 未安装")
        return 2
    app_port = next((x for x in range(8785, 8815) if free_port(x)), None)
    if app_port is None:
        print("probe_round123_visual_assets SKIP-ENV: 无空闲端口")
        return 2
    env = dict(os.environ)
    env["PYTHONPATH"] = os.pathsep.join([str(ROOT), str(ROOT / "src")])
    env["PYTHONIOENCODING"] = "utf-8"
    env["BOOKS_LLM_DISABLE"] = "1"
    srv = subprocess.Popen(
        [sys.executable, "-m", "uvicorn", "web.app:app",
         "--host", "127.0.0.1", "--port", str(app_port),
         "--log-level", "warning"],
        cwd=ROOT, env=env, stdout=subprocess.DEVNULL,
        stderr=subprocess.STDOUT)
    try:
        deadline = time.time() + 60
        while time.time() < deadline:
            try:
                c = http.client.HTTPConnection("127.0.0.1", app_port, timeout=3)
                c.request("GET", "/api/health")
                if c.getresponse().status == 200:
                    break
            except Exception:
                time.sleep(0.4)
        else:
            print("probe_round123_visual_assets SKIP-ENV: 服务未就绪")
            return 2
        base = f"http://127.0.0.1:{app_port}"
        today = dt.date.today().isoformat()
        with sync_playwright() as pw:
            browser = pw.chromium.launch()
            ctx = browser.new_context(viewport={"width": 390, "height": 844})
            ctx.add_init_script(
                rich_seed(with_event=False) + "\n" +
                "localStorage.setItem('dailyRevealed:" + today + "','1');")
            page = ctx.new_page()
            errors: list[str] = []
            page.on("pageerror", lambda e: errors.append(str(e)))
            page.goto(base, wait_until="domcontentloaded")
            page.wait_for_selector("#wapBannerImg[src]", state="attached", timeout=10000)
            page.wait_for_selector(".daily-level img", state="attached", timeout=10000)
            page.wait_for_timeout(500)
            visual = page.evaluate("""() => {
              const w=document.querySelector('#wapBannerImg');
              const d=document.querySelector('.daily-level img');
              return {
                wapSrc:w?w.getAttribute('src'):'',
                wapOk:w?(w.complete&&w.naturalWidth>0):false,
                dailySrc:d?d.getAttribute('src'):'',
                dailyOk:d?(d.complete&&d.naturalWidth>0):false,
                errors:[]
              };
            }""")
            browser.close()
        if errors:
            failures.append("browser page errors: " + ";".join(errors))
        if "/static/wallpapers/wap-" not in visual["wapSrc"] or "?v=r135" not in visual["wapSrc"]:
            failures.append("wallpaper URL missing r135 version: " + visual["wapSrc"])
        if not visual["wapOk"]:
            failures.append("wallpaper image did not decode: " + visual["wapSrc"])
        if "/static/cream/bear-scene-" not in visual["dailySrc"] or "?v=r123" not in visual["dailySrc"]:
            failures.append("daily bear scene URL missing r123 version: " + visual["dailySrc"])
        if not visual["dailyOk"]:
            failures.append("daily bear scene image did not decode: " + visual["dailySrc"])
    finally:
        srv.terminate()
        try:
            srv.wait(timeout=5)
        except subprocess.TimeoutExpired:
            srv.kill()
    if failures:
        print("probe_round123_visual_assets FAIL:")
        for x in failures:
            print(" -", x)
        return 1
    print("probe_round123_visual_assets PASS: 12 wallpapers + 6 companion scenes pinned, browser wallpaper r135/scene r123 decode")
    return 0


if __name__ == "__main__":
    sys.exit(main())
