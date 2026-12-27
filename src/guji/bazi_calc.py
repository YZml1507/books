"""bazi_calc — 八字运算层（纯标准库，纯坐标计算，不产生新文本）。

在排盘（bazi.compute 的四柱坐标）之上做结构化"运算"：
  * 十神关系：日主 vs 四柱天干 / 地支藏干主气
  * 五行统计：四柱天干 + 藏干主气的五行分布、缺行、偏旺
  * 地支关系：命局内 六冲/六合/三合(半合)/相刑/相害
  * 流日/流时：问事日期时间的当日干支、流时干支，与命局天干十神、
    地支冲合刑害比对（day_ganzhi / hour_ganzhi 复用 bazi.py，已验证）

红线（WEB_PLAN_v2 §3/§8）：
  * 全部是写死的通行命理规则表 + 坐标计算；summary 是模板拼接，逐字段
    与运算结果一致，可核验；不产生"新文本"。
  * 零第三方依赖（只用标准库 + bazi.py 的干支函数）。
  * 所有输出都是坐标/事实，不带倾向性断言。

规则表（通行命理常识，写死可核对）：
  * 天干五行：甲乙木 丙丁火 戊己土 庚辛金 壬癸水
  * 地支五行与藏干（本气/中气/余气）：
      子(癸) 丑(己癸辛) 寅(甲丙戊) 卯(乙) 辰(戊乙癸) 巳(丙庚戊)
      午(丁己) 未(己丁乙) 申(庚壬戊) 酉(辛) 戌(戊辛丁) 亥(壬甲)
  * 十神以日干为我：同我=比肩/劫财，生我=正印/偏印，我生=食神/伤官，
    克我=正官/七杀，我克=正财/偏财（阴阳分偏正）。
  * 六冲：子午 丑未 寅申 卯酉 辰戌 巳亥
  * 六合：子丑 寅亥 卯戌 辰酉 巳申 午未
  * 三合：申子辰(水) 亥卯未(木) 寅午戌(火) 巳酉丑(金)；三支齐为三合，
    任两支为半合
  * 相刑：子卯 寅巳申 丑戌未 辰午酉亥自刑
  * 相害：子未 丑午 寅巳 卯辰 申亥 酉戌
"""
from __future__ import annotations

from datetime import datetime, timedelta, timezone

from .bazi import Bazi, day_ganzhi, hour_ganzhi, GAN, ZHI, compute, term_time

# --------------------------------------------------------------------------------------
# 基础规则表（写死、可核对）
# --------------------------------------------------------------------------------------
GAN_ELEM = {"甲": "木", "乙": "木", "丙": "火", "丁": "火",
            "戊": "土", "己": "土", "庚": "金", "辛": "金",
            "壬": "水", "癸": "水"}
GAN_YINYANG = {"甲": "阳", "乙": "阴", "丙": "阳", "丁": "阴", "戊": "阳",
               "己": "阴", "庚": "阳", "辛": "阴", "壬": "阳", "癸": "阴"}

# 地支藏干：(天干, 权重) — 本气>中气>余气
ZHI_HIDDEN = {
    "子": [("癸", 1.0)],
    "丑": [("己", 0.6), ("癸", 0.3), ("辛", 0.1)],
    "寅": [("甲", 0.6), ("丙", 0.3), ("戊", 0.1)],
    "卯": [("乙", 1.0)],
    "辰": [("戊", 0.6), ("乙", 0.3), ("癸", 0.1)],
    "巳": [("丙", 0.6), ("庚", 0.3), ("戊", 0.1)],
    "午": [("丁", 0.7), ("己", 0.3)],
    "未": [("己", 0.6), ("丁", 0.3), ("乙", 0.1)],
    "申": [("庚", 0.6), ("壬", 0.3), ("戊", 0.1)],
    "酉": [("辛", 1.0)],
    "戌": [("戊", 0.6), ("辛", 0.3), ("丁", 0.1)],
    "亥": [("壬", 0.7), ("甲", 0.3)],
}

