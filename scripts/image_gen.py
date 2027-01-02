"""books 项目生图工具 — 双轨共用

后端（并行双路，fallback 链）：
  1. agnes-image-2.1-flash  (https://apihub.agnes-ai.com/v1/images/generations)
     - 项目内推荐: 调性匹配小红书玄学审美，质量 7.5/10
     - 优点: 质量高、已有 key、出图稳定
  2. Pollinations.ai        (https://image.pollinations.ai/prompt/{prompt})
     - 项目原有: 免费快速无 key
     - 适用: 草图/占位图/大批量生成

使用:
  python scripts/image_gen.py "一个粉色水彩少女捧书" --backend agnes --out /tmp/test.png
  python scripts/image_gen.py "..." --backend pollinations --out /tmp/test.png
  python scripts/image_gen.py "..." --backend auto --size 1024x1024

密钥:
  - 环境变量 AGNES_API_KEY（首选）
  - 或 AGNES_KEY_FILE 指向的文本文件（内含「apikey: xxx」一行）
  - R230n（R26-P3）：此前钉死作者本机路径 C:/Users/Lenovo/... 入库——
    改环境变量驱动，路径不进代码。
"""
import os, sys, json, time, argparse, re, urllib.request, urllib.parse, urllib.error
from pathlib import Path

KEY_FILE = Path(os.environ.get("AGNES_KEY_FILE", "")) if os.environ.get("AGNES_KEY_FILE") else None
POLLINATIONS_BASE = "https://image.pollinations.ai/prompt/"
def agnes_base() -> str:
    # 调用时读取：离线批量脚本常在同进程内按任务切换中文站/国际站，
    # import 时固化会让后设置的 AGNES_BASE_URL 静默失效。
    return os.environ.get("AGNES_BASE_URL", "https://apihub.agnes-ai.com/v1").rstrip("/")

def load_agnes_key() -> str:
    env = os.environ.get("AGNES_API_KEY")
    if env:
        return env.strip()
    if KEY_FILE is None or not KEY_FILE.exists():
        raise RuntimeError("未配置密钥：设 AGNES_API_KEY 或 AGNES_KEY_FILE=<密钥文件路径>")
    text = KEY_FILE.read_text(encoding="utf-8")
    m = re.search(r"apikey[：:]\s*(\S+)", text)
    if not m:
        raise RuntimeError(f"密钥文件解析失败: {KEY_FILE}")
    return m.group(1).strip()


def gen_agnes(prompt: str, out: str, model: str = "agnes-image-2.1-flash",
              size: str = "1024x1024", ratio: str | None = None,
              images: list[str] | None = None,
              response_format: str | None = None) -> dict:
    """agnes-image 生图（OpenAI 兼容接口，返回 url，下载到 out）。

    R116：中文站 2.5 文档推荐 size 档位 + ratio；图生图/多图参考走
    image 数组。两者都保持可选，旧调用行为不变。
    R118：部分服务器能连生成端点但连不上临时图片 URL 域；此时用
    response_format="b64_json" 让结果随 API 响应返回。
    """
    key = load_agnes_key()
    data = {
        "model": model,
        "prompt": prompt,
        "n": 1,
        "size": size,
    }
    if ratio:
        data["ratio"] = ratio
    if images:
        data["image"] = images
    if response_format == "b64_json":
        data["return_base64"] = True
        data["extra_body"] = {"response_format": "b64_json"}
    payload = json.dumps(data).encode("utf-8")
    req = urllib.request.Request(
        f"{agnes_base()}/images/generations",
        data=payload,
        headers={"Authorization": f"Bearer {key}", "Content-Type": "application/json"},
        method="POST",
    )
    t0 = time.time()
    with urllib.request.urlopen(req, timeout=120) as resp:
        body = json.loads(resp.read().decode("utf-8"))
    item = body["data"][0]
    b64 = item.get("b64_json") or item.get("base64")
    if b64:
        import base64 as _b64
        Path(out).write_bytes(_b64.b64decode(b64))
        return {"ok": True, "out": out, "model": model,
                "elapsed": round(time.time() - t0, 1), "bytes": Path(out).stat().st_size}
    url = item.get("url")
    if not url:
        return {"ok": False, "error": "no url in response", "raw": body}
    urllib.request.urlretrieve(url, out)
    return {"ok": True, "url": url, "out": out, "model": model, "elapsed": round(time.time() - t0, 1)}


def gen_pollinations(prompt: str, out: str, width: int = 1024, height: int = 1024) -> dict:
    """Pollinations.ai 生图（无 key，URL 直出；带 UA 避免 403）"""
    encoded = urllib.parse.quote(prompt)
    url = f"{POLLINATIONS_BASE}{encoded}?width={width}&height={height}&nologo=true&seed=42"
    req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0 (books-image-gen)"})
    t0 = time.time()
    with urllib.request.urlopen(req, timeout=120) as resp:
        data = resp.read()
    Path(out).write_bytes(data)
    return {"ok": True, "url": url, "out": out, "model": "pollinations", "elapsed": round(time.time() - t0, 1), "bytes": len(data)}


def gen_auto(prompt: str, out: str, size: str = "1024x1024") -> dict:
    """自动 fallback: 先 agnes 失败再 pollinations"""
    try:
        r = gen_agnes(prompt, out, size=size)
        if r["ok"]:
            return r
        print(f"[auto] agnes 失败: {r.get('error')}, fallback pollinations")
    except Exception as e:
        print(f"[auto] agnes 异常: {e}, fallback pollinations")
    return gen_pollinations(prompt, out)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("prompt")
    ap.add_argument("--backend", choices=["agnes", "pollinations", "auto"], default="auto")
    ap.add_argument("--out", required=True)
    ap.add_argument("--size", default="1024x1024")
    ap.add_argument("--ratio", default=None)
    ap.add_argument("--model", default="agnes-image-2.1-flash")
    args = ap.parse_args()

    Path(args.out).parent.mkdir(parents=True, exist_ok=True)
    if args.backend == "agnes":
        r = gen_agnes(args.prompt, args.out, model=args.model, size=args.size,
                      ratio=args.ratio)
    elif args.backend == "pollinations":
        r = gen_pollinations(args.prompt, args.out)
    else:
        r = gen_auto(args.prompt, args.out, size=args.size)
    print(json.dumps(r, ensure_ascii=False, indent=2))
    sys.exit(0 if r.get("ok") else 1)


if __name__ == "__main__":
    main()
