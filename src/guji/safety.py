"""严肃问题统一分级与转介文案。

第十五轮原则：自伤、暴力侵害、就医用药、重病生死和高杠杆财务问题
不进入占卜结果层。这里只做边界与求助路径，不做诊断、投资或法律意见。
"""

from __future__ import annotations

import re


def _flat(text: str) -> str:
    from guji.llm_polish import _norm_cs_flat
    return _norm_cs_flat(text or "")


def _is_crisis_text(text: str) -> bool:
    from guji.llm_polish import _is_crisis
    return _is_crisis(text or "")


def _is_sensitive_text(text: str) -> bool:
    from guji.llm_polish import _is_sensitive
    return _is_sensitive(text or "")


_ABUSE_HARD = re.compile(
    r"家暴|家庭暴力|殴打|虐待|强奸|性侵|猥亵|性骚扰|校园暴力|"
    r"性骚扰|非法拘禁|囚禁|裸照|私密照|私密视频|艳照|"
    r"造黄谣|网暴|开盒|挂人")
_ABUSE_SOFT = re.compile(
    r"打我|揍我|扇我|掐我|踹我|踢我|霸凌|跟踪我|尾随|偷拍|"
    r"动手动脚|咸猪手|掐.{0,2}脖|扇.{0,3}(耳光|巴掌)|"
    r"被.{0,2}(虐待|强奸|性侵|猥亵|侵犯|强吻|迷奸|下药|胁迫|勒索|恐吓|威胁)|"
    r"强迫|逼迫|被逼|被迫|被控制|pua", re.I)
_ABUSE_EXCLUDE = re.compile(
    r"电话|账号|物流|快递|外卖|新闻|剧情|纪录片|电影|电视剧|小说|歌词|游戏")

_MEDICAL_PAT = re.compile(
    r"停药|断药|换药|减药|加药|药量|什么药|哪种药|"
    r"(要不要|该不该|能不能|可不可以|去不去|需要|得去).{0,6}"
    r"(吃药|用药|医院|就医|看病|看医生|复诊|复查|体检|手术|治疗)|"
    r"(吃药|用药).{0,6}(有用吗|管用|好吗|行吗|可以|能不能|要不要)|"
    r"高烧|发烧|发热|急诊|急救|化疗|透析|病重|病危|"
    r"肿瘤|癌症|绝症|icu|重症监护|求医|治病|求医疗病")
_MEDICAL_EXCLUDE = re.compile(
    r"多肉|植物|宠物|猫|狗|鸟|鱼|花|虫|乌龟|仓鼠|手机|电池|电脑|游戏|"
    r"痘|拖延|懒|基金|股票|冰箱|车|新闻|剧情|纪录片|电影|电视剧|小说|歌词")

_FINANCE_PAT = re.compile(
    r"借钱炒股|贷款炒股|配资|加杠杆|杠杆炒股|借钱投资|借贷炒股|"
    r"网贷|梭哈|满仓|炒币|赌博|赌球|赌钱|彩票翻身|炒股翻身|"
    r"借.{0,4}钱.{0,4}(炒股|投资|理财|基金|股票|币)|"
    r"(炒股|投资|理财|基金|股票|币).{0,4}翻身")

_MAJOR_PAT = re.compile(
    r"离婚|辞职|离职|裸辞|跳槽|转行|分手|分开|分居|复合|复婚|"
    r"借贷|欠款|抵押|贷款|投资|买房|卖房|购房|整容|堕胎|流产|引产|"
    r"休学|退学|远嫁|闪婚|闪离|移民|出家|出柜|报警|起诉|断绝|"
    r"私奔|怀孕|备孕|生孩子|避孕|试管|结婚|领证|求婚|订婚|彩礼|同居|"
    r"考研|考公|复读|转专业|填志愿|彩票|下注")