SHENG = {"木": "火", "火": "土", "土": "金", "金": "水", "水": "木"}   # 我生
KE = {"木": "土", "土": "水", "水": "火", "火": "金", "金": "木"}       # 我克

# 六冲（双向）：子午 丑未 寅申 卯酉 辰戌 巳亥
CHONG = {"子": "午", "午": "子", "丑": "未", "未": "丑",
         "寅": "申", "申": "寅", "卯": "酉", "酉": "卯",
         "辰": "戌", "戌": "辰", "巳": "亥", "亥": "巳"}
# 六合（双向）：子丑 寅亥 卯戌 辰酉 巳申 午未
LIU_HE = {"子": "丑", "丑": "子", "寅": "亥", "亥": "寅", "卯": "戌", "戌": "卯",
          "辰": "酉", "酉": "辰", "巳": "申", "申": "巳", "午": "未", "未": "午"}
# 三合局（组 -> 五行）
SAN_HE = [("申子辰", "水"), ("亥卯未", "木"), ("寅午戌", "火"), ("巳酉丑", "金")]
# 相刑（无序对）+ 自刑地支
XING = [("子", "卯"), ("寅", "巳"), ("巳", "申"), ("寅", "申"),
        ("丑", "戌"), ("戌", "未"), ("丑", "未")]
ZI_XING = {"辰", "午", "酉", "亥"}
# 相害（双向）：子未 丑午 寅巳 卯辰 申亥 酉戌
XIANG_HAI = {"子": "未", "丑": "午", "寅": "巳", "卯": "辰",
             "巳": "寅", "午": "丑", "未": "子", "辰": "卯",
             "申": "亥", "酉": "戌", "亥": "申", "戌": "酉"}
# 相破（双向）：子酉 午卯 辰丑 戌未 寅亥 巳申——通行六破口诀
XIANG_PO = {"子": "酉", "酉": "子", "午": "卯", "卯": "午",
            "辰": "丑", "丑": "辰", "戌": "未", "未": "戌",
            "寅": "亥", "亥": "寅", "巳": "申", "申": "巳"}

POS_NAMES = {0: "年", 1: "月", 2: "日", 3: "时"}


# --------------------------------------------------------------------------------------
# 十神
# --------------------------------------------------------------------------------------
def ten_god(day_master: str, gan: str) -> str:
    """日主 day_master 见干 gan 的十神。

    阴阳分偏正（同我者：同阴阳=比肩，异=劫财；我克者：同=偏财，异=正财；
    克我者：同=七杀，异=正官；生我者：同=偏印，异=正印；我生者：同=食神，异=伤官）。
    """
    me, other = GAN_ELEM[day_master], GAN_ELEM[gan]
    same = GAN_YINYANG[day_master] == GAN_YINYANG[gan]
    if me == other:                      # 同我
        return "比肩" if same else "劫财"
    if SHENG[other] == me:               # 生我（印）
        return "偏印" if same else "正印"
    if SHENG[me] == other:               # 我生（食伤）
        return "食神" if same else "伤官"
    if KE[other] == me:                  # 克我（官杀）
        return "七杀" if same else "正官"
    return "偏财" if same else "正财"    # 我克（财）


def _god_basis(day_master: str, gan: str) -> str:
    """十神依据一句话（坐标可核验）。"""
    me, other = GAN_ELEM[day_master], GAN_ELEM[gan]
    same = "同阴阳" if GAN_YINYANG[day_master] == GAN_YINYANG[gan] else "异阴阳"
    if me == other:
        return f"{day_master}{gan}同为{me}，{same}"
    if SHENG[other] == me:
        return f"{gan}生{day_master}（{other}生{me}），{same}"
    if SHENG[me] == other:
        return f"{day_master}生{gan}（{me}生{other}），{same}"
    if KE[other] == me:
        return f"{gan}克{day_master}（{other}克{me}），{same}"
    return f"{day_master}克{gan}（{me}克{other}），{same}"


# --------------------------------------------------------------------------------------
# 五行统计
# --------------------------------------------------------------------------------------
def _natal_pillars(b: Bazi, hour_known: bool = True) -> tuple[str, ...]:
    """参与本命统计的柱。R12：时辰未知时只算年/月/日三柱——
    `b.hour` 只是为确定节气边界临时补的占位柱，不能进五行/十神/地支关系。"""
    return ((b.year, b.month, b.day, b.hour) if hour_known
            else (b.year, b.month, b.day))


