"""xingzuo — 十二宫日运（004 M2 T2.1，specs/004-warm-voice US4）。

规则（全部写死可核验，D-148a：十二宫内容就是古籍内容，不隔离）：

  * 今名 ↔ 古籍名映射（传统名 ↔ 今名）：
      白羊=戌=白羊宫、金牛=酉=金牛宫、双子=申=隂陽宫、巨蟹=未=巨蟹宫、
      狮子=午=獅子宫、处女=巳=雙女宫、天秤=辰=天秤宫、天蝎=卯=天蝎宫、
      射手=寅=人馬宫、摩羯=丑=磨蝎宫、水瓶=子=寶瓶宫、双鱼=亥=雙魚宫
  * 日运规则（写死）：以**当日日支**查上表得「今日值宫」，
    每宫配一段写死的温柔文案 + 一条真实语料引文锚点。
    引文锚点已逐条在 corpus.db 逐字命中（T2.2，见 web/baselines/xingzuo_fixture.json）。

  * 锚点出处（《星學大成》KR3g0041 十二宫神表，卷二十一/十七）：
      人馬宫天威星 / 天蝎宫武庫星 / 天秤宫地暗星 / 雙女宫地隔星 /
      獅子宫龍首星 / 巨蟹宫暗金星 / 隂陽宫天廢星 / 金牛宫祼形星 /
      白羊宫都官星 / 雙魚宫天煞星 —— KR3g0041_WYG_021-26b
      磨蝎宫沉晦星 —— KR3g0041_WYG_017-29a
      寶瓶宫（火星变段名寶瓶宫天暴星同页序列）—— KR3g0041_WYG_015-29b

红线遵守：
  * 纯函数：无 IO、无网络、无随机、不读时钟；"今天"由调用方传入。
  * 文案写死在本模块，事实（宫名/星名/引文）来自语料锚点——不生成新命理断言。
  * 输出只随响应返回、只落 history.db（D-039），不进 corpus/knowledge。

复验命令（PowerShell，项目根）：
    .\\.venv\\Scripts\\python.exe -m guji.xingzuo     # 本模块自测
"""
from __future__ import annotations

from datetime import datetime, timedelta
from functools import lru_cache

