#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""R115 塔罗数字小牌花色语义回归。

判据：
1. 78 张牌仍唯一；40 张数字小牌全部走花色×rank 专用义。
2. 四张 4 不再共享「稳固·休整·基础」：权杖4=庆祝/团圆，宝剑4=休整/静养，
   星币4=守紧/控制。
3. 用户指出的高危错配（权杖2/7、圣杯3/10、宝剑2/5、星币2/4/6/7/10）
   命中传统核心义；重牌判据关键词不丢。
4. voice 指引表与牌面首关键词双向覆盖。
"""
import os
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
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
    names = [d[0] for d in T.DECK]
    if len(names) != 78 or len(set(names)) != 78:
        failures.append(f"78张唯一性破坏：len={len(names)} unique={len(set(names))}")
    if len(T._RANK_OVERRIDE) != 40:
        failures.append(f"数字小牌花色覆写不是40张：{len(T._RANK_OVERRIDE)}")

    by_name = {d[0]: d for d in T.DECK}
    fours = [by_name[x][1] for x in ("权杖4", "圣杯4", "宝剑4", "星币4")]
    if len(set(fours)) != 4:
        failures.append(f"四张4仍共享关键词：{fours}")

    expected = {
        "权杖2": ("筹划", "定方向"),
        "权杖4": ("庆祝", "团圆"),
        "权杖7": ("守立场", "迎战"),
        "圣杯3": ("相聚", "朋友支持"),
        "圣杯10": ("团圆", "情感充盈"),
        "宝剑2": ("两难", "僵持"),
        "宝剑4": ("休整", "静养"),
        "宝剑5": ("争胜", "胜利的代价"),
        "星币2": ("两头平衡", "周转"),
        "星币4": ("守紧", "控制"),
        "星币6": ("施与受", "互助"),
        "星币7": ("盘点", "等待收成"),
        "星币10": ("家业", "长久积累"),
    }
    for name, needles in expected.items():
        up = by_name[name][1]
        for needle in needles:
            if needle not in up:
                failures.append(f"{name} 正位缺少核心义 {needle}：{up}")

    hard = {
        "宝剑3": "心痛", "宝剑8": "受困", "宝剑9": "忧惧",
        "宝剑10": "谷底", "权杖9": "带伤坚持", "权杖10": "负担过重",
    }
    for name, needle in hard.items():
        if needle not in by_name[name][1]:
            failures.append(f"重牌判据关键词丢失 {name}/{needle}：{by_name[name][1]}")

    banned = {
        "权杖4": "稳固·休整·基础",
        "宝剑4": "稳固·休整·基础",
        "星币4": "稳固·休整·基础",
        "宝剑2": "联合·权衡·双向",
        "星币2": "联合·权衡·双向",
        "圣杯10": "顶点·完成·满载",
    }
    for name, phrase in banned.items():
        if by_name[name][1] == phrase:
            failures.append(f"{name} 仍是共享错配词：{phrase}")

    kw0s = set()
    for _n, up, rev, _m in T.DECK:
        kw0s.add(up.split("·")[0])
        kw0s.add(rev.split("·")[0])
    guide = set(V._TAROT_KW_GUIDANCE)
    if kw0s - guide or guide - kw0s:
        failures.append(f"voice指引双向覆盖漂移：missing={sorted(kw0s-guide)} extra={sorted(guide-kw0s)}")

    if failures:
        print("probe_round115_tarot_semantics FAIL:")
        for f in failures:
            print(" -", f)
        return 1
    print("probe_round115_tarot_semantics PASS: 40数字小牌花色义/四4分化/重牌判据/voice覆盖达标")
    return 0


if __name__ == "__main__":
    sys.exit(main())