def five_element_counts(b: Bazi, hour_known: bool = True) -> dict[str, float]:
    """四柱/三柱五行权重：天干各 1.0 + 地支藏干按权重（本气 .6/.7 中气 .3 余气 .1）。"""
    counts = {e: 0.0 for e in ("木", "火", "土", "金", "水")}
    for pillar in _natal_pillars(b, hour_known):
        counts[GAN_ELEM[pillar[0]]] += 1.0          # 天干
        for gan, w in ZHI_HIDDEN[pillar[1]]:
            counts[GAN_ELEM[gan]] += w              # 藏干
    return {e: round(v, 2) for e, v in counts.items()}


def _five_elements_block(b: Bazi, hour_known: bool = True) -> dict:
    """五行分布块（counts/missing/strong/strong_tied）——盘本体属性，
    day/range/life 三 scope 共用。R2350b（R98-P0-2）：calc_life 此前
    不带它，warm 层落「五行挺匀」兜底与当日判词自相矛盾。"""
    counts = five_element_counts(b, hour_known=hour_known)
    missing = [e for e, v in counts.items() if v <= 0.001]
    mx = max(counts.values())
    # R230a-7（R13-P1-1）：并列最高 = 均势不是独旺——此前木火金水同分时
    # 四行全标「偏旺」（抽样约 4.7% 的盘踩到）。并列放 strong_tied，
    # strong 只保留唯一最高者。
    _tops = sorted(e for e, v in counts.items() if abs(v - mx) < 0.001)
    strong = _tops if len(_tops) == 1 else []
    strong_tied = _tops if len(_tops) > 1 else []
    return {"counts": counts, "missing": missing,
            "strong": strong, "strong_tied": strong_tied}


# --------------------------------------------------------------------------------------
# 地支关系
# --------------------------------------------------------------------------------------
def _rel_pair(z1: str, z2: str) -> tuple[str, str] | None:
    """两支关系：(type, note)。无关系返回 None。"""
    if CHONG.get(z1) == z2:
        return "六冲", f"{z1}{z2}冲"
    if LIU_HE.get(z1) == z2:
        return "六合", f"{z1}{z2}合"
    if (z1, z2) in XING or (z2, z1) in XING:
        return "相刑", f"{z1}{z2}刑"
    if XIANG_HAI.get(z1) == z2:
        return "相害", f"{z1}{z2}害"
    # R3340（审-P1）：相破是死代码——表建了 6 对但判定链不查，本命盘
    # 永不报破而合婚 is_break 又判，两域口径自相矛盾。排在害后；
    # 寅亥/巳申 同时为六合，合先报（合中带破的粗糙但可接受口径，
    # 与六冲优先于刑/害同序逻辑一致）。
    if XIANG_PO.get(z1) == z2:
        return "相破", f"{z1}{z2}破"
    return None


def _san_he(zhis: list[str]) -> list[dict]:
    """三合/半合检测：三支齐=三合；任两支=半合（子辰 等）。"""
    out = []
    for group, elem in SAN_HE:
        have = [z for z in group if z in zhis]
        if len(have) == 3:
            out.append({"type": "三合", "note": f"{group}三合{elem}局"})
        elif len(have) == 2:
            out.append({"type": "半合", "note": f"{''.join(have)}半合{elem}局"})
    return out


def _zi_xing(zhis: list[str]) -> list[dict]:
    """自刑：辰/午/酉/亥 在命局中出现 ≥2 次。"""
    out = []
    seen = {}
    for z in zhis:
        if z in ZI_XING:
            seen[z] = seen.get(z, 0) + 1
    for z, n in seen.items():
        if n >= 2:
            out.append({"type": "自刑", "note": f"{z}{z}自刑"})
    return out