# ---------------------------------------------------------------------------
# 今名 → (古籍宫名, 宫星名, 引文锚点, 温柔文案)
# 锚点 = (work_id, page_anchor, needle)：needle 必须能在该页文本中逐字命中
# （web/check_xingzuo.py 判据 10 的可追溯性依据）。
# ---------------------------------------------------------------------------
SIGNS: dict[str, dict] = {
    "白羊": {
        "palace": "白羊宫", "star": "都官星",
        "anchor": ("KR3g0041", "KR3g0041_WYG_021-26b", "白羊宫都官星"),
        "note": "行动前先定一个小目标，迈出第一步会更有方向。",
        "love": "直接表达心意，也给对方回应的空间。",
        "career": "适合推进卡住的事，先拆出能马上做的一步。",
        "wealth": "消费决定别只凭一时兴起，先确认预算。",
    },
    "金牛": {
        "palace": "金牛宫", "star": "祼形星",
        "anchor": ("KR3g0041", "KR3g0041_WYG_021-26b", "金牛宫祼形星"),
        "note": "稳住自己的节奏，事情反而更容易看清。",
        "love": "适合用稳定的陪伴表达在意，不必急着推进。",
        "career": "适合处理需要耐心的任务，稳定推进就好。",
        "wealth": "适合整理储蓄和长期计划，先看清目前的余量。",
    },
    "双子": {
        "palace": "隂陽宫", "star": "天廢星",
        "anchor": ("KR3g0041", "KR3g0041_WYG_021-26b", "隂陽宫天廢星"),
        "note": "灵感多的时候，先记下来，再挑一个去做。",
        "love": "聊天能拉近关系，也要留时间倾听。",
        "career": "适合收集点子，再挑一个落到行动。",
        "wealth": "推荐和比价信息太多时，先分清需要和想要。",
    },
    "巨蟹": {
        "palace": "巨蟹宫", "star": "暗金星",
        "anchor": ("KR3g0041", "KR3g0041_WYG_021-26b", "巨蟹宫暗金星"),
        "note": "照顾别人之前，也记得照顾自己。",
        "love": "关心可以表达出来，但别把照顾变成压力。",
        "career": "适合协作，也分清自己能帮到哪里。",
        "wealth": "先给生活开销做预算，花在照顾自己的部分也算进去。",
    },
    "狮子": {
        "palace": "獅子宫", "star": "龍首星",
        "anchor": ("KR3g0041", "KR3g0041_WYG_021-26b", "獅子宫龍首星"),
        "note": "适合大方表达，重要决定仍按自己的节奏来。",
        "love": "大方表达好感，不必靠夸张场面证明心意。",
        "career": "适合主动承担能带头推进的部分。",
        "wealth": "可以奖励自己，但别为排场超预算。",
    },
    "处女": {
        "palace": "雙女宫", "star": "地隔星",
        "anchor": ("KR3g0041", "KR3g0041_WYG_021-26b", "雙女宫地隔星"),
        "note": "留意细节是好事，也别让完美拖住开始。",
        "love": "注意细节能加分，别用小问题否定整体。",
        "career": "适合检查细节，但先保证整体按时完成。",
        "wealth": "适合核对账单和订阅，把不该花的钱找出来。",
    },
    "天秤": {
        "palace": "天秤宫", "star": "地暗星",
        "anchor": ("KR3g0041", "KR3g0041_WYG_021-26b", "天秤宫地暗星"),
        "note": "纠结时把选项写下来，比较完再决定。",
        "love": "适合平衡自己和对方的需求，别一味迁就。",
        "career": "适合协调分歧，先把各方目标说清楚。",
        "wealth": "花钱前权衡需求和价格，不必急着决定。",
    },
    "天蝎": {
        "palace": "天蝎宫", "star": "武庫星",
        "anchor": ("KR3g0041", "KR3g0041_WYG_021-26b", "天蝎宫武庫星"),
        "note": "直觉可以参考，重要的事再核对事实。",
        "love": "深入交流前，先确认彼此都愿意靠近。",
        "career": "适合分析问题根源，重要结论再核对证据。",
        "wealth": "投资或借贷别只凭直觉，先核对风险。",
    },
    "射手": {
        "palace": "人馬宫", "star": "天威星",
        "anchor": ("KR3g0041", "KR3g0041_WYG_021-26b", "人馬宫天威星"),
        "note": "想尝试新方向时，先迈一小步看看。",
        "love": "一起尝试轻松的新活动，让相处自然一点。",
        "career": "适合探索新方向，先小规模试。",
        "wealth": "新鲜体验可以有，先给娱乐开销设上限。",
    },
    "摩羯": {
        "palace": "磨蝎宫", "star": "沉晦星",
        "anchor": ("KR3g0041", "KR3g0041_WYG_017-29a", "磨蝎宫沉晦星"),
        "note": "稳步前进也可以，进度不必一次赶完。",
        "love": "答应的小事按时做到，也是在积累信任。",
        "career": "适合推进长期计划，把下一节点写清楚。",
        "wealth": "适合继续长期储蓄计划，不因一时变化打乱节奏。",
    },
    "水瓶": {
        "palace": "寶瓶宫", "star": "天暴星",
        "anchor": ("KR3g0041", "KR3g0041_WYG_015-29b", "寶瓶宫天暴星"),
        "note": "新想法值得保留，先找一个小场景验证。",
        "love": "分享你的特别兴趣，也尊重彼此的不同。",
        "career": "适合尝试新方法，保留有效部分。",
        "wealth": "新的理财工具或方式可以了解，但先小额试用。",
    },
    "双鱼": {
        "palace": "雙魚宫", "star": "天煞星",
        "anchor": ("KR3g0041", "KR3g0041_WYG_021-26b", "雙魚宫天煞星"),
        "note": "有灵感是好事，行动时给它一个具体落点。",
        "love": "浪漫可以有，重要的事也要说清楚。",
        "career": "适合创作和构思，落地时先列具体步骤。",
        "wealth": "别凭感觉做金钱决定，写下来算清楚。",
    },
}

