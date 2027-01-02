#!/usr/bin/env python3
"""R152 — 命理讲解语气自然度钉扎。

用户点名「缺生长：不是缺陷，是偏向」「今天的气氛偏『表达力』」
不像成熟产品里的讲解。这里不验证“解释是否存在”，而验证解释的
叙述顺序和句式：行动先行、术语退后、具体可执行，且旧模板腔不回潮。
"""
import ast
import re
import sys

sys.path.insert(0, ".")
sys.path.insert(0, "src")
PASS, FAIL = [], []


def ck(name, cond, note=""):
    (PASS if cond else FAIL).append(name)
    print(("PASS " if cond else "FAIL ") + name + (f"  {note}" if note else ""))


from src.guji import safety, voice  # noqa: E402

BANNED = ("不是缺陷，是偏向", "今天的气氛偏", "顺着这个位置走",
          "要留的坑", "顺势的做法", "说出来、做出来，节奏不急")

# 1. 缺行不再拼成「缺生长」式标签，也不再写伪哲理判断句。
_fe = {"strong": [], "missing": ["木"], "relations": []}
_noq = voice._reply_no_question("甲", {"ten_gods": [], "five_elements": _fe,
                                      "relations": [], "day_luck": {}})
_all = "\n".join(_noq)
ck("missing.natural", "你的「生长」一面偏弱：" in _all)
ck("missing.no_fake_aphorism", not any(x in _all for x in BANNED))

# 2. 流日十神：先给行动，再解释盘面来源；食神例句覆盖用户点名场景。
_dl = {"ten_gods": [], "five_elements": {}, "relations": [],
       "day_luck": {"day_master_rel": "庚日主之食神"}}
_day_lines = voice._reply_no_question("庚", _dl)
_day = "\n".join(_day_lines)
# R161：食神动作句再顺一遍——先写、再做是连续小动作，
# 不用「或先」把两件事切成二选一。
ck("day_god.action_first",
   "今天适合把想法写下来，先做成一小步。盘里对应的是「表达力」（食神）" in _day)
ck("day_god.explains_plainly",
   "把内在想法转成语言或作品，方式偏温和" in _day
   and "只停在脑子里，想法很快会散" in _day)
ck("day_god.no_old_frame", not any(x in _day for x in BANNED))

# 3. 命中十神的话题动作直接说，不再套「顺着这个位置走」。
_calc = {"ten_gods": [{"god": "正印", "pos": "年干", "gan": "甲"}],
         "five_elements": {}, "relations": [], "day_luck": {}}
_hit = voice.reply_bazi("庚", _calc, "考研能上岸吗", gender="女")
_hit_text = "\n".join(_hit)
_act = voice._god_action("学业", "正印")
ck("hit.direct_action", bool(_act) and f"{_act[0]}；{_act[1]}。" in _hit)
ck("hit.explain_after_term", "最靠前的是「庇护力」（正印）：" in _hit_text)
ck("hit.no_old_frame", not any(x in _hit_text for x in BANNED))

# 4. 行动先行不等于对重大决定发命令：safety 仍能识别裸动作对并降温。
_warm = {"reply": ["位置解释。", f"{_act[0]}；{_act[1]}。"]}
_soft = safety.soften_major_warm(dict(_warm))
ck("major.action_softened",
   any("盘面只能当作整理思绪的参考" in l for l in _soft["reply"])
   and f"{_act[0]}；{_act[1]}。" not in _soft["reply"])

# 5. 前后端镜像不再携带用户点名的旧句式/旧动作。
_svc = open("web/services.py", encoding="utf-8").read()
_app = open("web/static/app.js", encoding="utf-8").read()
ck("services.no_old_lucky_words",
   "发芽生长" not in _svc and "热乎劲儿" not in _svc
   and "绕得开找得到" not in _svc)
ck("app.action_mirror_updated",
   "把想法写下来，先做成一小步" in _app
   and "把想法写出来、做出来，慢一点没关系" not in _app)
ck("voice.topic_hints_actionable",
   voice.TOPIC_HINT["学业"].startswith("可以把大目标拆")
   and "最值的一步" not in "".join(voice.TOPIC_HINT.values()))

# 6. 流年/大运/时柱同类解释也不再用「不是日程表」式别扭收口。
_voice_src = open("src/guji/voice.py", encoding="utf-8").read()
ck("calendar.no_schedule_apology",
   all(x not in _voice_src for x in (
       "不是日程表", "这一柱带的是", "年度主基调", "要使劲的月份")))
ck("calendar.natural_reference",
   "看的是这一年的主线，不用逐日对照" in _voice_src
   and "传统上，时柱用来看一个人的后劲和晚年走向" in _voice_src)

# 7. 塔罗关键词指引同类「不是 X，是 Y」伪哲理句成批退出。
ck("tarot.no_fake_aphorism_guidance",
   all(x not in "\n".join(voice._TAROT_KW_GUIDANCE.values()) for x in (
       "不是不行，是", "不是没感觉，是", "不是能力不够，是",
       "不是谁不行，是", "不是懒，是", "不是逃，是")))
ck("unknown_topic.natural",
   "方向也能看" in _voice_src and "换个问法盘里都能接住" not in _voice_src)

# 8. 全 voice.py 字符串层扫「不是 X，是 Y」伪哲理句（注释不计）。
_tree = ast.parse(_voice_src)
_strings = [n.value for n in ast.walk(_tree)
            if isinstance(n, ast.Constant) and isinstance(n.value, str)]
_pseudo = re.compile(r"不是[^，。；]{1,14}，是")
ck("voice.no_fake_aphorism_global",
   not any(_pseudo.search(x) for x in _strings))

# 9. 解梦是另一类高密度 interpretive copy：同样去掉「不是 X，是 Y」
# 与内部栏目名「回声这边看」。
_dream_src = open("src/guji/dream.py", encoding="utf-8").read()
_dtree = ast.parse(_dream_src)
_dstrings = [n.value for n in ast.walk(_dtree)
             if isinstance(n, ast.Constant) and isinstance(n.value, str)]
ck("dream.no_fake_aphorism_global",
   not any(_pseudo.search(x) for x in _dstrings))
ck("dream.no_internal_layer_label",
   "回声这边看" not in _dream_src
   and "梦不能预告将来，更像是在提醒你哪里攒着心事" in _dream_src)
ck("sensitive_copy.natural",
   "不是不愿意，是它不该靠占卜来定" not in open(
       "web/static/app.js", encoding="utf-8").read()
   and "我不能靠占卜替你判断" in open(
       "src/guji/llm_polish.py", encoding="utf-8").read())

# 10. 日卡按日期缓存；文案改写不抬 cv 会让用户继续吃旧句。
# Round160 因 daily_card.hint 抬到 cv=9；这里钉的是“至少 cv8 且读写同代”，
# 不是永远锁死 8。
_svc_src = open("web/services.py", encoding="utf-8").read()
_cv_read = re.search(r'if _c\.get\("cv"\) == (\d+)', _svc_src)
_cv_write = re.search(r'"cv": (\d+),\s*#', _svc_src)
ck("daily_cache.copy_version_bumped",
   bool(_cv_read and _cv_write and
        int(_cv_read.group(1)) == int(_cv_write.group(1)) >= 8))

print(f"\n{len(PASS)} checks, {len(FAIL)} failed: {FAIL}")
sys.exit(1 if FAIL else 0)