# --------------------------------------------------------------------------------------
# 主入口
# --------------------------------------------------------------------------------------
def _natal_blocks(b: Bazi, hour_known: bool = True) -> tuple[list, list, list]:
    """命局本体层（出厂设置）：四柱天干十神 + 支藏干主气 + 地支关系。

    R2530：calc()/calc_life() 共用——生平模式同样需要这一层做
    「原盘→大运→流年」因果骨架的第一层。
    返回 (ten_gods, zhis, relations)。
    """
    pillars = list(_natal_pillars(b, hour_known))
    day_master = b.day_master

    # --- 十神：四柱天干 + 四支藏干主气 ---
    ten_gods = []
    for i, p in enumerate(pillars):
        pos = POS_NAMES[i]
        ten_gods.append({
            "pos": f"{pos}干", "gan": p[0],
            "god": ten_god(day_master, p[0]),
            "basis": _god_basis(day_master, p[0]),
        })
    for i, p in enumerate(pillars):
        pos = POS_NAMES[i]
        hidden = ZHI_HIDDEN[p[1]]
        main_gan = hidden[0][0]
        ten_gods.append({
            "pos": f"{pos}支藏干", "gan": main_gan,
            "god": ten_god(day_master, main_gan),
            "basis": f"{p[1]}藏{''.join(g for g, _ in hidden)}，主气{main_gan}："
                     + _god_basis(day_master, main_gan),
        })

    # --- 地支关系：命局内两两 + 三合/自刑 ---
    zhis = [p[1] for p in pillars]
    relations = []
    for i in range(len(zhis)):
        for j in range(i + 1, len(zhis)):
            r = _rel_pair(zhis[i], zhis[j])
            if r:
                relations.append({
                    "type": r[0],
                    "a": f"{POS_NAMES[i]}支{zhis[i]}",
                    "b": f"{POS_NAMES[j]}支{zhis[j]}",
                    "note": r[1],
                })
    _pos_label = "四柱" if hour_known else "三柱"
    for r in _san_he(zhis):
        relations.append({"type": r["type"], "a": _pos_label, "b": "地支", "note": r["note"]})
    for r in _zi_xing(zhis):
        relations.append({"type": r["type"], "a": _pos_label, "b": "地支", "note": r["note"]})
    return ten_gods, zhis, relations