_SIGN_ORDER = ("白羊", "金牛", "双子", "巨蟹", "狮子", "处女",
               "天秤", "天蝎", "射手", "摩羯", "水瓶", "双鱼")

# 日支 → 今名（日支即"今日值宫"的查表键）
_ZHI_SIGN: dict[str, str] = {
    "戌": "白羊", "酉": "金牛", "申": "双子", "未": "巨蟹",
    "午": "狮子", "巳": "处女", "辰": "天秤", "卯": "天蝎",
    "寅": "射手", "丑": "摩羯", "子": "水瓶", "亥": "双鱼",
}


def day_sign(day_zhi: str) -> str:
    """当日日支 → 今日值宫今名。未知地支返回空串。"""
    return _ZHI_SIGN.get(day_zhi or "", "")


# R230a-7（R13-P1-5）：日运日变层——原实现每宫的 note/love/career/wealth
# 是恒定串，任何一天打开星座页都一字不差（只有值宫高亮在轮转）。
# 加「日课」池按日干支确定性轮换（不能用内置 hash()——str.hash 进程间
# 加盐，重启即变）。宫位底色保留为 sign_note，供详情区对照。
_DAILY_BEATS = (
    "宜开口：想到的话，找合适的人说",
    "宜收尾：先清掉一件拖了很久的小事",
    "宜放慢：急事也先想清下一步",
    "宜主动：先迈出一小步，局面会更清楚",
    "宜整理：把乱掉的文件或照片归一下类",
    "宜储蓄：大额消费先缓一缓",
    "宜联结：给久未联系的人发句问候",
    "宜独处：留半小时安静整理思绪",
    "宜早睡：把觉睡好，明天会更有精神",
    "宜尝试：先小范围试，不急着一次定结果",
    "宜复盘：把最近的一次经验写下来",
    "宜换路：老办法走不通时，换一种走法",
    "宜松手：攥太紧的事，先放一放",
    "宜求助：扛不动的事，可以请人搭把手",
    "宜动手：想了很久的事，先做一小步",
    "宜休息：放下手机一会儿，让眼睛和脑子都歇一歇",
    "宜记账：看清钱花在哪里，心里更有数",
    "宜表达：感谢和喜欢，都可以直接说",
    "宜收拾：清理桌面，也顺便理清头绪",
    "宜让步：无关紧要的小事，不必争到底",
    "宜备份：重要的东西多存一份",
    "宜缓言：情绪激动时，重要的话晚点说",
    "宜早到：多留十分钟，少一分慌乱",
    "宜道谢：把收到的帮助认真说出来",
)


def _sign_idx(sign_name: str) -> int:
    """宫名 → 黄经序（0-11）。查不到返回 0（调用方按已知宫名调用）。"""
    try:
        return _SIGN_ORDER.index(sign_name)
    except ValueError:
        return 0


def _beat_hash(day_ganzhi: str, sign_name: str, extra: str = "") -> int:
    """确定性哈希：日干字符和 + 宫序 × 素数 + 维度字符和。

    R2349g（R68-P0）：旧实现把宫名 ord 和混进哈希——「白羊」「天蝎」
    ord 和同余 12、「摩羯」「双鱼」同理，两对星座的日运逐字节永久
    克隆（30/30 天全同）。改按宫序索引取模，同日 12 宫散到 12 个
    不同槽位；输入固定输出固定，跨进程稳定（不用内置 hash()）。
    """
    return (sum(ord(c) for c in (day_ganzhi or "")) * 31
            + _sign_idx(sign_name) * 7
            + sum(ord(c) for c in extra))


