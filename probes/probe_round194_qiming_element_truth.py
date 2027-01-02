#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""R194 起名 AI 用字五行实体属性回归。

判据：
1. facts_qiming 给前三个候选补机器可解析的 `字=五行`。
2. 提示词禁止模型自行判断 facts 未给的用字五行。
3. 生产错稿「悠=土被说成带木意」必须拦截，重试带具体纠偏；持续犯则隐藏。
4. 正确复述 `悠=土`、双字 `章=土/丹=火` 不误伤；R192/R193 闸门不回退。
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


def qiming_facts():
    q = {
        "surname": "林",
        "bazi": {"render": "乙酉年 壬午月 辛酉日 癸巳时　日主：辛"},
        "five_elements": {"counts": {"木": 1.0, "火": 1.3, "土": 0.4, "金": 3.3, "水": 2.0},
                          "missing": [], "weak": ["土", "木"]},
        "full_names": [
            {"full_name": "林悠", "given": "悠", "elements": ["土"],
             "origin": "诗经·王风·黍离", "story": "悠悠苍天，思之绵远"},
            {"full_name": "林章丹", "given": "章丹", "elements": ["土", "火"],
             "origin": "周易·坤卦 + 过零丁洋", "story": "含章可贞，丹心照汗青"},
            {"full_name": "林华", "given": "华", "elements": ["木"],
             "origin": "诗经·周南·桃夭", "story": "灼灼其华"}]}
    warm = {"reply": [
        "给林家小姑娘挑了 20 个名字，出处都放在下面了。",
        "五行俱全，土、木这两行偏弱；候选都带有土或木属性的字。",
        "定之前把候选名连上姓，像平时喊孩子那样顺口念几遍。"]}
    return L.facts_qiming(q, gender="女", warm=warm)


BAD = ("辛金日主生于午月，金气虽强却略显清冷，林悠的悠字带着木意，"
       "正好给这份锐利添几分舒展。")
GOOD = "辛金日主生于午月，林悠的悠字带着土意，正好接住偏弱的一行。"


def main():
    facts = qiming_facts()
    joined = "\n".join(facts)
    check("facts.char_elements",
          "「林悠」用字五行：悠=土" in joined and
          "「林章丹」用字五行：章=土；丹=火" in joined and
          "「林华」用字五行：华=木" in joined,
          joined)
    check("prompt.no_guessing_elements",
          "用字五行只能照事实里的「字=五行」" in L._SYSTEM and
          "事实没给就不能自己判断" in L._SYSTEM)
    check("helper.catches_wrong_element", L._has_qiming_element_conflict(BAD, facts))
    check("helper.catches_wuxing_phrase",
          L._has_qiming_element_conflict("林悠的悠字五行属木。", facts) and
          not L._has_qiming_element_conflict("林悠的悠字五行属土。", facts))
    check("helper.correct_element_safe", not L._has_qiming_element_conflict(GOOD, facts))
    check("helper.double_correct_safe",
          not L._has_qiming_element_conflict(
              "「林章丹」里的章属土、丹属火，正好补上偏弱两行。", facts))

    cfg = dict(L._DEFAULTS, api_key="probe")
    calls = []

    def bad_then_good(payload, headers, url, timeout):
        calls.append([m.get("content", "") for m in payload["messages"]])
        return {"choices": [{"message": {"content": BAD if len(calls) == 1 else GOOD}}]}

    out = L.polish(facts, None, cfg, _transport=bad_then_good, _attempts=2)
    hint = calls[-1][-1] if len(calls) > 1 else ""
    check("wrong.retried_with_exact_hint",
          out == GOOD and len(calls) == 2 and
          "用字五行说错" in hint and "字=五行" in hint and
          "事实没给就不要判断" in hint,
          repr((out, len(calls), hint)))

    always = []

    def always_bad(payload, headers, url, timeout):
        always.append(1)
        return {"choices": [{"message": {"content": BAD}}]}

    hidden = L.polish(facts, None, cfg, _transport=always_bad, _attempts=1)
    check("wrong.persistent_hidden", hidden is None and len(always) == 1,
          repr(hidden))

    check("r192.r193.gates_kept",
          L._MAX_POLISH_CHARS == 90 and
          hasattr(L, "_has_lucky_advice") and
          "最多两句中文" in L._SYSTEM)

    if FAILS:
        print("probe_round194_qiming_element_truth FAIL:", FAILS)
        return 1
    print("probe_round194_qiming_element_truth PASS: 用字五行照facts复述，错配被拦")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
