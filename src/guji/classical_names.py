"""classical_names.py — 古籍典故取名模块（R217a 新增）。

从《诗经》《楚辞》《论语》《周易》《道德经》等经典中，
按五行缺行检索合适的字，组合成名字 + 附带典故出处。

纪律：
  * 纯计算：选字基于五行规则 + 古籍典故库（写死可核验），不生成新文本。
  * 每个名字附带原句 + 出处 + 意象说明，用户一眼知道"这名字来自哪里"。
  * 确定性：同输入必同输出（sha1 盐抽取，不违反判据 5）。
"""
from __future__ import annotations

import hashlib as _hashlib
import json as _json
import os as _os

from .qiming import FEMININE_CHARS, MASCULINE_CHARS

# 加载古籍典故库
_HERE = _os.path.dirname(_os.path.abspath(__file__))
_DB_PATH = _os.path.join(_HERE, "classical_names.json")

try:
    with open(_DB_PATH, encoding="utf-8") as _f:
        _CLASSICAL_DB: dict = _json.load(_f) or {}
except Exception:
    _CLASSICAL_DB = {}


def _pick(seq, *salt):
    """从列表中确定性抽取一条。"""
    if not seq:
        return None
    h = _hashlib.sha1("|".join(str(s) for s in salt).encode("utf-8")).hexdigest()
    return seq[int(h[:8], 16) % len(seq)]


def _pick_n(seq, n, *salt):
    """从列表中确定性抽取 n 条不重复项。"""
    if not seq:
        return []
    h = _hashlib.sha1("|".join(str(s) for s in salt).encode("utf-8")).hexdigest()
    result = []
    used = set()
    for i in range(min(n, len(seq))):
        idx = (int(h[:8], 16) + i * 7919) % len(seq)
        while idx in used:
            idx = (idx + 1) % len(seq)
        used.add(idx)
        result.append(seq[idx])
    return result