def _daily_beat(day_ganzhi: str, sign_name: str) -> str:
    """日干支 + 宫序 → 确定性的当日一句。输入固定输出固定。"""
    return _DAILY_BEATS[_beat_hash(day_ganzhi, sign_name) % len(_DAILY_BEATS)]


# R230y（R36-P2-2）：三维度日变池——原 love/career/wealth 是各宫恒定串，
# 任何一天打开都逐字节相同，复访即撞墙。照 _DAILY_BEATS 同款确定性
# 轮换（干支+宫名+维度名取模），宫位底色保留在 sign_* 字段。
_LOVE_BEATS = (
    "今天适合主动发消息，别只等对方先开口。",
    "适合把在意说出来，简单一句就够。",
    "适合耐心听对方讲完，再回应。",
    "出门前花点时间打理自己，状态会更放松。",
    "可以准备一个小惊喜，不必贵重，心意到就好。",
    "对方没及时回复，先别急着往坏处想。",
    "适合约一顿饭或一次散步，面对面更容易说开。",
    "心动先慢半拍，分清喜欢和一时感动。",
    "需要帮助时开口，也是信任的一种表达。",
    "有误会就挑个平静的时候聊开，别让它发酵。",
    "独处也很好，先照顾好自己的情绪。",
    "翻翻旧照片或聊天记录，看看这段关系的变化。",
    "重要的事直接说清楚，少让对方猜。",
    "小事也能表达心意：一杯水、一句问候都算。",
    "分享一首喜欢的歌，比客套话更接近彼此。",
    "今天不必急着表态，先观察彼此真实的相处节奏。",
    "旧人若回头，先分清是想念，还是只是习惯。",
    "合照、通话或并肩做件小事，都能增加陪伴感。",
    "不适合翻旧账，今天只聊眼前这一件。",
    "从具体的近况聊起，比空泛的寒暄更接近彼此。",
    "真诚地回应对方的分享，点到就好。",
    "问一句「今天累不累」，比只说「在吗」更有温度。",
    "一起做点轻松的小事，散步、喝茶都行。",
    "聊天不必一次说完，留一点余地给下一次。",
)
_CAREER_BEATS = (
    "卡住的事今天可以再试一次，先找一个最小突破口。",
    "先搭框架，再补细节，效率会更高。",
    "适合收尾，清掉一件拖着的任务。",
    "适合沟通，难谈的事可以平静开口。",
    "遇到难题先请教合适的人，比闷头硬做更快。",
    "注意力容易分散，重要的事尽量放在上午。",
    "今天先求完成，不求一次做到完美。",
    "有灵感就随手记下，零散也值得保存。",
    "整理文档、桌面或待办，找东西会更快。",
    "今天适合稳住节奏，不必勉强进攻。",
    "适合谈合作，把方案和边界都说清楚。",
    "学一点新东西，十分钟也算积累。",
    "先处理最难的一件事，后面会顺很多。",
    "需要产出时，给自己一段不被打扰的时间。",
    "做完的事要让人知道，清楚汇报不是邀功。",
    "做减法：删掉不重要的事，比多加任务更有用。",
    "重要消息及时回复，别拖到隔夜。",
    "复盘最近的一次失误，把经验写下来。",
    "主动同步进度，能减少不必要的猜测。",
    "先交出可用版本，再按反馈调整。",
    "有分歧时，私下谈清比群里争论更有效。",
    "清理订阅和收藏夹，减少信息噪音。",
    "试错后把有效和无效的部分分开记下，后面用得上。",
    "睡前写下明天最重要的三件事，收尾更踏实。",
)
_WEALTH_BEATS = (
    "今天更适合稳住日常收支，不碰运气式投入。",
    "适合记账，看清钱的去向。",
    "有小额进账就记下来，月底更容易看清积累。",
    "下单前先比价，给自己十分钟冷静期。",
    "适合存钱，可以从一个小目标开始。",
    "直播和限时优惠容易放大冲动，先看预算再决定。",
    "该报销、该结算的钱，今天就整理清楚。",
    "收支相对平衡，不适合做大额决定。",
    "可以补一点理财常识，不求快，先弄懂基础。",
    "预算允许时，也可以给自己一点小奖励。",
    "有副业灵感就先记下，别急着投入。",
    "整理家里的闲置物品，先分清要留、要送、要卖。",
    "会员日或满减可以算一算，但别为了优惠多买。",
    "借钱要谨慎，分清救急和长期填缺口。",
    "检查自动续费，不需要的服务及时关掉。",
    "同款商品多比一家，常常能省下一笔。",
    "想谈加薪，先整理成果和证据，不必急着开口。",
    "想买的东西放二十四小时，再决定也不迟。",
    "检查红包、返利或退款，别让零散进账漏掉。",
    "看一眼本月账单，知道去向会少些焦虑。",
    "今天不适合大额借贷或高风险投入。",
    "闲置物品可以挂出去，换回一点空间和钱。",
    "学懂一个理财名词，比如复利或年化。",
    "犒劳自己可以，但提前定好上限。",
)
_DIM_BEATS = {"love": _LOVE_BEATS, "career": _CAREER_BEATS, "wealth": _WEALTH_BEATS}


