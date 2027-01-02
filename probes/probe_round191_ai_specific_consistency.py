#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""R191 AI 补充层具体性 + 同盘同稿回归。

判据：
1. 合婚 facts 必须带合拍档位、quick_read 与冲突/处方细节，AI 不再只拿判词首行。
2. 空话收尾稿被拦截并重试，第二次请求带明确纠偏提示。
3. 有判词权威行时，完全不带本盘锚点的泛泛稿不得上屏。
4. 同一 facts+question 复用同一 task/成稿，不重复烧 LLM，也不换一套说法。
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


def main():
    facts = L.facts_hehun(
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
    joined = "\n".join(facts)
    check("facts.quick_and_detail",
          "合拍档位：磕绊偏多" in joined and
          "快读留神：容易为回复速度" in joined and
          "快读先做：吵上头时各自离屏十分钟" in joined and
          "细节：夫妻宫这组冲" in joined and
          "细节：处方三段" in joined,
          joined)

    check("prompt.specificity_rules",
          "具体坐标或生活场景" in L._SYSTEM and
          "空话收尾" in L._SYSTEM and
          "用心经营/耐心磨合/顺其自然" in L._SYSTEM)

    vfacts = [f for f in facts if f.startswith("判词")]
    check("facts.authoritative_shape", bool(vfacts), str(len(vfacts)))

    cfg = dict(L._DEFAULTS, api_key="probe")
    calls = []

    def generic_then_specific(payload, headers, url, timeout):
        calls.append([m.get("content", "") for m in payload["messages"]])
        if len(calls) == 1:
            txt = ("你们要多理解彼此，只要愿意耐心经营，"
                   "这段关系依然值得用心对待。")
        else:
            txt = "日支相冲时话赶话最伤，先离屏十分钟再复述对方那句。"
        return {"choices": [{"message": {"content": txt}}]}

    out = L.polish(facts, None, cfg, _transport=generic_then_specific,
                   _attempts=2)
    check("generic_closer.retried",
          out == "日支相冲时话赶话最伤，先离屏十分钟再复述对方那句。" and
          len(calls) == 2 and "空话收尾" in calls[-1][-1],
          repr((out, len(calls), calls[-1][-1][-80:] if calls else "")))

    vague_calls = []

    def vague_only(payload, headers, url, timeout):
        vague_calls.append(1)
        return {"choices": [{"message": {"content":
                "这是一段需要理解和包容的关系，慢慢走会更清楚。"}}]}

    vague_out = L.polish(facts, None, cfg, _transport=vague_only,
                         _attempts=1)
    check("anchorless.hidden", vague_out is None and len(vague_calls) == 1,
          repr(vague_out))

    scene_out = "消息回慢时先离屏十分钟，回来先复述对方那句。"
    check("anchor.scene_action",
          L._has_fact_anchor(scene_out, facts),
          repr(sorted(L._fact_anchor_tokens(facts))))

    with L._tasks_lock:
        L._tasks.clear()
        L._ai_cache.clear()
    count = [0]

    def specific_transport(payload, headers, url, timeout):
        count[0] += 1
        time.sleep(0.15)     # 撑开 pending 窗口：第二请求必须并到同一 task
        return {"choices": [{"message": {"content":
                "日支相冲时话赶话最伤，先离屏十分钟再复述对方那句。"}}]}

    tid1 = L.spawn_ai_task(facts, None, config=cfg,
                           _transport=specific_transport)
    tid_pending = L.spawn_ai_task(facts, None, config=cfg,
                                  _transport=specific_transport)
    st1 = wait_done(tid1)
    tid2 = L.spawn_ai_task(facts, None, config=cfg,
                           _transport=specific_transport)
    st2 = L.ai_task_status(tid2) if tid2 else None
    check("cache.same_facts_same_task",
          bool(tid1) and tid1 == tid_pending == tid2 and count[0] == 1 and
          st1 and st1.get("status") == "done" and
          st2 and st2.get("text") == st1.get("text"),
          repr((tid1 == tid_pending == tid2, count[0], st1, st2)))

    tid3 = L.spawn_ai_task(facts, "我们哪里磨？", config=cfg,
                           _transport=specific_transport)
    check("cache.question_keyed", bool(tid3) and tid3 != tid1,
          repr((tid1, tid3)))
    wait_done(tid3)          # 收掉后台线程，不把在途任务带进下一组断言

    # 失败不黏住：第一次 LLM 挂了可以降级，但同一盘稍后恢复时必须允许重试，
    # 不能把 failed 任务永久缓存成“这盘永远没有 AI”。
    with L._tasks_lock:
        L._tasks.clear()
        L._ai_cache.clear()
    flaky_mode = ["down"]
    flaky_calls = [0]

    def flaky_transport(payload, headers, url, timeout):
        flaky_calls[0] += 1
        if flaky_mode[0] == "down":
            raise OSError("probe llm down")
        return {"choices": [{"message": {"content":
                "日支相冲时话赶话最伤，先离屏十分钟再复述对方那句。"}}]}

    bad_tid = L.spawn_ai_task(facts, "恢复后还准吗？", config=cfg,
                              _transport=flaky_transport)
    bad_st = wait_done(bad_tid)
    flaky_mode[0] = "up"
    good_tid = L.spawn_ai_task(facts, "恢复后还准吗？", config=cfg,
                               _transport=flaky_transport)
    good_st = wait_done(good_tid)
    check("cache.failure_not_sticky",
          bool(bad_tid) and bool(good_tid) and bad_tid != good_tid and
          bad_st and bad_st.get("status") == "failed" and
          good_st and good_st.get("status") == "done" and
          flaky_calls[0] >= 2,
          repr((bad_tid, good_tid, bad_st, good_st, flaky_calls[0])))

    if FAILS:
        print("probe_round191_ai_specific_consistency FAIL:", FAILS)
        return 1
    print("probe_round191_ai_specific_consistency PASS: AI补充层具体贴盘、空话被拦且同盘同稿")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