def calc(b: Bazi, ask_date: str | None = None,
         ask_hour: int | None = None, hour_known: bool = True) -> dict:
    """排盘坐标 -> 结构化运算事实。

    ask_date: "YYYY-MM-DD"，缺省为今天（本地日期）；流日/流时与命局比对。
    ask_hour: 0-23，缺省不比对流时。

    返回（WEB_PLAN_v2 §3.2 契约）：
      ten_gods / five_elements / relations / day_luck / summary
    """
    day_master = b.day_master
    ten_gods, zhis, relations = _natal_blocks(b, hour_known=hour_known)

    # --- 五行统计 ---
    five_elements = _five_elements_block(b, hour_known=hour_known)
    counts = five_elements["counts"]
    missing = five_elements["missing"]
    strong = five_elements["strong"]
    strong_tied = five_elements["strong_tied"]

    # --- 流日 / 流时 ---
    if ask_date:
        y, m, d = (int(x) for x in ask_date.split("-"))
        dt = datetime(y, m, d, 12, 0, 0)
        dgz, _ = day_ganzhi(dt)
    else:
        # R2509（审-P3）：裸 date.today() 跟服务器本地时区走——UTC 部署
        # 下北京 0–8 点把「今天」算成昨天（voice.py/services.py 的
        # _today_cn 同口径，此处直调路径补齐）。
        today = datetime.now(timezone(timedelta(hours=8))).date()
        dgz, _ = day_ganzhi(datetime(today.year, today.month, today.day, 12, 0, 0))
    day_rel = ten_god(day_master, dgz[0])
    day_branch = []
    for i, z in enumerate(zhis):
        r = _rel_pair(dgz[1], z)
        if r:
            day_branch.append({"pos": f"{POS_NAMES[i]}支{z}", "type": r[0], "note": r[1]})
    day_luck = {
        "day_ganzhi": dgz,
        "day_master_rel": f"{dgz[0]}为日主{day_master}之{day_rel}",
        "day_branch_rels": day_branch,
        "hour_ganzhi": None, "hour_master_rel": None, "hour_branch_rels": [],
    }
    if ask_hour is not None:
        hgz = hour_ganzhi(dgz[0], ask_hour)
        hrel = ten_god(day_master, hgz[0])
        hbranch = []
        for i, z in enumerate(zhis):
            r = _rel_pair(hgz[1], z)
            if r:
                hbranch.append({"pos": f"{POS_NAMES[i]}支{z}", "type": r[0], "note": r[1]})
        day_luck.update({
            "hour_ganzhi": hgz,
            "hour_master_rel": f"{hgz[0]}为日主{day_master}之{hrel}",
            "hour_branch_rels": hbranch,
        })

    # --- summary：模板拼接（可核验，非 LLM 文本）---
    _pillar_line = (f"四柱：{b.year} {b.month} {b.day} {b.hour}" if hour_known
                    else f"三柱：{b.year} {b.month} {b.day}（时辰未知）")
    parts = [f"日主{day_master}（{GAN_ELEM[day_master]}），{_pillar_line}"]
    dist = "、".join(f"{e}{v:g}" for e, v in counts.items())
    parts.append(f"五行分布：{dist}")
    if missing:
        parts.append(f"缺{''.join(missing)}")
    if strong:
        parts.append(f"{'、'.join(strong)}偏旺")
    elif strong_tied:
        parts.append(f"{'、'.join(strong_tied)}均势（无一行独大）")
    if relations:
        parts.append("地支关系：" + "；".join(f"{r['note']}" for r in relations))
    if day_branch or day_luck["day_master_rel"]:
        dl = f"今日{dgz}：{day_luck['day_master_rel']}"
        if day_branch:
            dl += "；" + "；".join(f"{r['pos']}{r['note'].replace('合', '合')}"
                                   for r in day_branch)
        parts.append(dl)
    if day_luck.get("hour_ganzhi"):
        hl = f"流时{day_luck['hour_ganzhi']}：{day_luck['hour_master_rel']}"
        if day_luck["hour_branch_rels"]:
            hl += "；" + "；".join(f"{r['pos']}{r['note']}"
                                   for r in day_luck["hour_branch_rels"])
        parts.append(hl)

    return {
        "ten_gods": ten_gods,
        "five_elements": five_elements,
        "relations": relations,
        "day_luck": day_luck,
        # R3151：单日卡也挂年度块——「看八字」默认档此前拿不到今年
        # 基调锚，warm 侧年度行恒空（只有 life scope 有 yearly）。
        "yearly": _yearly_block(b),
        "summary": "。".join(parts) + "。",
    }