def _dim_beat(day_ganzhi: str, sign_name: str, dim: str) -> str:
    """日干支 + 宫序 + 维度 → 确定性日变句（纯函数）。"""
    pool = _DIM_BEATS.get(dim) or _DAILY_BEATS
    return pool[_beat_hash(day_ganzhi, sign_name, dim) % len(pool)]


def daily_horoscope(day_ganzhi: str) -> dict:
    """当日日干支 → 十二宫聚合卡（今日值宫 + 全 12 宫一句话）。

    day_ganzhi 形如 "丁卯"（首字天干忽略，次字地支查表）。
    纯函数：固定输入必得固定输出。
    """
    zhi = (day_ganzhi or "")[-1:]
    today = day_sign(zhi)
    return {
        "day_ganzhi": day_ganzhi,
        "today_sign": today,
        "today_note": (_daily_beat(day_ganzhi, today) if today else ""),
        "signs": [
            {
                "sign": name,
                "palace": SIGNS[name]["palace"],
                "star": SIGNS[name]["star"],
                # note 换日变句；sign_note 保留宫位底色
                "note": _daily_beat(day_ganzhi, name),
                "sign_note": SIGNS[name]["note"],
                # R230y：三维度日变句；sign_* 保留各宫恒定底色
                "love": _dim_beat(day_ganzhi, name, "love"),
                "career": _dim_beat(day_ganzhi, name, "career"),
                "wealth": _dim_beat(day_ganzhi, name, "wealth"),
                "sign_love": SIGNS[name].get("love", ""),
                "sign_career": SIGNS[name].get("career", ""),
                "sign_wealth": SIGNS[name].get("wealth", ""),
                # R3304（审-P3）：方向倾向给海报次级行（白卡密度补丁）
                "direction": sign_direction(name),
                "is_today": name == today,
            }
            for name in _SIGN_ORDER
        ],
    }