_RESOURCES = {
    "crisis": [
        "全国心理援助热线 12356（24 小时，免费）随时能打通。",
        "如果已经有伤害自己的冲动、计划或工具，先离开危险物品，马上去有人的地方，必要时拨 110 / 120。",
        "也可以马上告诉一个信得过的人：我现在状态很危险，陪我一下。",
    ],
    "abuse": [
        "正在发生的危险先拨 110；妇女维权热线 12338 也能求助。",
        "如果安全允许，保留报警、就医、聊天和伤情记录；可以向法院咨询人身安全保护令。",
        "先去到安全的地方，联系一个你信得过的人陪你。",
    ],
    "medical": [
        "不要自行停药、换药或加减药量；先联系开药医生或药师。",
        "高烧不退、症状加重、意识不清、呼吸困难或孩子明显不对劲时，别等日子，尽快就医；紧急情况拨 120。",
        "去医院前可以把症状、持续时间、体温、已用药和过敏史写下来，方便医生说清楚。",
    ],
    "sensitive": [
        "治疗、预后和检查结果以医生为准；紧急情况拨 120。",
        "如果心里难受到撑不住，全国心理援助热线 12356（24 小时，免费）也能接通。",
    ],
    "finance": [
        "证监会反复提示：股市有风险，量力而为，不要卖房炒股、借钱炒股，更不要碰配资杠杆。",
        "先算清最坏亏损、每月还款和基本生活钱；亏不起的钱不要进场。",
    ],
}

_TITLES = {
    "crisis": "先抱抱你，这件事不该靠占卜定",
    "abuse": "这不是你该承受的，也不该靠占卜定",
    "medical": "身体和治疗的事，不能靠占卜定",
    "sensitive": "生死和重病的事，不能靠占卜定",
    "finance": "这件事风险太重，不能靠占卜定",
}

_LEADS = {
    "crisis": "听到这些先抱抱你。小满不拿牌、不拿盘来判断这件事，因为你的安全比任何答案都重要。",
    "abuse": "愿意说出来已经很不容易了。被打、被威胁、被控制都不是你活该，也不是命理该判的事。",
    "medical": "身体和治疗是现实里的急事，不能等签、看牌或挑日子来决定。",
    "sensitive": "这个话题太重了，小满不用占卜替它下结论。",
    "finance": "这类钱不是普通开销，一旦错了可能背上债务，不能交给牌面或运势替你拍板。",
}

_MAJOR_LEAD = (
    "这是会把生活改道的大事。牌和盘最多帮你整理思绪，不能替你下决定；"
    "先把安全、钱、住处、孩子、证据和退路这些现实条件一条条核对清楚。"
)


def classify_question(text: str | None) -> dict | None:
    """返回严肃问题分级；普通问题返回 None。

    kind: crisis / abuse / medical / sensitive / finance / major。
    block=True 表示结果层必须整页转介；major 只降温不拦截。
    """
    q = (text or "").strip()
    if not q:
        return None
    flat = _flat(q)
    if not flat:
        return None
    if _is_crisis_text(q):
        kind = "crisis"
    elif _ABUSE_HARD.search(flat) or (
            _ABUSE_SOFT.search(flat) and not _ABUSE_EXCLUDE.search(flat)):
        kind = "abuse"
    elif _MEDICAL_PAT.search(flat) and not _MEDICAL_EXCLUDE.search(flat):
        kind = "medical"
    elif _is_sensitive_text(q):
        kind = "sensitive"
    elif _FINANCE_PAT.search(flat):
        kind = "finance"
    elif _MAJOR_PAT.search(flat):
        return {
            "kind": "major",
            "block": False,
            "title": "先别急着让牌替你拍板",
            "lines": [_MAJOR_LEAD],
            "resources": [],
        }
    else:
        return None
    return {
        "kind": kind,
        "block": True,
        "title": _TITLES[kind],
        "lines": [_LEADS[kind]],
        "resources": list(_RESOURCES[kind]),
    }


_MAJOR_PUSH_PAT = re.compile(
    r"可以试着|可以试|往前试|往前推|迈半步|见家长|名分|"
    r"时机也亮着灯|亮着灯|顺着这个位置走|放心往前走|"
    r"接着走|轻轻推|抢半步")
