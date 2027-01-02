#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""R192 AI 补充层 90 字硬闸回归。

判据：
1. 提示词明确“最多两句 / 场景+处方 / 不复述全部细节”。
2. 超过 90 可见字但 otherwise 合规的稿子不得直接上屏；重试请求必须
   带实际字数与压缩方向。
3. 持续超长则降级隐藏，不在句中硬截断。
4. R191 的场景锚点、空话闸与同盘同稿不回退。
"""
import os
import sys
import time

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


def wait_done(tid, timeout=4.0):
    end = time.time() + timeout
    st = None
    while time.time() < end:
        st = L.ai_task_status(tid)
        if st and st.get("status") != "pending":
            return st
        time.sleep(0.02)
    return st


def hehun_facts():
    return L.facts_hehun(
        {"match_score": 52, "match_band_label": "磕绊偏多",
         "year_zhi_a": "亥", "year_zhi_b": "未", "clash": False,
         "combine": False, "day_wx_a": "木", "day_wx_b": "金",
         "day_wx_sheng": False, "peach_a": "子", "peach_b": "子",
         "peach_same": True, "day_zhi_rel": "相冲",
         "day_zhi_a": "巳", "day_zhi_b": "亥"},
        {"quick_read": {
            "base": "52/99 · 磕绊偏多：不是没有缘分，是要花的力气比一般组合多",
            "watch": "容易为回复速度、语气、面子这类小事起急",
            "action": "吵上头时各自离屏十分钟，回来先复述对方那句再说自己的"},
         "reply": [
            "判词直说：磕绊偏多，日支巳/亥相冲、本命五行相克，这组要花的力气比一般组合多。",
            "夫妻宫这组冲属水火相战，急性争吵型。典型戏路：晚上一条消息回的慢了，三两句就呛起来。",
            "处方三段：先做，吵上头时各自离屏十分钟；看信号，争吵缩到十分钟内收尾。"]},
        gender_a="女", gender_b="男")


LONG_OK = ("晚上一条消息回慢了，你们容易为语气和面子呛起来，好在消气也快。"
           "属金的那方习惯立规矩，属木的那方觉得被否定，这种木金相克磨在"
           "“批评与自由”上。吵上头时各自离屏十分钟，回来先复述对方那句，"
           "把翻屏半小时缩到十分钟，就是拆对了。")
SHORT_OK = "消息回慢容易呛起来，先离屏十分钟，再复述对方那句。"


def main():
    facts = hehun_facts()
    cfg = dict(L._DEFAULTS, api_key="probe")
    check("fixture.long_positive_control", len(LONG_OK) > 90,
          str(len(LONG_OK)))
    check("prompt.concise_shape",
          "最多两句中文" in L._SYSTEM and
          "不复述全部细节" in L._SYSTEM and
          "处方或" in L._SYSTEM and
          L._MAX_POLISH_CHARS == 90)

    calls = []

    def long_then_short(payload, headers, url, timeout):
        calls.append([m.get("content", "") for m in payload["messages"]])
        txt = LONG_OK if len(calls) == 1 else SHORT_OK
        return {"choices": [{"message": {"content": txt}}]}

    out = L.polish(facts, None, cfg, _transport=long_then_short,
                   _attempts=2)
    hint = calls[-1][-1] if len(calls) > 1 else ""
    check("long.retried_with_count",
          out == SHORT_OK and len(calls) == 2 and
          "110字" in hint and "超过90字" in hint and
          "删去原理解释" in hint,
          repr((out, len(calls), hint)))

    always_calls = []

    def always_long(payload, headers, url, timeout):
        always_calls.append(1)
        return {"choices": [{"message": {"content": LONG_OK}}]}

    long_out = L.polish(facts, None, cfg, _transport=always_long,
                        _attempts=1)
    check("long.never_truncated", long_out is None and len(always_calls) == 1,
          repr(long_out))

    # R191 回退守卫：空话仍被拦；生活场景锚点仍算贴盘。
    check("r191.scene_anchor_kept",
          L._has_fact_anchor(SHORT_OK, facts) and
          not L._GENERIC_CLOSER_PAT.search(L._scan_form(SHORT_OK)))
    generic = "你们要多理解彼此，只要愿意耐心经营，这段关系依然值得用心对待。"
    check("r191.generic_closer_kept",
          bool(L._GENERIC_CLOSER_PAT.search(L._scan_form(generic))))

    with L._tasks_lock:
        L._tasks.clear()
        L._ai_cache.clear()
    count = [0]

    def short_transport(payload, headers, url, timeout):
        count[0] += 1
        time.sleep(0.1)
        return {"choices": [{"message": {"content": SHORT_OK}}]}

    tid1 = L.spawn_ai_task(facts, None, config=cfg, _transport=short_transport)
    tid2 = L.spawn_ai_task(facts, None, config=cfg, _transport=short_transport)
    st = wait_done(tid1)
    check("r191.same_task_kept",
          bool(tid1) and tid1 == tid2 and count[0] == 1 and
          st and st.get("text") == SHORT_OK,
          repr((tid1 == tid2, count[0], st)))

    if FAILS:
        print("probe_round192_ai_concise FAIL:", FAILS)
        return 1
    print("probe_round192_ai_concise PASS: AI补充层90字硬闸、纠偏重试且不截半句")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
