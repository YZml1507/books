#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""R195 塔罗 AI 牌面坐标回归。

判据：
1. facts_tarot 补入逐牌位/正逆位/关键词与 warm 逐牌解读。
2. 提示词要求抽牌场景带回牌名或明确牌位。
3. 生产泛稿（不提任何牌名，只靠“两三天”处方过通用锚点）必须拦截，
   重试带牌名/牌位纠偏；持续犯则隐藏。
4. 带牌名稿可过；`圣杯2` 可写成 `圣杯二`；R191–R194 闸门不回退。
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


def tarot_facts():
    t = {
        "spread": "三张牌",
        "draws": [
            {"name": "节制", "position": "过去", "upright": True,
             "upright_kw": "调和·适度·耐心", "reversed_kw": "失衡·过度·急躁",
             "meaning": "象征对立之间的调和，传统上代表节制与融通"},
            {"name": "皇后", "position": "现在", "upright": True,
             "upright_kw": "丰饶·滋养·收获", "reversed_kw": "依赖失衡·停滞",
             "meaning": "象征生长与滋养的力量"},
            {"name": "权杖国王", "position": "未来", "upright": True,
             "upright_kw": "魄力·带头·定方向", "reversed_kw": "主导过度",
             "meaning": "象征扛旗拿主意的领导力"}]}
    warm = {"reply": [
        "针对你的问题「这个月工作该注意什么」，我按「工作」这条线来读，每张牌这样说：",
        "过去（留下的影响）：节制说「调和」，现在需要找到平衡，别一下子走到极端",
        "现在（正在发生）：皇后说「丰饶」，身边已经有值得珍惜的人和事，先把它们看见",
        "未来（接下来要注意）：权杖国王说「魄力」，拿主意的底气在，带头把方向定了",
        "综合来看，牌面整体是顺的，可以试着往前走一小步。先看第一步走出去的两三天里事情是变顺还是更卡。"]}
    return L.facts_tarot(t, warm, "这个月工作该注意什么")


BAD = ("这个月试着在办公桌前迈出一小步，别急着贪多。"
       "留意头两三天事情是变顺还是更卡，更卡就停一停回头检查，顺就接着走。")
GOOD = "节制提醒你先调和节奏，别一下走到极端。先走一小步，看两三天里是变顺还是更卡。"


def main():
    facts = tarot_facts()
    joined = "\n".join(facts)
    check("facts.card_details",
          "牌面坐标：过去位：节制·正位，关键词：调和·适度·耐心" in joined and
          "牌面坐标：现在位：皇后·正位，关键词：丰饶·滋养·收获" in joined and
          "牌位解读：过去（留下的影响）：节制说「调和」" in joined,
          joined)
    check("prompt.requires_card_coordinate",
          "至少自然提到一张已抽牌名" in L._SYSTEM and
          "不许只写通用建议" in L._SYSTEM)
    check("helper.bad_lacks_card", not L._has_tarot_coordinate(BAD, facts))
    check("helper.good_has_card", L._has_tarot_coordinate(GOOD, facts))
    numfacts = facts + ["牌面坐标：现在位：圣杯2·逆位，关键词：疏离·失衡"]
    check("helper.arabic_chinese_rank",
          L._has_tarot_coordinate("圣杯二逆位提示你留意合作里的疏离感。", numfacts))

    # 关键夹具：BAD 仍靠处方里的“两三天”满足 R191 通用生活锚点，
    # 所以本探针证明拦截它的是 R195 牌名坐标闸，而不是旧锚点闸。
    check("fixture.bad_passes_old_anchor", L._has_fact_anchor(BAD, facts))

    cfg = dict(L._DEFAULTS, api_key="probe")
    calls = []

    def bad_then_good(payload, headers, url, timeout):
        calls.append([m.get("content", "") for m in payload["messages"]])
        return {"choices": [{"message": {"content": BAD if len(calls) == 1 else GOOD}}]}

    out = L.polish(facts, "这个月工作该注意什么", cfg,
                   _transport=bad_then_good, _attempts=2)
    hint = calls[-1][-1] if len(calls) > 1 else ""
    check("bad.retried_with_card_hint",
          out == GOOD and len(calls) == 2 and
          "没有带回这次抽到的牌名" in hint and
          "通用建议" in hint and "至少自然提到一张" in hint,
          repr((out, len(calls), hint)))

    always = []

    def always_bad(payload, headers, url, timeout):
        always.append(1)
        return {"choices": [{"message": {"content": BAD}}]}

    hidden = L.polish(facts, "这个月工作该注意什么", cfg,
                      _transport=always_bad, _attempts=1)
    check("bad.persistent_hidden", hidden is None and len(always) == 1,
          repr(hidden))

    check("r192.r193.r194.gates_kept",
          L._MAX_POLISH_CHARS == 90 and
          hasattr(L, "_has_lucky_advice") and
          hasattr(L, "_has_qiming_element_conflict"))

    if FAILS:
        print("probe_round195_tarot_coordinate FAIL:", FAILS)
        return 1
    print("probe_round195_tarot_coordinate PASS: 塔罗AI必须带回已抽牌名/牌位")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