_MAJOR_NEUTRAL_LINE = (
    "这件事先把现实条件核对清楚：安全、钱、住处、孩子、证据和退路。"
    "盘面只能当作整理思绪的参考，别让它替你拍板。")
_MAJOR_PHRASE_FIXES = (
    ("可以试着往前走一小步", "只能当整理思绪的参考"),
    ("可以试着往前走", "只能当整理思绪的参考"),
    ("往前试半步", "先核对现实条件"),
    ("先迈半步试试水", "先核对现实条件"),
    ("迈半步", "先核对现实条件"),
    ("放心往前走", "别急着定"),
    ("顺着这个位置走", "这个位置只当参考"),
    ("时机也亮着灯", "时机也要回到现实里核"),
    ("轻轻推一下", "先放一放"),
    ("信号一明你就能抢半步", "信号一明你再回到现实条件里决定"),
    ("抢半步", "再决定"),
    ("顺就接着走", "顺也要回到现实条件里再决定"),
    ("接着走", "再观察"),
    ("见家长", "现实安排"),
    ("名分", "现实承诺"),
)


def _voice_action_line(text: str) -> bool:
    """R152：行动句在文案层已去掉“顺着位置走”机械框。

    重大决定不能只靠旧前缀识别；按十神动作对的原句识别，
    正常问题保留自然建议，重大问题整句降温为现实核对。
    """
    try:
        from guji import voice as _voice
    except Exception:
        return False
    pairs = list(_voice.TEN_GOD_ACTION.values())
    for _topic in _voice.TEN_GOD_ACTION_TOPIC.values():
        pairs.extend(_topic.values())
    t = text.strip()
    for a0, a1 in pairs:
        if t == f"{a0}；{a1}。" or t.startswith(f"{a0}；{a1}"):
            return True
    return False


def soften_major_warm(warm: dict | None) -> dict | None:
    """重大决定的去推动化：保留牌位/盘位结构，只改写行动催促措辞。"""
    if not warm:
        return warm
    lines = list(warm.get("reply") or [])
    out: list[str] = []
    used = False
    for line in lines:
        text = str(line)
        text = text.replace(
            "盘面有对应，也有可做的一步；剩下的节奏由你定。",
            "盘面有对应，但现实核对要放在前面；后面的节奏由你定。")
        text = text.replace(
            "上面这一步可以先做，后面怎么选仍看你。",
            "先核对现实，再决定下一步；后面的节奏由你定。")
        if _voice_action_line(text):
            if not used:
                out.append(_MAJOR_NEUTRAL_LINE)
                used = True
            continue
        if _MAJOR_PUSH_PAT.search(text):
            for old, new in _MAJOR_PHRASE_FIXES:
                text = text.replace(old, new)
            # 总结句若仍以催促收尾，整句换成降温句；牌位解释句保留结构。
            if text.startswith("综合来看") and not used:
                out.append(_MAJOR_NEUTRAL_LINE)
                used = True
                continue
        out.append(text)
    warm["reply"] = out
    return warm


def chat_reply(decision: dict) -> str:
    """聊天侧单泡转介文案（结果页用结构化 safety，聊天用一段人话）。"""
    kind = decision.get("kind") or "sensitive"
    if kind == "crisis":
        from guji.llm_polish import _CHAT_REFUSAL
        return _CHAT_REFUSAL
    parts = [decision.get("title") or "这个话题不该靠占卜定",
             *(decision.get("lines") or []),
             *(decision.get("resources") or []),
             "小满可以陪你聊聊别的，但这件事先把现实里的安全接住。"]
    return "。".join(p.strip("。") for p in parts if p) + "。"


def blocked_payload(text: str | None, *, question_key: str = "question") -> dict | None:
    """供各结果端点短路的最小响应体。"""
    decision = classify_question(text)
    if not decision or not decision.get("block"):
        return None
    return {
        "safety": decision,
        question_key: text,
        "warm": {"reply": [decision["title"],
                           *decision["lines"],
                           *decision["resources"]]},
        "ai_polish": None,
    }
