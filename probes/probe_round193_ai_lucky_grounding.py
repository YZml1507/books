#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""R193 八字 AI 幸运点缀接地回归。

判据：
1. facts_bazi 把 warm.reply 里确定性的「今天适合/今天的日子碰到」喂给模型。
2. 提示词明确幸运色/幸运数字只是趣味点缀，不得写成化解/观察/因果。
3. 生产病稿（把幸运色/数字写成观察信号）必须拦截，重试带“趣味点缀/今日可做”
   的具体纠偏；持续命中则隐藏。
4. 单纯陈述幸运色/数字不误伤；R192 的90字闸不回退。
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

from guji import llm_polish as L  # noqa: E402

FAILS = []


def check(name, cond, detail=""):
    if cond:
        print("[PASS]", name, detail)
    else:
        print("[FAIL]", name, detail)
        FAILS.append(name)


def bazi_facts():
    paipan = {"render": "庚午年 辛巳月 庚辰日 辛巳时　日主：庚　大运：逆"}
    warm = {
        "one_liner": "决断底子很足，过头反而累",
        "energy_card": {
            "element": "金", "element_note": "干脆、有边界，取舍清楚",
            "lucky_colors": ["黑", "蓝"], "lucky_numbers": [1, 6]},
        "reply": [
            "你的日主（出生那天的天干，也就是你的本命五行）是庚（金），干脆、有边界，取舍清楚。",
            "你自带「决断」的底色：取舍和边界感比较强。",
            "今天适合聚一聚、分摊开销，或清理闲置。盘里对应的是「分享力」（劫财）：人情往来多，钱和精力容易一起流动；涉及钱先讲清楚，别只靠口头。",
            "今天的日子碰到你的时支申（六合），容易有人配合，事情更顺。",
            "今年（2027）立春前仍属丙午年，丙对你的日主庚来说，是「七杀」（压力位）：外部要求和期限感强，事情容易被推着走，看的是这一年的主线，不用逐日对照。",
        ],
        "details": []}
    return L.facts_bazi(paipan, warm, None, gender="女", hour_known=True)


BAD = ("今年立春前丙火七杀带来明显的期限压力，容易让你觉得被推着走。"
       "留意黑色或数字1、6出现的场景，作为缓解紧绷感的观察信号。")
GOOD = "丙火七杀带来期限压力。涉及钱先讲清楚，别只靠口头。"


def main():
    facts = bazi_facts()
    joined = "\n".join(facts)
    check("facts.action_lines",
          "今日可做：今天适合聚一聚" in joined and
          "涉及钱先讲清楚" in joined and
          "今日互动：今天的日子碰到你的时支申" in joined,
          joined)
    check("prompt.lucky_not_causal",
          "幸运色/幸运数字只是趣味点缀" in L._SYSTEM and
          "不得写成化解方法" in L._SYSTEM and
          "观察信号或现实因果" in L._SYSTEM)
    check("helper.catches_prod_bad", L._has_lucky_advice(BAD, facts))
    check("helper.plain_lucky_safe",
          not L._has_lucky_advice("幸运色是黑，幸运数字是1和6。", facts))

    cfg = dict(L._DEFAULTS, api_key="probe")
    calls = []

    def bad_then_good(payload, headers, url, timeout):
        calls.append([m.get("content", "") for m in payload["messages"]])
        return {"choices": [{"message": {"content": BAD if len(calls) == 1 else GOOD}}]}

    out = L.polish(facts, None, cfg, _transport=bad_then_good, _attempts=2)
    hint = calls[-1][-1] if len(calls) > 1 else ""
    check("bad.retried_with_grounding_hint",
          out == GOOD and len(calls) == 2 and
          "幸运色/幸运数字" in hint and "趣味点缀" in hint and
          "今日可做" in hint and "不要编化解方法" in hint,
          repr((out, len(calls), hint)))

    always = []

    def always_bad(payload, headers, url, timeout):
        always.append(1)
        return {"choices": [{"message": {"content": BAD}}]}

    hidden = L.polish(facts, None, cfg, _transport=always_bad, _attempts=1)
    check("bad.persistent_hidden", hidden is None and len(always) == 1,
          repr(hidden))

    check("r192.length_gate_kept",
          L._MAX_POLISH_CHARS == 90 and "最多两句中文" in L._SYSTEM)

    if FAILS:
        print("probe_round193_ai_lucky_grounding FAIL:", FAILS)
        return 1
    print("probe_round193_ai_lucky_grounding PASS: 幸运点缀不被编成化解信号，行动句进facts")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