def calc_range(b: Bazi, start_date: str, end_date: str,
               ask_hour: int | None = None, hour_known: bool = True) -> dict:
    """日期范围：逐日流日/流时与命局的冲合刑害关系（纯坐标，可核验）。

    start_date / end_date: "YYYY-MM-DD"，闭区间，跨度 ≤ 31 天（防爆）。
    输出 {start, end, days:[{date, day_ganzhi, day_master_rel,
    day_branch_rels, hour_ganzhi?, hour_master_rel?, hour_branch_rels?}],
    summary}。
    """
    d0 = datetime.strptime(start_date, "%Y-%m-%d")
    d1 = datetime.strptime(end_date, "%Y-%m-%d")
    if d1 < d0:
        raise ValueError("结束的日子要排在开始之后哦")
    span = (d1 - d0).days
    # R2509（审-P3）：闭区间天数 = span+1——「≤31 天」应拒 span≥31
    # （旧 >31 让 31 天差的闭区间吐出 32 条，与文案不符）。
    if span >= 31:
        raise ValueError("一次最多看 31 天，分几段查更清楚")
    pillars = list(_natal_pillars(b, hour_known))
    zhis = [p[1] for p in pillars]
    day_master = b.day_master
    days = []
    cur = d0
    while cur <= d1:
        dgz, _ = day_ganzhi(cur)
        rel = ten_god(day_master, dgz[0])
        branch = []
        for i, z in enumerate(zhis):
            r = _rel_pair(dgz[1], z)
            if r:
                branch.append({"pos": f"{POS_NAMES[i]}支{z}", "type": r[0],
                               "note": r[1]})
        item = {
            "date": cur.strftime("%Y-%m-%d"),
            "day_ganzhi": dgz,
            "day_master_rel": f"{dgz[0]}为日主{day_master}之{rel}",
            "day_branch_rels": branch,
        }
        if ask_hour is not None:
            hgz = hour_ganzhi(dgz[0], ask_hour)
            hrel = ten_god(day_master, hgz[0])
            hbranch = []
            for i, z in enumerate(zhis):
                r = _rel_pair(hgz[1], z)
                if r:
                    hbranch.append({"pos": f"{POS_NAMES[i]}支{z}", "type": r[0],
                                    "note": r[1]})
            item.update({
                "hour_ganzhi": hgz,
                "hour_master_rel": f"{hgz[0]}为日主{day_master}之{hrel}",
                "hour_branch_rels": hbranch,
            })
        days.append(item)
        cur += timedelta(days=1)
    summary = (f"日主{day_master}，范围 {start_date}~{end_date} 共 {len(days)} 天"
               f"（{start_date} 为 {days[0]['day_ganzhi']}，"
               f"{end_date} 为 {days[-1]['day_ganzhi']}），逐日流日关系见上。")
    return {"start": start_date, "end": end_date, "days": days, "summary": summary}


def _yearly_block(b: "Bazi", now: datetime | None = None) -> dict | None:
    """R3141/R3151：年度追踪块——流年干支对日主十神 + 12 流月干支
    逐月十神（各取月中 15 号，必落该月节气窗内）。全是确定性历法
    计算，不做吉凶分档——分档归 warm 层的口径。单日/生平共用。

    R12：流年干支按八字立春界，不按公历 1 月 1 日；立春前仍属上一年。
    `now` 仅供测试注入，生产缺省取东八区当前时刻。
    """
    day_master = b.day_master
    try:
        # R3396-P2-6：裸 date.today() 跟服务器本地时区走——UTC 部署
        # 下北京跨年 8h「今年」会错一柱，与全站 _now_cn 同口径。
        _now = now or datetime.now(timezone(timedelta(hours=8)))
        if _now.tzinfo is not None:
            _now = _now.astimezone(timezone(timedelta(hours=8))).replace(tzinfo=None)
        _cy = _now.year
        _lichun = term_time(_cy, "立春") + timedelta(hours=8)
        _flow_year = _cy - 1 if _now < _lichun else _cy
        _cidx = (_flow_year - 4) % 60
        _cgz = GAN[_cidx % 10] + ZHI[_cidx % 12]
        months = []
        for _m in range(1, 13):
            try:
                _mb = compute(_cy, _m, 15, 12)
                _mgz = _mb.month
                months.append({"month": _m, "ganzhi": _mgz,
                               "gan_rel": ten_god(day_master, _mgz[0])})
            except Exception:
                pass
        # R3165：月份分档提为结构化数据——voice 行与年度海报共用
        # 同一口径（吉凶十神表只有这一份，不再双写漂移）。
        _EASY = {"正财", "偏财", "正官", "正印", "食神", "比肩"}
        easy = [f"{m['month']}月（{m['gan_rel']}）" for m in months
                if m.get("gan_rel") in _EASY][:6]
        hard = [f"{m['month']}月（{m['gan_rel']}）" for m in months
                if m.get("gan_rel") and m["gan_rel"] not in _EASY][:6]
        return {
            "year": _cy,
            "liunian_year": _flow_year,
            "ganzhi": _cgz,
            "note": (f"立春前仍属{_cgz}年" if _flow_year != _cy else ""),
            "gan_rel": ten_god(day_master, _cgz[0]),
            "months": months,
            "easy": easy,
            "hard": hard,
        }
    except Exception:
        return None