# ---------------------------------------------------------------------------
# R225b（审查轨 R222a 抓到 `典故库 ∩ FEMININE_CHARS = 0`，写作时属实）：
# 典故库自带的性别倾向表。`qiming.py` 的 FEMININE_CHARS/MASCULINE_CHARS 服务于
# 它自己那套候选池——本表按目标用户（15-25 岁年轻女性）标尺对本模块典故库
# 逐字归类。R2349s 复扫（R85-P1-2）：典故库已扩到 156 字，与 qiming 两表交集
# 现为 ∩FEM={瑶,铃}、∩MASC={坚,松,柏,沛,渊}——交集 0 的原始断言已过期，
# 两套表并存仍各司其职（这边只管典故库）。
#
# 判定标尺：好念、好写、寓意正向、有质感但不做作。
# ---------------------------------------------------------------------------
# 女性向：清亮、柔和、有画面感，小红书语感里站得住
_FEM_LEAN: frozenset[str] = frozenset({
    # 水
    # R226b-fix：澜 也已删除（九歌·河伯句中无"澜"字，无法坐实）
    "萍", "露", "柔", "涟", "伊", "缨", "润",
    # R226b-fix：泓/汐 因出处不可坐实已从典故库删除，此处同步移除
    "湄", "清", "淑",                          # R225b 新增
    "洄", "泛", "渌",                          # R225b 二批
    # 木
    "华", "采", "棠", "蓁", "苏", "葭", "猗", "衿", "竹", "乔",
    "苓", "苹", "菁", "舜", "楚",              # R225b 新增（"谷"归中性）
    "萧", "蔓", "莞", "茁", "沃", "荷",        # R225b 二批
    # 火
    "彤", "皎", "丹", "仪", "照", "流",
    "昭", "晞", "阳", "熠",              # R225b 新增
    "灼", "月", "煌",                          # R225b 二批
    # 土
    "悠", "谦", "靖",
    "瑾", "璧", "琇", "璆", "臧",              # R225b 新增
    # R226b-fix：岫 出处含糊已删除
    "宁", "景", "秩", "章",                    # R225b 二批（"阜"归中性）
    # 金
    "琼", "球", "光", "恒",
    "锡", "瑟", "珪", "瑰", "瑶",              # R225b 新增
    "扬", "铃",                                # R225b 二批（"圯"归中性）
})
# 男性向：厚重、刚健、器物与秩序意象
_MASC_LEAN: frozenset[str] = frozenset({
    "梧", "振", "厚", "敦", "德", "陵", "度", "圭", "衡", "充",
    "赫", "曜", "临", "鸣", "离", "明", "利", "诚", "鹤", "顺",
    # R226b-fix：井 因「句」为空已从典故库删除，此处同步移除
    "觉", "善", "琢", "溯", "潜", "粮",
    # R226b：原男性向严重不足（木元素只有 1 个字），男生的契合层凑不满
    # 一批 top_n=8 就会掉到"契合层+中性层"混合，性别倾向被冲淡。
    # 补足到每元素 ≥8，出处同为诗经/尚书。
    "柏", "桢", "析", "梓", "台", "桐", "柯",        # 木
    "旅", "融", "烈", "闻",                          # 火
    "岳", "笃", "本",                                # 土
    "攻", "钦", "干",                                # 金
    "江", "纪", "湛",                                # 水
    # R226b 二批：上一批补完男性向仍只有 19 字（木+土），19//8 = 2 段 →
    # 男生第 3 批回绕（实测 1∩3=5）。按容量公式 3 段需 ≥24，故补到每元素 ≥13。
    "聊", "条", "棣", "樊", "茂",                    # 木
    "冈", "绩", "原",                                # 土
    "常", "炽", "严",                                # 火
    "坚", "钟", "介",                                # 金
    "沔", "楫", "汤",                                # 水
})
# 女性池排除：语义不佳或过于生僻，对年轻女性用户是负分
#   鹜=野鸭 / 茕=孤独 / 玷=玉的瑕疵 / 暴、牢、烂、炉=意象不佳
#   埙=古乐器（生僻）/ 苞=未开花苞（易误读）/ 染=有污染联想
# R230a-7（R13-P1-8）：贬义字拆出全性别过滤——茕/玷/鹜 给男生也
# 不该用（此前只在女池过滤，男名照样出「王瑟茕」）。
_AVOID: frozenset[str] = frozenset({
    "鹜", "茕", "玷", "暴", "牢", "烂", "炉", "埙", "苞", "染",
    # R233u（R53-P1-4）：俗字/音义不吉字入名怪；生僻字办证与输入法
    # 成本高（「璆/琇」典故仍在库里展示，但不再推进名）。
    "萍", "露", "汤", "干", "聊", "离", "陵", "殡", "夭",
    "璆", "琇", "沔", "渌", "楫", "猗", "绾", "纮",
})
_AVOID_FEM: frozenset[str] = frozenset({
    "萋",   # 「萋萋」在诗里多连着荒芜寂寥用，不适合做名字
})

# 五行生克表（P1-7：双字名「意象相生」按真实生克说）
_WX_SHENG = {"木": "火", "火": "土", "土": "金", "金": "水", "水": "木"}
_WX_KE = {"木": "土", "土": "水", "水": "火", "火": "金", "金": "木"}


def _wx_pair_word(e1: str, e2: str) -> str:
    """两元素间的关系文案：相生 / 相承（同气） / 相济（相克）。"""
    if e1 == e2:
        return "意象相承"
    if _WX_SHENG.get(e1) == e2 or _WX_SHENG.get(e2) == e1:
        return "意象相生"
    if _WX_KE.get(e1) == e2 or _WX_KE.get(e2) == e1:
        return "意象相济"
    return "意象相生"


def _comp_order(elem: str, counts: dict) -> list[str]:
    """双字名伴行偏好序（R3333，审-中6）。

    原实现按固定序 ["木","火","土","金","水"] 取第一个非缺行——
    缺火盘会把最旺行（水）之字塞进名里充「相济」。改成：
    先与缺行相生（生我/我生都行）的行，再其余行；各组内按
    counts 值升序——弱行先补，不拿最旺行充数。
    """
    _sheng = [e for e in counts
              if e != elem and (_WX_SHENG.get(e) == elem
                                or _WX_SHENG.get(elem) == e)]
    _rest = [e for e in counts if e != elem and e not in _sheng]
    _sheng.sort(key=lambda e: counts.get(e, 0))
    _rest.sort(key=lambda e: counts.get(e, 0))
    return _sheng + _rest


