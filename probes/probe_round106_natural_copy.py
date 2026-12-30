"""R106 用户可见文案自然化回归。

用户实测「不是凭空造的」「随盘记录」「传统口径」这类句子 AI 感重。
本探针钉住三件事：
1. 起名/出生地/六爻的用户可见新话术仍在；
2. 旧机制解释腔不再出现在关键源码字符串里；
3. 真太阳时与六爻事实结构没有被文案改动吞掉（算法另有 R16/selftest）。
"""
from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
sys.path.insert(0, str(ROOT))

from web import services  # noqa: E402
from web.schemas import BaziRequest, LiuyaoRequest, QimingRequest  # noqa: E402

OLD_COPY = [
    "都从古籍里来，不是凭空造的",
    "选中候选地名后默认按真太阳时校正；未识别只随盘记录",
    "这是流派口径；结果会显示完整换算收据",
    "真太阳时是流派口径，不是唯一标准",
    "一键安装需要 https",
    "小满刚重启过脑子",
]


def main() -> None:
    idx = (ROOT / "web/static/index.html").read_text(encoding="utf-8")
    app = (ROOT / "web/static/app.js").read_text(encoding="utf-8")
    voice = (ROOT / "src/guji/voice.py").read_text(encoding="utf-8")
    for old in OLD_COPY:
        assert old not in idx + app + voice, f"旧机制解释腔残留：{old}"

    assert "填了出生地，会帮你细算时辰。" in idx
    assert "按出生地细算时辰" in idx
    assert "填了出生地，会帮你细算时辰。" in app
    assert "想继续的话，把重点再带我一下" in app
    assert "细看桃花坐标" in app
    assert "缘分更可能从哪来" in voice
    assert "什么时候容易有动静" in voice
    assert "这套判定里" not in voice and "在判定里" not in voice
    services_src = (ROOT / "web/services.py").read_text(encoding="utf-8")
    assert "两种看法都成立" in services_src and "干支年双口径" not in services_src
    assert "老规矩是晚 11 点" in services_src and "老路口径" not in services_src

    qm = services.qiming(QimingRequest(
        surname="林", year=2024, month=3, day=12, hour=10,
        gender="女", top_n=5, seed=7))
    qm_reply = "".join((qm.get("warm") or {}).get("reply") or [])
    assert "出处都放在下面了" in qm_reply, qm_reply[:240]
    assert "凭空" not in qm_reply, qm_reply[:240]

    ly = services.liuyao(LiuyaoRequest(
        method="time", year=2026, month=9, day=27, hour=10,
        question="今年考研能上岸吗", record=False))
    ly_reply = "".join((ly.get("warm") or {}).get("reply") or [])
    assert "卦面更像在说" in ly_reply, ly_reply[:240]
    assert "照传统口径" not in ly_reply, ly_reply[:240]

    req = BaziRequest(year=1990, month=5, day=15, hour=12, gender="女",
                      location="老家", solar_time_mode="true_solar")
    out = services.bazi(req)
    note = ((out.get("paipan") or {}).get("solar_time") or {}).get("note", "")
    assert "暂时认不出" in note and "直接排" in note, note
    assert "随盘记录" not in note and "校正" not in note, note

    print("probe_round106_natural_copy PASS qiming/solar/liuyao/static-copy")


if __name__ == "__main__":
    main()