# ---------------------------------------------------------------------------
# 太阳星座（本命星座）：由出生【月日】决定，与干支无关。
#
# R220b 修 P0：`_cross_ref_bazi` 等交叉引用曾用 `day_sign(日支)`（"今日值宫"
# 的查表键）当用户的太阳星座 —— 那是"今天哪一宫当值"，不是"你是什么座"。
# 后果：2005-06-06 生（真实双子）被告知"你的太阳星座是金牛"，且连续四天
# 出生的人得到金牛/白羊/双鱼/水瓶四个不同结果（太阳星座一个月内本应稳定）。
# 太阳星座按回归黄道的通用民用边界判定（每宫起始月日，下界含当日）。
# ---------------------------------------------------------------------------
# (起始月, 起始日, 今名) —— 该日起进入此宫，直到下一宫起始日前一天
_SUN_SIGN_BOUNDS: tuple[tuple[int, int, str], ...] = (
    (1, 20, "水瓶"), (2, 19, "双鱼"), (3, 21, "白羊"), (4, 20, "金牛"),
    (5, 21, "双子"), (6, 22, "巨蟹"), (7, 23, "狮子"), (8, 23, "处女"),
    (9, 23, "天秤"), (10, 24, "天蝎"), (11, 23, "射手"), (12, 22, "摩羯"),
)


# R3308（审-中1）：星座分界本来就是太阳黄经节气（中气）——白羊=春分
# 0°、金牛=谷雨 30° ……双鱼=雨水 330°、摩羯=冬至 270°、水瓶=大寒 300°。
# 固定月日切每年有 ±1-2 天偏移（如春分 3/20 或 3/21）；给了年份就走
# bazi.term_time 的真实节气时刻判，误差降到分钟级。
_SIGN_TERMS: tuple[tuple[str, str], ...] = (
    ("大寒", "水瓶"), ("雨水", "双鱼"), ("春分", "白羊"), ("谷雨", "金牛"),
    ("小满", "双子"), ("夏至", "巨蟹"), ("大暑", "狮子"), ("处暑", "处女"),
    ("秋分", "天秤"), ("霜降", "天蝎"), ("小雪", "射手"), ("冬至", "摩羯"),
)


@lru_cache(maxsize=128)
def _sign_bounds(year: int) -> tuple[tuple[datetime, str], ...]:
    """该年 + 上一年全部星座分界节气时刻（UTC，升序）。

    1 月上旬生日的上一道界是上一年冬至——带上 year-1 才能判对摩羯。
    """
    from . import bazi as _bazi_mod
    pts: list[tuple[datetime, str]] = []
    for y in (year - 1, year):
        for tname, sname in _SIGN_TERMS:
            try:
                pts.append((_bazi_mod.term_time(y, tname), sname))
            except Exception:
                continue
    pts.sort(key=lambda p: p[0])
    return tuple(pts)


def _sun_sign_precise(year: int, month: int, day: int,
                      hour: int | None = None) -> str:
    """年/hour 已知时的节气精判。出生时刻按东八区换算 UTC 比较。"""
    h = hour if (isinstance(hour, int) and 0 <= hour <= 23) else 12
    bdt_utc = datetime(year, month, day, h) - timedelta(hours=8)
    cur = "摩羯"   # 早于全部当年界（1 月上旬）= 上一年冬至之后
    for bt, sname in _sign_bounds(year):
        if bdt_utc >= bt:
            cur = sname
        else:
            break
    return cur


def sun_sign(month: int, day: int, year: int | None = None,
             hour: int | None = None) -> str:
    """出生月日 → 太阳星座今名。1/1-1/19 与 12/22 之后同属摩羯。

    纯函数：固定输入必得固定输出。越界月日返回空串。
    R3308：给了合法 year 就走节气时刻精判（边界日不再 ±1-2 天错座）；
    year 缺席/异常回落固定日粗判（调用方拿不到出生年时保持原口径）。
    """
    try:
        m, d = int(month), int(day)
        # 真实日历校验（闰年哨兵 2000 保住 2/29 生日）——2/30 这类
        # 伪日期此前按 d<=31 落进双鱼，与「越界返回空串」口径不符。
        from datetime import date as _date
        _date(2000, m, d)
    except (TypeError, ValueError):
        return ""
    if year:
        try:
            y = int(year)
            if 1900 <= y <= 2100:
                _date(y, m, d)   # 生日本身也得是真日期（闰 2/29）
                return _sun_sign_precise(y, m, d, hour)
        except (TypeError, ValueError, OverflowError):
            pass
    # 从后往前找第一个"起始日 <= 生日"的宫；都不满足 = 1 月上旬 → 摩羯
    for bm, bd, name in reversed(_SUN_SIGN_BOUNDS):
        if (m, d) >= (bm, bd):
            return name
    return "摩羯"