def _style_match(name_entry: dict, style: str) -> bool:
    """v3（P3）：风格过滤——按 origin 书名判断名字归属风格档。

    classics=诗经类（诗经/书经/礼记等非楚辞古籍）、chuci=楚辞类、
    fresh=柔美字池（字在 _FEM_LEAN 或意象含柔美关键词）、all=不过滤。
    """
    if style in ("all", "", None):
        return True
    origin = str(name_entry.get("origin", ""))
    story = str(name_entry.get("story", ""))
    is_chuci = "楚辞" in origin or "楚辞" in story
    if style == "chuci":
        return is_chuci
    if style == "classics":
        return (not is_chuci) and bool(origin)
    if style == "fresh":
        _soft = ("柔", "清", "婉", "静", "雅", "淑", "月", "云", "风", "花",
                 "芳", "菲", "芬", "芙", "蓉", "若", "兰", "荷", "薇", "蔓")
        given = str(name_entry.get("given", ""))
        return any(ch in given for ch in _soft) or any(w in story for w in ("轻盈", "活泼", "清丽"))
    return True


def _entry_match_style(entry: dict, style: str) -> bool:
    """v3（P3）：单字候选池的风格过滤——按出处书名/意象关键词。

    chuci=楚辞类；classics=非楚辞典籍；fresh=意象柔美（柔/清/雅/活泼/秀/兰等）；
    all=不过滤。池子不足时由调用方回退全量，保证有名字。
    """
    if style in ("all", "", None):
        return True
    origin = str(entry.get("出处", ""))
    image = str(entry.get("意象", ""))
    is_chuci = "楚辞" in origin
    if style == "chuci":
        return is_chuci
    if style == "classics":
        return (not is_chuci) and bool(origin)
    if style == "fresh":
        _soft = ("柔", "清", "雅", "活泼", "静", "秀", "丽", "兰", "荷", "芳",
                 "菲", "温", "婉", "书卷", "轻", "蔓", "苏", "苓", "苹", "菁")
        return any(w in image for w in _soft)
    return True



# R2349s（R84-P2-16）：典故句不吉片语黑名单——起名引用句的语义要过审，
# 「载沉载浮」「黍离麦秀」这类亡国之音/覆败意象不该进娃的名字故事。
# 只拦成片语，不拦单字（「病」在「霍去病」里是该有的用法）。
_BAD_STORY_FRAG = frozenset({
    "载沉载浮", "涂炭", "夭折", "早夭", "殂", "驾崩", "国殇",
    "家破", "流离失所", "灾殃", "祸患", "厄难", "沉舟", "覆巢",
    "黍离", "麦秀", "身败", "名裂", "孤魂", "野死",
})

def _story_ok(entry: dict) -> bool:
    """典故条目过审：句+意象不含不吉片语。"""
    blob = f"{entry.get('句', '')} {entry.get('意象', '')}"
    return not any(b in blob for b in _BAD_STORY_FRAG)

