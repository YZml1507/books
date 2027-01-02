#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""R153 塔罗牌义文案自然化回归。

判据：
1. 40 数字小牌 + 16 宫廷牌覆写完整，78 张唯一。
2. 逆位不写成坏牌/人格判决：旧网感、残缺、羞辱式词不回潮。
3. 牌面首关键词与 voice 指引表双向覆盖；硬牌判据同步到新词。
4. 小牌释义不再用内部类目腔开头（花色/元素转成自然解释）。
"""
import os
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
from pathlib import Path
ROOT_PATH = Path(ROOT)
for _p in (ROOT, os.path.join(ROOT, "src")):
    if _p not in sys.path:
        sys.path.insert(0, _p)
try:
    sys.stdout.reconfigure(encoding="utf-8")
except Exception:
    pass


def main() -> int:
    from guji import tarot as T, voice as V

    failures: list[str] = []
    if len(T.DECK) != 78 or len({d[0] for d in T.DECK}) != 78:
        failures.append("78 张唯一性破坏")
    if len(T._RANK_OVERRIDE) != 40:
        failures.append(f"数字小牌覆写不是 40 张：{len(T._RANK_OVERRIDE)}")
    if len(T._COURT_OVERRIDE) != 16:
        failures.append(f"宫廷牌覆写不是 16 张：{len(T._COURT_OVERRIDE)}")

    banned = (
        "想太美", "走真的", "玻璃心", "先爱己", "不稀罕", "没人捧场",
        "情绪淹", "话说狠", "手头松", "火苗弱", "最坏的过了",
        "只有回升一条路", "下笨功夫", "施舍感", "各算各的",
        "耍滑反噬", "该卸货了", "家里别扭", "圈子别扭",
        "空落落", "露馅", "欺骗", "专制", "软弱", "伪善",
        "得意忘形", "无谓牺牲", "三分钟热度",
    )
    all_copy = []
    for name, up, rev, meaning in T.DECK:
        all_copy.append((name, up + " " + rev + " " + meaning))
    all_copy.append(("voice-guidance", "\n".join(V._TAROT_KW_GUIDANCE.values())))
    for owner, text in all_copy:
        for bad in banned:
            if bad in text:
                failures.append(f"{owner} 旧生硬词回潮：{bad}")

    # 逆位文案不能是宿命/羞辱式定论；抽检常见高风险牌必须带建设性出口。
    by_name = {d[0]: d for d in T.DECK}
    constructive = {
        "圣杯7": ("需要落地", "愿意试一试"),
        "宝剑10": ("回升", "空间"),
        "权杖10": ("卸下负担", "分担"),
        "圣杯5": ("仍拥有", "没失去"),
    }
    for name, needles in constructive.items():
        blob = " ".join(by_name[name][1:]).replace("'", "")
        for needle in needles:
            if needle not in blob:
                failures.append(f"{name} 缺少建设性出口 {needle}：{blob}")

    # 小牌释义前缀：类目/元素要翻成自然中文，不再裸吐内部维度。
    for name, _up, _rev, meaning in T.DECK:
        if any(name.startswith(s) and not name.endswith(("侍从", "骑士", "王后", "国王"))
               for s in ("权杖", "圣杯", "宝剑", "星币")):
            if "（火）" in meaning or "（水）" in meaning or "（风）" in meaning or "（土）" in meaning:
                failures.append(f"{name} 仍是内部类目前缀：{meaning[:24]}")
                break

    kw0s = set()
    for _n, up, rev, _m in T.DECK:
        kw0s.add(up.split("·")[0])
        kw0s.add(rev.split("·")[0])
    guide = set(V._TAROT_KW_GUIDANCE)
    if kw0s - guide or guide - kw0s:
        failures.append(
            f"voice指引双向覆盖漂移：missing={sorted(kw0s-guide)} extra={sorted(guide-kw0s)}")

    # 逐牌依据标签不再把「象征」叠两次。
    from guji import interpreter
    _probe_cards = [{"name": "权杖国王", "upright": True,
                     "upright_kw": by_name["权杖国王"][1],
                     "reversed_kw": by_name["权杖国王"][2],
                     "meaning": by_name["权杖国王"][3], "position": "未来"}]
    _sections = interpreter.interpret_tarot(_probe_cards, "感情")["sections"]
    _detail_blob = "\n".join(line for sec in _sections for line in sec["lines"])
    if "象征：象征" in _detail_blob or "牌意：" not in _detail_blob:
        failures.append(f"逐牌依据标签重复/未自然化：{_detail_blob}")

    # 前端方向镜像与后端硬牌判据同源；方向句不吃旧网感模板。
    app_src = (ROOT_PATH / "web" / "static" / "app.js").read_text(encoding="utf-8")
    _start = app_src.index("function _tarotDirectionLine")
    _end = app_src.index("function tarotQuestionHook", _start)
    mirror = app_src[_start:_end]
    for bad in ("都在使劲", "气色不错", "方向有点拧", "不动比乱动强",
                "试试水", "一把推到底", "顺位的牌"):
        if bad in mirror:
            failures.append(f"前端塔罗方向镜像个旧词回潮：{bad}")
    for needed in ("负担过重", "带伤坚持", "手头拮据"):
        if needed not in app_src:
            failures.append(f"前端硬牌镜像漏新词：{needed}")
    if "抽你自己的" in app_src:
        failures.append("塔罗/分享重放 CTA 仍有残缺句「抽你自己的」")

    voice_src = (ROOT_PATH / "src" / "guji" / "voice.py").read_text(encoding="utf-8")
    if "这事归「" in voice_src:
        failures.append("问题梳理仍用内部归线腔「这事归」")

    for needed in ("负担过重", "带伤坚持", "手头拮据"):
        if needed not in V._TAROT_HARD_UP:
            failures.append(f"硬牌判据漏新词：{needed}")
    for retired in ("扛太满", "带伤撑着", "手头紧"):
        if retired in V._TAROT_HARD_UP:
            failures.append(f"硬牌判据仍用旧词：{retired}")

    if failures:
        print("probe_round153_tarot_voice_naturalness FAIL:")
        for f in failures:
            print(" -", f)
        return 1
    print("probe_round153_tarot_voice_naturalness PASS: 塔罗牌义自然化/逆位出口/voice同步达标")
    return 0


if __name__ == "__main__":
    sys.exit(main())