# ---------------------------------------------------------------------------
# R226b：每宫今日文案的**行动方向倾向**。
#
# 起因（审查轨 R222a 抓到）：`_cross_ref_tarot` / `_cross_ref_liuyao` 声称
# 输出"两个信号的关系"，但那句 relation 只是牌面正逆/动爻数的纯函数 ——
# 无论今天是白羊（劝你说出口）还是金牛（劝你放慢），逆位都输出同一句
# "和今天的节奏不完全一致"。**它从没比较过两个信号**，名不副实。
#
# 要真比较，值宫这一侧也必须有方向。这里按每宫 note 的语义归三档：
#   forward  往前走 / 表达 / 出发
#   hold     放慢 / 稳住 / 照顾自己
#   observe  观望 / 相信直觉 / 等答案浮现
# 归档依据是 SIGNS[x]["note"] 的原文，不是星座刻板印象。
# ---------------------------------------------------------------------------
SIGN_DIRECTION: dict[str, str] = {
    "白羊": "forward",   # 把心里的话说出口
    "狮子": "forward",   # 发光的日子，藏不住
    "射手": "forward",   # 想出发就出发
    "双子": "forward",   # 脑子转得快，把灵感记下来
    "处女": "forward",   # 细节控的胜利，会被看见
    "金牛": "hold",      # 节奏放慢一点也没关系
    "巨蟹": "hold",      # 先给自己倒杯水
    "摩羯": "hold",      # 默默努力，运气悄悄靠近
    "天秤": "observe",   # 抛到一半你就知道答案
    "天蝎": "observe",   # 相信第一感觉
    "双鱼": "observe",   # 梦是愿望的预告
    "水瓶": "observe",   # 特立独行是你的签名
}


def sign_direction(sign: str) -> str:
    """某宫今日文案的行动方向倾向：forward / hold / observe。未知宫返回 ''。"""
    return SIGN_DIRECTION.get(sign or "", "")


def sun_sign_profile(month: int, day: int, year: int | None = None,
                     hour: int | None = None) -> dict:
    """太阳星座 + 该宫的分维度文案（爱情/事业/财运）。未知月日返回 {}。
    R3308：year/hour 透传 sun_sign 节气精判。"""
    name = sun_sign(month, day, year=year, hour=hour)
    if not name:
        return {}
    s = SIGNS[name]
    return {
        "sign": name,
        "palace": s["palace"],
        "star": s["star"],
        "note": s["note"],
        "love": s.get("love", ""),
        "career": s.get("career", ""),
        "wealth": s.get("wealth", ""),
    }


def citation_for(sign: str) -> dict:
    """某宫的引文锚点（判据 10 可追溯性）。sign 用今名。"""
    a = SIGNS.get(sign, {}).get("anchor")
    if not a:
        return {}
    return {"work_id": a[0], "page_anchor": a[1], "needle": a[2]}