def generate_classical_names(surname: str, year: int, month: int, day: int,
                              hour: int, gender: str = "女",
                              top_n: int = 8, seed: int | None = None,
                              style: str = "all",
                              avoid_chars: str = "",
                              hour_known: bool = True) -> dict:
    """古籍典故取名主函数。

    流程：
      1. 计算八字五行，确定缺行
      2. 从古籍典故库中按缺行检索合适的字
      3. 组合成「姓+字」或「姓+双字」完整名字
      4. 每个名字附带原句 + 出处 + 意象说明

    seed: 随机种子，None=默认确定性输出；传入不同值可得到不同名字组合
    style: v3（P3）新增——classics=诗经类 / chuci=楚辞类 / fresh=柔美字池 /
           all=全部（默认，向后兼容）。按 origin 书名过滤，前端风格按钮
           真正切换名字集合。

    Returns:
        dict: {full_names: [{full_name, given, elements, origin, story, form}, ...]}
    """
    from .qiming import bazi_compute, five_element_counts

    b = bazi_compute(year, month, day, hour, gender)
    counts = five_element_counts(b, hour_known=hour_known)
    # R230a-7（R13-P1-6）：真实缺行与「补弱兜底」分开报——此前五行俱全
    # 的盘也把最弱两行写成「缺XY」，summary 对外谎报。
    missing = [e for e, v in counts.items() if v <= 0.001]
    weak: list[str] = []
    if not missing:
        # R220b（P0-3 第二次返工的真因）：五行都不缺时原来只取**最弱的一个**
        # 元素兜底 → 候选池只有该元素的 15 个字。top_n=8 时 8×2 > 15，
        # 数学上就装不下「连续三批互不相同」，无论洗牌算法怎么改都做不到
        # （前两轮都在算法上打转，其实是池子太小）。
        # 改为取**最弱的两个**元素：池子翻倍到 ~30，segs = 30//8 = 3，
        # 三批互斥才成立。语义上也更合理——五行都不缺的盘本无严格缺行，
        # 补两个最弱的比只补一个更贴近「补不足」的本意。
        _ranked = sorted(counts.items(),
                         key=lambda x: x[1] if x[1] > 0 else float("inf"))
        weak = [e for e, _v in _ranked[:2]]
        missing = list(weak)   # 选字池仍用偏弱行，只是对外口径不再叫「缺」

    full_names = []

    def _score_entry(entry: dict) -> int:
        """性别契合打分。

        R225b 修（审查轨 R222a 抓到）：原实现只查 `qiming.FEMININE_CHARS` /
        `MASCULINE_CHARS`，但那两个字表服务于 qiming.py 自己那套候选池
        （萱/芷/薇/铃/钗…），与本模块 R217a 另建的 75 字典故库**从未对齐**。
        实测 `典故库 ∩ FEMININE_CHARS = 0` —— 女性加分**从来没触发过一次**，
        给女生起名时排序完全无性别倾向；而 `∩ MASCULINE_CHARS = 4`
        （松/沛/渊/澜）反而让男名有加分。目标用户恰恰是年轻女性。
        这也是候选池里「鹜/茕/苞/埙」一直冒头的原因：没有任何机制把
        女性向的字排上来。
        修法：给典故库自带一层性别倾向表（下面 _FEM_LEAN / _MASC_LEAN /
        _AVOID_FEM），与原字表并用（原字表保留，命中仍算分）。
        """
        char = entry.get("字", "")
        # R230a-7（R13-P1-8）：贬义字全性别扣分；萋仅女避。
        if char in _AVOID or (gender == "女" and char in _AVOID_FEM):
            return -2
        if gender == "女" and (char in _FEM_LEAN or char in FEMININE_CHARS):
            return 3
        if gender == "男" and (char in _MASC_LEAN or char in MASCULINE_CHARS):
            return 3
        return 1

    # ------------------------------------------------------------------
    # 单字名候选：**先把所有缺行的候选字合并成一个统一池**，再做批次切分。
    #
    # 演进史（两次返工，都因为判据太松）：
    #  · D-004-fix：`random.Random(seed).shuffle(全池)` 再截前 top_n
    #    → 同一个池反复重抽，相邻两批重叠 4/8。
    #  · R219b：改「固定种子洗池 + offset=(seed-1)*top_n 环形取段」
    #    → 只是把同一序列整体平移，绕一圈撞回原窗口。审查轨实测
    #    seed1∩seed3 = 7/8、2∩4 = 7/8、3∩5 = 7/8（**每隔一次几乎全重复**）。
    #    R219b 只报了相邻对（1∩2、2∩3 = 1），正好是唯一看起来正常的位置。
    #  · R220b 第一次返工：改「轮次重洗 + 轮内分段」，但分段做在**每个缺行
    #    元素内部**，而 full_names 是多元素合并结果 → 段内互斥在合并后被破坏，
    #    最坏交集仍有 6/8。
    #
    # 现在：统一池 + 轮次重洗 + 轮内不相交分段。
    #   segs  = 池长 // top_n        每轮能切出的完整批数
    #   round = (seed-1) // segs     第几轮（每轮换一个洗牌种子）
    #   seg   = (seed-1) %  segs     本轮第几段（**段间零交集**）
    # 同一轮内任意两批零重叠；跨轮重洗，顺序与内容都变。
    # ------------------------------------------------------------------
    pool: list[tuple[str, dict]] = []
    for elem in missing:
        for entry in _CLASSICAL_DB.get(elem, []):
            char = entry.get("字", "")
            if not char or char in surname:
                continue
            if len(set(char)) != len(char):       # 名字内不得重复用字
                continue
            # R225b：语义不佳/生僻字**直接不进女性池**。原先只靠 _score_entry
            # 排序压后，但 seed 分支走的是洗牌+分段、完全不看分数 → 这些字
            # 照样上屏（「李鹜」「李茕」就是这么来的）。这里做硬过滤。
            if char in _AVOID or (gender == "女" and char in _AVOID_FEM):
                continue
            # R2349s（R84-P2-16）：典故句不吉片语一并拦。
            if not _story_ok(entry):
                continue
            # v3（P3）：风格过滤——池子阶段就按风格筛，保证切风格真正换血。
            if not _entry_match_style(entry, style):
                continue
            pool.append((elem, entry))

    # v3：风格过滤后池子不足一批 → 放宽为全量重建（保证用户一定拿到名字）
    # R2349s（R84-P1-6）：放宽直接把风格层整个稀释（实测 classics 档
    # 与 all 全同序）——改「风格命中排前、全量池垫底」，切风格永远
    # 先看到风格字，批次仍由全量兜满。
    if len(pool) < max(int(top_n), 1) and style not in ("all", "", None):
        _rest: list[tuple[str, dict]] = []
        for elem in missing:
            for entry in _CLASSICAL_DB.get(elem, []):
                char = entry.get("字", "")
                if not char or char in surname:
                    continue
                if len(set(char)) != len(char):
                    continue
                if char in _AVOID or (gender == "女" and char in _AVOID_FEM):
                    continue
                if not _story_ok(entry):
                    continue
                _rest.append((elem, entry))
        # 风格命中的置顶（保序），未命中的垫后（保序去重留交下层）。
        _rest.sort(key=lambda p: 0 if _entry_match_style(p[1], style) else 1)
        pool = pool + _rest

    # 同字去重（不同缺行可能命中同一个字，合并后会重复上屏）
    _seen_chars: set[str] = set()
    _uniq: list[tuple[str, dict]] = []
    for elem, entry in pool:
        char = entry.get("字", "")
        if char in _seen_chars:
            continue
        _seen_chars.add(char)
        _uniq.append((elem, entry))
    pool = _uniq

    # R225b：seed 分支原来纯洗牌、**完全不看性别分**，所以女性结果里混进
    # 「陵/粮/顺/敦/厚/振」这类明显男性向的字。改为**先按性别把池分成
    # 契合层 + 中性层，契合层优先**，层内再洗牌分段——既保留"换一批不重复"
    # 的轮次语义，又让性别倾向真正生效。
    # R2349s（R84-P1-6）：风格命中字额外加权——否则下游按契合分排序/
    # 分层时又把风格池与非风格池重新搅匀，chip 变白切。
    def _eff_score(entry: dict) -> int:
        s = _score_entry(entry)
        if style not in ("all", "", None) and _entry_match_style(entry, style):
            s += 10
        return s
    if pool:
        _fit = [p for p in pool if _eff_score(p[1]) >= 3]
        _neutral = [p for p in pool if _eff_score(p[1]) < 3]
    else:
        _fit, _neutral = [], []

    _step = max(int(top_n), 1)

    def _interleave(base: list, shuffle_key=None) -> list:
        """R3333（审-中5）：按五行分组各洗各序再逐行轮转合并——
        缺两行时第二行此前整批零出现（排序只看性别/风格分）。
        轮转保证每个缺行都出镜、行间均匀穿插。"""
        _groups: dict[str, list] = {}
        for _p in base:
            _groups.setdefault(_p[0], []).append(_p)
        if shuffle_key is not None:
            import random as _r
            for _gi, _g in enumerate(_groups.values()):
                _r.Random(shuffle_key * 31 + _gi).shuffle(_g)
        _order = [e for e in missing if e in _groups] + [
            e for e in _groups if e not in missing]
        _merged: list = []
        _i = 0
        while len(_merged) < len(base):
            _advanced = False
            for _e in _order:
                _g = _groups[_e]
                if _i < len(_g):
                    _merged.append(_g[_i])
                    _advanced = True
            if not _advanced:
                break
            _i += 1
        return _merged

    if seed is not None and pool:
        import random as _random
        # 契合层够一批就只在契合层内轮转；不够则契合层打头、中性层补齐
        _base = _fit if len(_fit) >= _step else (_fit + _neutral)
        # 契合层全堆在一个缺行时并入中性层——否则 missing[1] 仍零出镜
        if len({p[0] for p in _base}) < min(len(missing), 2):
            _base = _fit + _neutral
        _segs = max(len(_base) // _step, 1)
        # R2349s（R83 残余）：seed=0 与 seed=1 撞段（max(0,1)=1）——
        # 0 语义改成「来一炉随机新签」，不再是 1 号的别名。
        _eff = int(seed)
        if _eff == 0:
            _shuffled = _interleave(_base, _random.Random().randrange(1 << 30))
            _seg = 0
        else:
            _round = (max(_eff, 1) - 1) // _segs
            _seg = (max(_eff, 1) - 1) % _segs
            _shuffled = _interleave(_base, _round)  # 每轮一个新顺序
        _start = _seg * _step
        selected_pairs = _shuffled[_start:_start + _step] or _shuffled[:_step]
    else:
        selected_pairs = _interleave(sorted(
            pool, key=lambda p: _eff_score(p[1]), reverse=True))[:_step]

    for elem, entry in selected_pairs:
        given = entry.get("字", "")
        full_names.append({
            "full_name": surname + given,
            "given": given,
            "elements": [elem],
            "origin": entry.get("出处", ""),
            "story": f"「{entry.get('句', '')}」 ， {entry.get('出处', '')}。{entry.get('意象', '')}",
            "form": "single",
        })

    # ── v3（P3）：双字名配额——用户反馈「名字都是两个字，没有三个字的」。
    # 原逻辑只在单字不够 top_n 时才补双字，而典故库池 ≥ top_n 恒成立，
    # 双字名永远不出场。改为**硬配额**：目标双字数 = max(2, top_n//3)，
    # 无论单字是否够都生成（姓+双字=三字名）。双字名内部按 seed 轮换，
    # 保证「换一批/换风格」时也有变化。 ──
    _double_quota = max(2, int(top_n) // 3)
    _doubles: list[dict] = []
    # R3333（审-中5/6）：每缺行保底份额 + 伴行偏好序——原实现第一
    # 缺行填满 quota*3 就 break，missing[1] 零出现；comp 固定序
    # 「木火土金水」永远先抓木，缺火盘会拿最旺行字充数。
    _per_elem = max(1, (_double_quota * 3 + len(missing) - 1) //
                    max(len(missing), 1))
    for elem in missing:
        classical_entries = _CLASSICAL_DB.get(elem, [])
        if len(classical_entries) < 2:
            continue
        _elem_got = 0
        for gender_comp in _comp_order(elem, counts):
            if gender_comp == elem:
                continue
            comp_entries = _CLASSICAL_DB.get(gender_comp, [])
            if not comp_entries:
                continue
            for _ai2 in range(6):
                e1 = _pick(classical_entries, surname, year, month, elem,
                           seed if seed is not None else "v3",
                           len(_doubles), _ai2)
                e2 = _pick(comp_entries, surname, year, month, gender_comp,
                           seed if seed is not None else "v3",
                           len(_doubles), _ai2)
                if not e1 or not e2:
                    continue
                c1 = e1.get("字", "")
                c2 = e2.get("字", "")
                if not c1 or not c2 or c1 == c2:
                    continue
                if c1 in surname or c2 in surname:
                    continue
                # R230a-7（R13-P1-8）：贬义字全性别过滤 + 异性倾向字过滤
                # （此前双字路径除女避字外零性别过滤：男名出淑蔓/瑶梧，
                # 女名出振条/干聊）。
                if c1 in _AVOID or c2 in _AVOID:
                    continue
                if gender == "女" and (c1 in _AVOID_FEM or c2 in _AVOID_FEM):
                    continue
                if gender == "男" and (c1 in _FEM_LEAN or c2 in _FEM_LEAN):
                    continue
                if gender == "女" and (c1 in _MASC_LEAN or c2 in _MASC_LEAN):
                    continue
                given = c1 + c2
                name = surname + given
                if len(set(given)) != len(given):
                    continue
                _doubles.append({
                    "full_name": name,
                    "given": given,
                    "elements": [elem, gender_comp],
                    "origin": e1.get("出处", "") + " + " + e2.get("出处", ""),
                    "story": f"「{e1.get('句', '')}」「{e2.get('句', '')}」， 前者取{c1}，后者取{c2}，{_wx_pair_word(elem, gender_comp)}。",
                    "form": "double",
                })
                _elem_got += 1
                if (len(_doubles) >= _double_quota * 3
                        or _elem_got >= _per_elem):   # 池子留余量供风格过滤
                    break
            if (len(_doubles) >= _double_quota * 3
                    or _elem_got >= _per_elem):
                break
    # 双字去重后按配额插入：第 2、5、8 位放双字（均匀分布，视觉不扎堆）
    _dseen = set()
    _duniq = [d for d in _doubles if not (d["full_name"] in _dseen or _dseen.add(d["full_name"]))]
    _style_filtered = [_d for _d in _duniq if _style_match(_d, style)]
    for _di, _dn in enumerate(_style_filtered[:_double_quota]):
        _pos = min(1 + _di * 3, len(full_names))
        full_names.insert(_pos, _dn)

    # 如果单字名不够，尝试双字名（v3 保留原兑底逻辑，正常路径已由上方配额覆盖）
    if len(full_names) < top_n:
        for elem in missing:
            classical_entries = _CLASSICAL_DB.get(elem, [])
            if len(classical_entries) < 2:
                continue
            for gender_comp in _comp_order(elem, counts):
                if gender_comp == elem:
                    continue
                comp_entries = _CLASSICAL_DB.get(gender_comp, [])
                if not comp_entries:
                    continue
                # R3340（审-P1）：兜底块此前三宗罪——①range(3) 三次
                # _pick 同参数恒同结果（死循环每对只产 1 名）；
                # ②零过滤（_AVOID/性别倾向/_story_ok/风格全旁路，
                # 实测漏出「鹜」名）。与主双字路径同闸补齐，pick 盐
                # 带 seed+序号拆开。
                for _fi in range(6):
                    e1 = _pick(classical_entries, surname, year, month, elem,
                               seed if seed is not None else "v3", _fi)
                    e2 = _pick(comp_entries, surname, year, month, gender_comp,
                               seed if seed is not None else "v3", _fi)
                    if not e1 or not e2:
                        continue
                    c1 = e1.get("字", "")
                    c2 = e2.get("字", "")
                    if not c1 or not c2 or c1 == c2:
                        continue
                    if c1 in surname or c2 in surname:
                        continue
                    if c1 in _AVOID or c2 in _AVOID:
                        continue
                    if gender == "女" and (c1 in _AVOID_FEM or c2 in _AVOID_FEM):
                        continue
                    if gender == "男" and (c1 in _FEM_LEAN or c2 in _FEM_LEAN):
                        continue
                    if gender == "女" and (c1 in _MASC_LEAN or c2 in _MASC_LEAN):
                        continue
                    if not _story_ok(e1) or not _story_ok(e2):
                        continue
                    if (not _entry_match_style(e1, style)
                            or not _entry_match_style(e2, style)):
                        continue
                    given = c1 + c2
                    name = surname + given
                    if len(set(given)) != len(given):
                        continue
                    full_names.append({
                        "full_name": name,
                        "given": given,
                        "elements": [elem, gender_comp],
                        "origin": e1.get("出处", "") + " + " + e2.get("出处", ""),
                        "story": f"「{e1.get('句', '')}」「{e2.get('句', '')}」， 前者取{c1}，后者取{c2}，{_wx_pair_word(elem, gender_comp)}。",
                        "form": "double",
                    })
                    if len(full_names) >= top_n:
                        break
            if len(full_names) >= top_n:
                break

    # R3340（审-P3）：生肖忌用字——按生年年支取相冲生肖，该生肖的
    # 本字/常见字根不进名（传统「属鼠忌马字」口径）。只拦生肖本字，
    # 不扩字根表，面控在可辩护范围。
    _ZHI_ANIMAL = {"子": "鼠", "丑": "牛", "寅": "虎", "卯": "兔",
                   "辰": "龙", "巳": "蛇", "午": "马", "未": "羊",
                   "申": "猴", "酉": "鸡", "戌": "狗", "亥": "猪"}
    _ZHI_CHONG = {"子": "午", "午": "子", "丑": "未", "未": "丑",
                  "寅": "申", "申": "寅", "卯": "酉", "酉": "卯",
                  "辰": "戌", "戌": "辰", "巳": "亥", "亥": "巳"}
    _yzhi = getattr(b, "year", ("", ""))[1] if getattr(b, "year", None) else ""
    _zodiac_avoid = {_ZHI_ANIMAL[_ZHI_CHONG[_yzhi]]} \
        if _yzhi in _ZHI_CHONG else set()
    # R3340（审-P3）：用户排除字与生肖忌字合桶——用户说不喜欢的字
    # 和冲生肖的字一样不进名。
    _zodiac_avoid |= {c for c in (avoid_chars or "") if c.strip()}

    # 去重
    seen = set()
    unique = []
    for n in full_names:
        if n["full_name"] in seen:
            continue
        if _zodiac_avoid and any(c in _zodiac_avoid for c in n["given"]):
            continue
        seen.add(n["full_name"])
        unique.append(n)

    # R2349s（R84-P2-14）：重名热字 / 生僻字提醒——只对库内实际会出现
    # 的字建表（149 字全量核对）：热字=近年新生儿高频（梓/瑶/彤/桐/
    # 伊/仪），生僻=笔画多或输入法都得翻页的（埙/猗/玷/琇/璆/鹜/樊/
    # 楫/渌/湄/湛/溯）。提醒是信息不是否决，文案给选择权。
    _HOT = set("梓瑶彤桐伊仪")
    _RARE = set("埙猗玷琇璆鹜樊楫渌湄湛溯")
    for n in unique:
        _g = n.get("given", "")
        _hot = [c for c in _g if c in _HOT]
        _rare = [c for c in _g if c in _RARE]
        if _rare:
            n["name_note"] = (f"「{'、'.join(_rare)}」偏生僻。"
                              "娃以后写名办证可能要多解释两句")
        elif _hot:
            n["name_note"] = (f"「{'、'.join(_hot)}」是近年热字，"
                              "重名率偏高，想要独特感可以换一换")

    # R221b-fix（审查轨 R221a 目视发现）：`candidates` 自 R217a 建模块起就
    # 写死空列表，前端却一直渲染「单字候选池（0 字）」折叠区 → 一个永远空的
    # 空壳，闸门（只断言 full_names）抓不到，靠 vision 目视才发现。
    # 现在填真数据：候选池就是上面那个统一 pool（已按性别打分排序），
    # 每项给字 + 五行 + 出处，供用户展开挑字。
    # 键名必须是 {char, element, radical, meaning}——前端 app.js:3076-3083
    # 读的就是这四个（radical 位显示"部首"，meaning 位显示释义）。
    # 这里 radical 用出处（典故来源比部首对用户更有用），meaning 用意象。
    _cand = [
        {
            "char": _e.get("字", ""),
            "element": _el,
            "radical": _e.get("出处", ""),
            "meaning": _e.get("意象", ""),
        }
        for _el, _e in sorted(pool, key=lambda p: _score_entry(p[1]),
                              reverse=True)
    ]
    if hour_known:
        _render = b.render()
        _pillar_txt = f"{b.year} {b.month} {b.day} {b.hour}"
    else:
        # R12：时辰未知时 b.hour 只是占位柱；对外八字串与摘要都不能把
        # 它写真，否则嘴上三柱、卡面仍露假午时。
        _render = (f"{b.year}年 {b.month}月 {b.day}日 时辰未知"
                   f"　日主：{b.day_master}　大运：{b.dayun_dir}")
        if b.warn:
            _render += "\n⚠ " + "；".join(b.warn)
        _pillar_txt = f"{b.year} {b.month} {b.day}（时辰未知）"
    return {
        "surname": surname,
        # missing 对外只报真实缺行；选字兜底走 weak（P1-6 不谎报）。
        "five_elements": {"counts": counts,
                           "missing": ([] if weak else missing),
                           "weak": weak},
        "full_names": unique[:top_n],
        "candidates": _cand,
        "bazi": {"render": _render},
        # R3340（审-P2）：起名响应此前无 warn 键——节气边界/夏令时/
        # 0点跨日警示只有 /api/bazi 端到端透，此处静默拿可能错的盘。
        "warn": list(b.warn or []),
        # R230a-7（R13-P1-6）：五行俱全走兜底时写「偏弱」不写「缺」。
        "summary": f"姓氏：{surname}；八字：{_pillar_txt}（日主{b.day_master}）；五行分布：{'、'.join(f'{e}{v:g}' for e, v in counts.items())}；"
                   + (f"缺{''.join(missing)}" if not weak
                      else (f"偏弱：{'、'.join(weak)}（五行俱全，起名补偏弱行）"
                            if weak else "五行俱全")),
    }


if __name__ == "__main__":
    import sys
    sys.stdout.reconfigure(encoding="utf-8")
    r = generate_classical_names("李", 1990, 5, 15, 12, gender="女")
    for n in r["full_names"]:
        print(f"{n['full_name']} | {n['origin']} | {n['story'][:60]}...")
    print(f"共 {len(r['full_names'])} 个名字")
