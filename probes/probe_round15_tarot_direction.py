"""probe_round15_tarot_direction.py — 第十五轮塔罗同页方向一致性闸。

真浏览器读取本地应用：seed 1–40 的 hook、串牌深读、后端 warm 与
cross_ref.tarot_direction 必须同向；不允许同页「顺/往前走」与「逆/别推进」互搏。

退出码：0 全绿；1 有回归；2 环境不可用。
"""
from __future__ import annotations

import os
import re
import socket
import subprocess
import sys
import time

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def free_port() -> int | None:
    for port in range(8580, 8605):
        with socket.socket() as s:
            if s.connect_ex(("127.0.0.1", port)) != 0:
                return port
    return None


def cls(text: str) -> str:
    t = re.sub(r"<[^>]+>|\*", "", text or "")
    if any(x in t for x in ("分量重", "照顾好自己", "卸一卸", "都在使劲", "担子偏重", "慢一点")):
        return "care"
    if any(x in t for x in ("顺逆各半", "有顺有逆", "还没定调", "不动比乱动强", "先别急着变", "保持现状")):
        return "mixed"
    if any(x in t for x in ("别扭", "踩刹车", "别急着推进", "先别急", "以看为主", "按住别推", "稳一稳", "方向有点拧", "方向还不太顺")):
        return "hold"
    if any(x in t for x in ("整体是顺", "往前走", "往前试", "迈半步", "气色不错", "走势比较顺", "占上风", "亮")):
        return "forward"
    return "unclear"


def main() -> int:
    try:
        from playwright.sync_api import sync_playwright
    except ImportError:
        print("probe_round15_tarot_direction SKIP-ENV: playwright 未安装")
        return 2
    port = free_port()
    if port is None:
        print("probe_round15_tarot_direction SKIP-ENV: 无空闲端口")
        return 2
    env = dict(os.environ)
    env["PYTHONPATH"] = os.pathsep.join([ROOT, os.path.join(ROOT, "src")])
    env["BOOKS_LLM_DISABLE"] = "1"
    env["BOOKS_PAIPAN_HISTORY_DISABLE"] = "1"
    proc = subprocess.Popen(
        [sys.executable, "-m", "uvicorn", "web.app:app",
         "--host", "127.0.0.1", "--port", str(port)],
        cwd=ROOT, env=env, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    failures: list[str] = []
    try:
        base = f"http://127.0.0.1:{port}"
        deadline = time.time() + 15
        while time.time() < deadline:
            try:
                import urllib.request
                if urllib.request.urlopen(base + "/api/health", timeout=1).status == 200:
                    break
            except Exception:
                time.sleep(0.2)
        else:
            print("probe_round15_tarot_direction SKIP-ENV: 本地服务未起来")
            return 2

        with sync_playwright() as p:
            browser = p.chromium.launch(headless=True)
            page = browser.new_page(viewport={"width": 390, "height": 844})
            page.goto(base, wait_until="domcontentloaded")
            page.wait_for_timeout(800)
            rows: list[tuple[int, str, str, str, str, str]] = []
            for seed in range(1, 41):
                d = page.evaluate(
                    """async seed => {
                      const r = await fetch('/api/tarot', {
                        method:'POST', headers:{'Content-Type':'application/json'},
                        body: JSON.stringify({seed, n:3, question:'最近工作顺不顺'})});
                      const j = await r.json();
                      return {
                        draws: j.draws, question: j.question,
                        warm: (j.warm && j.warm.reply) || [],
                        cross: (j.cross_ref && j.cross_ref.tarot_direction) || '',
                        hook: tarotQuestionHook(j.question, j.draws),
                        deep: tarotDeepRead(j.draws, j.question),
                        dir: tarotDirection(j.draws)};
                    }""", seed)
                hook = cls(d["hook"])
                deep = cls(d["deep"])
                warm = cls(d["warm"][-1] if d["warm"] else "")
                expected = d["dir"]
                cross = d["cross"]
                semantic = "care" if expected in ("care", "hard") else expected
                row = (seed, expected, hook, deep, warm, cross)
                rows.append(row)
                if hook != semantic:
                    failures.append(f"seed{seed} hook {hook} != {semantic}: {row}")
                if deep != semantic:
                    failures.append(f"seed{seed} deep {deep} != {semantic}: {row}")
                if warm != semantic:
                    failures.append(f"seed{seed} warm {warm} != {semantic}: {row}")
                if cross != expected:
                    failures.append(f"seed{seed} cross {cross} != {expected}: {row}")
            print("方向分布:", {x: sum(1 for r in rows if r[1] == x)
                              for x in sorted({r[1] for r in rows})})
            browser.close()
    finally:
        proc.terminate()
        try:
            proc.wait(timeout=5)
        except subprocess.TimeoutExpired:
            proc.kill()

    if failures:
        print("\nprobe_round15_tarot_direction FAIL")
        for item in failures[:20]:
            print(" -", item)
        return 1
    print("probe_round15_tarot_direction PASS")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