# ---------------------------------------------------------------------------
# 自测：固定输入 → 固定输出（宪法第一条）
# ---------------------------------------------------------------------------
if __name__ == "__main__":
    import sys
    sys.stdout.reconfigure(encoding="utf-8")

    h = daily_horoscope("丁卯")
    assert h["today_sign"] == "天蝎", h["today_sign"]
    assert h["signs"][7]["is_today"] is True       # 天蝎在第 8 位
    assert len(h["signs"]) == 12
    assert all(s["note"] for s in h["signs"])
    # C-002：星座详情页分维度字段
    assert all(s.get("love") and s.get("career") and s.get("wealth") for s in h["signs"])
    # 确定性
    assert daily_horoscope("丁卯") == h
    # 12 支全覆盖
    for zhi in _ZHI_SIGN:
        assert day_sign(zhi), zhi

    # R220b：太阳星座按出生月日判定（P0 修复回归测试）
    # 12 宫边界逐条钉死（前一天 / 当天 / 宫内一天）
    _SUN_CASES = [
        ((1, 1), "摩羯"), ((1, 19), "摩羯"), ((1, 20), "水瓶"),
        ((2, 18), "水瓶"), ((2, 19), "双鱼"), ((3, 20), "双鱼"),
        ((3, 21), "白羊"), ((4, 19), "白羊"), ((4, 20), "金牛"),
        ((5, 20), "金牛"), ((5, 21), "双子"), ((6, 6), "双子"),
        ((6, 21), "双子"), ((6, 22), "巨蟹"), ((7, 22), "巨蟹"),
        ((7, 23), "狮子"), ((8, 22), "狮子"), ((8, 23), "处女"),
        ((9, 22), "处女"), ((9, 23), "天秤"), ((10, 23), "天秤"),
        ((10, 24), "天蝎"), ((11, 22), "天蝎"), ((11, 23), "射手"),
        ((12, 21), "射手"), ((12, 22), "摩羯"), ((12, 31), "摩羯"),
    ]
    for (_m, _d), _want in _SUN_CASES:
        assert sun_sign(_m, _d) == _want, (_m, _d, sun_sign(_m, _d), _want)
    # 12 宫全覆盖：一年逐日扫描必须命中且仅命中 12 个宫
    _seen = {sun_sign(_m, _d)
             for _m in range(1, 13) for _d in range(1, 29)}
    assert _seen == set(_SIGN_ORDER), _seen
    # 太阳星座一个月内稳定：同宫内连续 5 天必须同座（旧 bug 是一天一变）
    assert len({sun_sign(6, _d) for _d in range(6, 11)}) == 1
    # 越界月日返回空串，不抛
    assert sun_sign(0, 5) == "" and sun_sign(13, 5) == ""
    assert sun_sign(None, None) == ""  # type: ignore[arg-type]
    # R3038：伪日历日同样空串（2/30、4/31），闰日生 2/29 合法
    assert sun_sign(2, 30) == "" and sun_sign(4, 31) == ""
    assert sun_sign(2, 29) == "双鱼"
    # R226b：12 宫方向倾向表必须全覆盖且取值合法
    assert set(SIGN_DIRECTION) == set(_SIGN_ORDER), \
        ("SIGN_DIRECTION 未覆盖 12 宫", sorted(set(_SIGN_ORDER) - set(SIGN_DIRECTION)))
    assert set(SIGN_DIRECTION.values()) <= {"forward", "hold", "observe"}
    # 三档都得有宫（否则 _signal_relation 的某些分支永远走不到）
    assert len(set(SIGN_DIRECTION.values())) == 3, set(SIGN_DIRECTION.values())
    for _s in _SIGN_ORDER:
        assert sign_direction(_s), _s
    assert sign_direction("") == "" and sign_direction("不存在") == ""
    # profile 分维度齐全 + 确定性
    _p = sun_sign_profile(6, 6)
    assert _p["sign"] == "双子" and _p["love"] and _p["career"] and _p["wealth"]
    assert sun_sign_profile(6, 6) == _p
    assert sun_sign_profile(0, 0) == {}
    # 锚点表完整
    for name in _SIGN_ORDER:
        a = citation_for(name)
        assert a.get("needle") and a.get("work_id"), name

    print("今日值宫（丁卯日）：", h["today_sign"], "-", h["today_note"])
    print("xingzuo self-test PASS (12宫/确定性/锚点完整)")