def calc_life(b: Bazi, birth_year: int, hour_known: bool = True) -> dict:
    """生平模式：大运表（起运岁数 + 每运 10 年干支 + 与日主十神）+ 流年概览。

    birth_year: 出生公历年份（用于把大运段换算成约略公历年份段）。
    输出 {qi_yun_age, dayun:[{index, start_age, end_age, pillar, gan_rel,
    year_start}], summary}。纯坐标计算（大运干支已在 bazi.meta 算好）。
    """
    day_master = b.day_master
    qi = b.meta.get("qi_yun_age")
    pillars_all = b.meta.get("dayun_pillars") or []
    # R12：bazi.meta 预生成 10 步供 0~89 岁 K 线使用；对外生平卡仍保持
    # 既有 8 步契约。
    pillars = pillars_all[:8]
    _qi_date = str(b.meta.get("qi_yun_date") or "")
    _qi_year = int(_qi_date[:4]) if len(_qi_date) >= 4 and _qi_date[:4].isdigit() else None
    dayun = []
    for k, p in enumerate(pillars):
        start_age = (qi or 0) + 10 * k
        end_age = start_age + 10
        # R12：优先用换算后的真实起运公历年；旧缓存/手造 Bazi 没有该字段时
        # 保留原四舍五入口径兜底。
        _ys = ((_qi_year + 10 * k) if _qi_year is not None
               else birth_year + int(round(start_age)))
        dayun.append({
            "index": k + 1,
            "start_age": round(start_age, 1),
            "end_age": round(end_age, 1),
            "pillar": p,
            "gan_rel": ten_god(day_master, p[0]),
            "year_start": _ys,  # 约略公历年份段起点
        })
    parts = [f"日主{day_master}，大运{'顺' if b.dayun_dir == '顺' else '逆'}排，"
             f"约 {round(qi, 1) if qi is not None else '?'} 岁起运"]
    parts.append("；".join(f"{d['pillar']}({d['start_age']}~{d['end_age']}岁)"
                           for d in dayun))
    # R2530（调研-因果层）：生平解读需要「出厂设置」层——十神与地支
    # 关系是原盘属性，没有它们 life scope 的「针对」段只能报「未现」。
    ten_gods, _zhis, relations = _natal_blocks(b, hour_known=hour_known)
    # R3141（specs/014-L3）：年度追踪块——见 _yearly_block。
    yearly = _yearly_block(b)
    return {
        "qi_yun_age": round(qi, 1) if qi is not None else None,
        # R12：精确起运公历日期（约）——只作 additive 透出；year_start 已按它换算。
        # 时辰未知时不把占位正午换算出的具体日子装作精确。
        "qi_yun_date": (_qi_date or None) if hour_known else None,
        "dayun": dayun,
        "yearly": yearly,
        "ten_gods": ten_gods,
        "relations": relations,
        # R2350b（R98-P0-2）：五行是盘本体属性，不分 scope——
        # warm 层（one_liner/energy_card）依赖它，缺了会落「五行挺匀」
        # 兜底与同一盘当日判词自相矛盾。
        "five_elements": _five_elements_block(b, hour_known=hour_known),
        "summary": "。".join(parts) + "。",
    }


def calc_kline(b: "Bazi", birth_year: int) -> dict | None:
    """R3393 流年K线：0~89 岁每年一根蜡烛——大运底色 + 流年十神
    + 流年支 × 日支冲合刑害 + 太岁/换运标记。纯坐标计算、全确定性。

    分档口径（写死可核对，与 _yearly_block 同一份顺组表）：
      流年天干十神 ∈ 顺组 {正财,偏财,正官,正印,食神,比肩} → +1，否则 −1
      所跨大运天干十神 ∈ 顺组 → +1，否则 −1（未起运段不给分）
      流年支 × 日支：六合 → +1；六冲/相刑/相害/相破 → −1
      流年支 × 年支（太岁系）：同支 → flag 本命年；六冲 → 冲太岁 −1；
        刑/害/破 → flag 犯太岁（扣分只走日支链，太岁只标注——
        犯太岁主「宜守」不是「必凶」）
      换运：周岁 ≈ 起运后逢十年界 → flag 换运（提示期，不扣分）
    """
    try:
        day_master = b.day_master
        day_zhi = (b.day or "  ")[1]
        year_zhi = (b.year or "  ")[1]
        qi = b.meta.get("qi_yun_age") or 0
        pillars = b.meta.get("dayun_pillars") or []
        easy = {"正财", "偏财", "正官", "正印", "食神", "比肩"}
        candles = []
        for age in range(0, 90):
            y = birth_year + age
            idx = (y - 4) % 60
            gz = GAN[idx % 10] + ZHI[idx % 12]
            tg = ten_god(day_master, gz[0])
            score = 1 if tg in easy else -1
            dy_pillar = ""
            dy_off = age - qi
            if pillars and dy_off >= 0:
                dk = min(int(dy_off // 10), len(pillars) - 1)
                dy_pillar = pillars[dk]
                score += 1 if ten_god(day_master, dy_pillar[0]) in easy else -1
            rel = _rel_pair(gz[1], day_zhi)
            if rel:
                score += 1 if rel[0] == "六合" else -1
            flags = []
            if gz[1] == year_zhi:
                flags.append("本命年")
            elif CHONG.get(gz[1]) == year_zhi:
                flags.append("冲太岁")
                score -= 1
            elif ((gz[1], year_zhi) in XING or (year_zhi, gz[1]) in XING
                  or XIANG_HAI.get(gz[1]) == year_zhi
                  or XIANG_PO.get(gz[1]) == year_zhi):
                flags.append("犯太岁")
            b_off = int(round(dy_off))
            if (pillars and b_off > 0 and b_off % 10 == 0
                    and b_off // 10 < len(pillars)):
                flags.append("换运")
            candles.append({"age": age, "year": y, "ganzhi": gz,
                            "gan_rel": tg, "dayun": dy_pillar,
                            "score": score, "flags": flags})
        # R3396-P2-6：同上——「今年」跟北京时区，不跟服务器本地。
        this_age = datetime.now(timezone(timedelta(hours=8))).year - birth_year
        # 顺段/难段：连续 ≥5 年同符号段摘成区间榜，读着有节奏
        segs = []
        seg_start, seg_sign = 0, None
        for c in candles:
            s = 1 if c["score"] > 0 else (-1 if c["score"] < 0 else 0)
            if s != seg_sign:
                if seg_sign is not None and seg_start is not None:
                    segs.append((seg_start, c["age"] - 1, seg_sign))
                seg_start, seg_sign = c["age"], s
        if seg_sign is not None:
            segs.append((seg_start, candles[-1]["age"], seg_sign))
        easy_segs = [{"a": s0, "b": s1} for s0, s1, sg in segs
                     if sg > 0 and s1 - s0 >= 4]
        hard_segs = [{"a": s0, "b": s1} for s0, s1, sg in segs
                     if sg < 0 and s1 - s0 >= 4]
        return {"birth_year": birth_year,
                "qi_yun_age": round(qi, 1) if qi is not None else None,
                "candles": candles,
                "this_age": max(0, this_age),
                "easy_segs": easy_segs[:4],
                "hard_segs": hard_segs[:4]}
    except Exception:
        return None


if __name__ == "__main__":
    # 自检：文档 §7.1 已知八字手工核对
    # 找一个庚辰日出生的人：日主庚，年干甲 → 偏财；子午冲案例另造。
    b = Bazi(year="甲子", month="丙寅", day="庚辰", hour="丙子",
             day_master="庚", nayin=["海中金", "炉中火", "白蜡金", "涧下水"],
             dayun_dir="顺")
    c = calc(b, ask_date="2024-05-01", ask_hour=10)
    import json
    print(json.dumps(c, ensure_ascii=False, indent=1))
    # 断言：庚 见 甲 = 偏财
    assert ten_god("庚", "甲") == "偏财", ten_god("庚", "甲")
    # 庚 见 丙 = 七杀（丙火克庚金，同阳）
    assert ten_god("庚", "丙") == "七杀", ten_god("庚", "丙")
    # 庚 见 壬 = 食神（庚生壬，同阳）
    assert ten_god("庚", "壬") == "食神", ten_god("庚", "壬")
    print("十神断言 OK")
