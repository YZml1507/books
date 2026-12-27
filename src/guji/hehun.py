"""hehun — 八字合婚（R121b，D-167b）：两人八字的六冲/六合/日主五行/桃花支比较。

纯坐标计算，规则写死可核验，不生成解读文本、不作吉凶断言（照 R111b
桃花运 / R112b 塔罗先例：功能静态数据非语料，不触碰"生成文本入库"红线）。
固定两人生日 → 固定输出，可命令复验。

比较维度（传统定式，写死表）：
- 年支六冲：子午、丑未、寅申、卯酉、辰戌、巳亥
- 年支六合：子丑、寅亥、卯戌、辰酉、巳申、午未
- 日主五行：男/女日干五行（木火土金水）
- 桃花支重叠：复用 taohua 咸池（年支三合局查桃花支）
- 天干五合（R204b，D-257b）：甲己/乙庚/丙辛/丁壬/戊癸——两人日干相合
- 日主十神互见（R204b）：复用 bazi_calc.ten_god，双向互看
"""

from __future__ import annotations

from dataclasses import dataclass, field

from .bazi import Bazi
from .bazi_calc import ten_god
from .taohua import compute as taohua_compute

# 年支六冲（传统定式，写死可核验）
SIX_CLASH: dict[str, str] = {
    "子": "午", "午": "子", "丑": "未", "未": "丑",
    "寅": "申", "申": "寅", "卯": "酉", "酉": "卯",
    "辰": "戌", "戌": "辰", "巳": "亥", "亥": "巳",
}
# 年支六合
SIX_COMBINE: dict[str, str] = {
    "子": "丑", "丑": "子", "寅": "亥", "亥": "寅",
    "卯": "戌", "戌": "卯", "辰": "酉", "酉": "辰",
    "巳": "申", "申": "巳", "午": "未", "未": "午",
}
# R233u（R53-P1-3）：三合局半合——同一局里任取两支即半合
# （巳酉丑金局的 巳×酉 此前被判「无冲合」）。
_HALF_GROUPS = (("申", "子", "辰"), ("寅", "午", "戌"),
                ("巳", "酉", "丑"), ("亥", "卯", "未"))


def half_combine(za, zb):
    return any(za in g and zb in g and za != zb for g in _HALF_GROUPS)


# R3308（审-低5）：相害/相刑/相破——合婚传统三面此前全缺，
# 「年支无冲无合」的盘子其实可能带害/刑/破而不报。权重均低于
# 冲/合（传统判词里它们是次级因素），只进 notes 不进布尔旗。
_SIX_HARM = (("子", "未"), ("丑", "午"), ("寅", "巳"),
             ("卯", "辰"), ("申", "亥"), ("酉", "戌"))
_XING_PAIRS = (("子", "卯"),)                       # 无礼之刑（互刑对）
_XING_TRIPLES = (("寅", "巳", "申"), ("丑", "戌", "未"))   # 三刑组内任两支成刑
_XING_SELF = ("辰", "午", "酉", "亥")               # 自刑：同支相逢
_SIX_BREAK = (("子", "酉"), ("丑", "辰"), ("寅", "亥"),
              ("卯", "午"), ("巳", "申"), ("未", "戌"))


def _in_pairs(pair_set, za, zb) -> bool:
    return (za, zb) in pair_set or (zb, za) in pair_set


def is_harm(za, zb) -> bool:
    """六害：互害 6 对。"""
    return _in_pairs(_SIX_HARM, za, zb)


def is_xing(za, zb) -> bool:
    """相刑：子卯互刑 / 寅巳申·丑戌未三刑组内任两支 / 辰午酉亥自刑。"""
    if _in_pairs(_XING_PAIRS, za, zb):
        return True
    if any(za in g and zb in g and za != zb for g in _XING_TRIPLES):
        return True
    return za == zb and za in _XING_SELF


def is_break(za, zb) -> bool:
    """六破：互破 6 对。"""
    return _in_pairs(_SIX_BREAK, za, zb)


# 天干五行
GAN_ELEMENT: dict[str, str] = {
    "甲": "木", "乙": "木", "丙": "火", "丁": "火", "戊": "土",
    "己": "土", "庚": "金", "辛": "金", "壬": "水", "癸": "水",
}
# 五行相生（传统定式）：木→火→土→金→水→木
_SHENG: dict[str, str] = {"木": "火", "火": "土", "土": "金", "金": "水", "水": "木"}

# 天干五合（R204b，D-257b，传统定式写死）：甲己化土/乙庚化金/丙辛化水/
# 丁壬化木/戊癸化火。两人日干构成五合 → 传统上主「天生有缘、互相吸引」。
GAN_HE: dict[str, str] = {
    "甲": "己", "己": "甲", "乙": "庚", "庚": "乙",
    "丙": "辛", "辛": "丙", "丁": "壬", "壬": "丁", "戊": "癸", "癸": "戊",
}
# R219b（P1-4）：全局清掉「仅坐标事实，不作断言」免责套话——改成轻松口吻的
# 传统说法标注（用户明确禁用免责声明；娱乐定位由 voice.BADGE 统一承担）。
_GAN_HE_NOTE = "日干五合：传统说法里这叫天生合得来，互相吸引"
GAN_CHONG: dict[str, str] = {
    "甲": "庚", "庚": "甲", "乙": "辛", "辛": "乙",
    "丙": "壬", "壬": "丙", "丁": "癸", "癸": "丁",
}
_GAN_CHONG_NOTE = "日干相冲：传统说法里叫天生气场互顶，处久了容易顶牛，权重轻"
_GOD_NOTE = "互看：{}眼里的{}带「{}」的能量，{}眼里的{}带「{}」的能量"

# 写死说明文字（非生成，照 huangli YIJI 先例）
# R3088（specs/010）：notes 是坐标层说明——判词/剧本/处方全在
# warm_hehun，这里只报信号本身，不再写「磨合期长一点但不是不能处」
# 「靠你们自己写」式软判词（用户点名消灭的两句原文）。
_NOTE_CLASH = "年支六冲：传统判词属根基相冲，家庭衔接面易顶"
_NOTE_COMBINE = "年支六合：传统上主生肖相合，根基层顺"
_NOTE_DAY_WX = "日主五行相生：一方能量天然托着另一方"
_NOTE_DAY_WX_CLASH = "日主五行相克：相克就是相克，具体磨在哪个生活面见判词段"
# R230a-7（R13-P0-2）：同五行是比和/同气，不是相克——此前火×火 也被
# 归入相克分支（约 20% 组合中招）。
_NOTE_DAY_WX_SAME = "日主同气相属：同类元素像照镜子，合拍来得快，顶撞也镜像"
_NOTE_PEACH = "桃花支重叠：两个人的缘分信号同频"


@dataclass
class Hehun:
    year_zhi_a: str                  # 男年支
    year_zhi_b: str                  # 女年支
    clash: bool                      # 年支六冲
    combine: bool                    # 年支六合
    day_gz_a: str                    # 男日柱
    day_gz_b: str                    # 女日柱
    day_wx_a: str                    # 男日主五行
    day_wx_b: str                    # 女日主五行
    day_wx_sheng: bool               # 日主五行相生（a 生 b 或 b 生 a）
    peach_a: str                     # 男桃花支
    peach_b: str                     # 女桃花支
    peach_same: bool                 # 桃花支重叠
    gan_he: bool = False             # 日干五合（R204b）
    gan_chong: bool = False          # 日干相冲（戊己居中无冲）
    god_a_sees_b: str = ""           # 甲日干见乙日干十神（R204b）
    god_b_sees_a: str = ""           # 乙日干见甲日干十神（R204b）
    gender_a: str = ""               # 甲性别（F-004 动态标签）
    gender_b: str = ""               # 乙性别（F-004 动态标签）
    day_wx_same: bool = False        # R230a-7：日主同五行（比和/同气）
    day_zhi_a: str = ""              # R233u（R53-P1-3）：日支（夫妻宫）
    day_zhi_b: str = ""
    day_zhi_rel: str = ""            # '冲'|'合'|'半合'|''
    nayin_a: str = ""                # 年命纳音（如「路旁土」）
    nayin_b: str = ""
    nayin_rel: str = ""              # '比和'|'相生'|'相克'|''
    year_zhi_rel: str = ""           # R233u：'半合'（年支半合）
    # R3333（审-高3）：害/刑/破三面布尔旗——此前只进 notes 文字，
    # 分数与硬伤清单都够不着，同屏「相刑」与「上等合拍」并存。
    year_harm: bool = False          # 年支相害
    year_xing: bool = False          # 年支相刑
    year_break: bool = False         # 年支相破
    day_harm: bool = False           # 日支相害（夫妻宫）
    day_xing: bool = False           # 日支相刑（夫妻宫）
    day_break: bool = False          # 日支相破（夫妻宫）
    notes: list[str] = field(default_factory=list)

    def render(self) -> str:
        # R233w（R53-P3-2）：性别缺省/非二元时不再默认落「男」，
        # 用坐标名（甲方/乙方）做中性标签。
        ga = self.gender_a if self.gender_a in ("男", "女") else "甲方"
        gb = self.gender_b if self.gender_b in ("男", "女") else "乙方"
        parts = [f"{ga} {self.day_gz_a}（日主{self.day_wx_a}）· {gb} {self.day_gz_b}（日主{self.day_wx_b}）"]
        parts.append(f"年支 {self.year_zhi_a}/{self.year_zhi_b}：" +
                     ("六冲" if self.clash else ("六合" if self.combine
                      else ("半合" if self.year_zhi_rel == "半合" else "无冲合"))))
        if self.day_zhi_rel:
            parts.append(f"日支（夫妻宫）{self.day_zhi_a}/{self.day_zhi_b}："
                         f"{self.day_zhi_rel}")
        # R3333（审-高3）：render 与 notes/分数同口径——害/刑/破
        # 此前只在 notes 出，坐标行与判词打架。
        _sub_y = (["相害"] * self.year_harm + ["相刑"] * self.year_xing +
                  ["相破"] * self.year_break)
        _sub_d = (["相害"] * self.day_harm + ["相刑"] * self.day_xing +
                  ["相破"] * self.day_break)
        if _sub_y:
            parts.append("年支次级：" + "、".join(_sub_y))
        if _sub_d:
            parts.append("日支次级：" + "、".join(_sub_d))
        if self.nayin_rel:
            parts.append(f"年命纳音 {self.nayin_a}/{self.nayin_b}："
                         f"{self.nayin_rel}")
        parts.append("日主五行：" + ("相生" if self.day_wx_sheng
                                   else ("比和" if self.day_wx_same else "相克")))
        if self.gan_he:
            parts.append("日干五合")
        if self.gan_chong:
            parts.append("日干相冲")
        if self.god_a_sees_b:
            parts.append(f"十神互见 {self.god_a_sees_b}/{self.god_b_sees_a}")
        parts.append(f"桃花支 {self.peach_a}/{self.peach_b}：" + ("重叠" if self.peach_same else "不同"))
        if self.notes:
            parts.append("；".join(self.notes))
        return "　".join(parts)


def compute(b_a: Bazi, b_b: Bazi) -> Hehun:
    """主入口：两人八字 → 合婚坐标比较（纯计算）。"""
    za, zb = b_a.year[1], b_b.year[1]
    clash = SIX_CLASH.get(za) == zb
    combine = SIX_COMBINE.get(za) == zb
    half = (not clash) and (not combine) and half_combine(za, zb)
    # R233u（R53-P1-3）：日支（夫妻宫，合婚最核心的一支）此前完全没进
    # 任何比较维度。
    dza, dzb = b_a.day[1], b_b.day[1]
    dz_clash = SIX_CLASH.get(dza) == dzb
    dz_combine = SIX_COMBINE.get(dza) == dzb
    dz_rel = ("冲" if dz_clash else "合" if dz_combine
              else "半合" if half_combine(dza, dzb) else "")
    # 年命纳音（传统合婚维度之一）：取末字为五行
    na = (b_a.nayin or [""])[0]; nb = (b_b.nayin or [""])[0]
    ea, eb = na[-1:] if na else "", nb[-1:] if nb else ""
    nayin_rel = ("比和" if ea and ea == eb
                 else "相生" if ea and (_SHENG.get(ea) == eb
                                        or _SHENG.get(eb) == ea)
                 else "相克" if ea and eb else "")
    wxa, wxb = GAN_ELEMENT[b_a.day[0]], GAN_ELEMENT[b_b.day[0]]
    # R230a-7（R13-P0-2）：同元素先判比和——同五行不落入相生表，此前
    # 直接掉进「相克」分支（火×火 → 「相克」）。
    same = wxa == wxb
    sheng = (not same) and (_SHENG.get(wxa) == wxb or _SHENG.get(wxb) == wxa)
    ta, tb = taohua_compute(b_a), taohua_compute(b_b)
    pa, pb = ta.peach_zhi, tb.peach_zhi
    peach_same = pa == pb
    # R204b（D-257b）：天干五合 + 日主十神互见（yinyuan skill 融入）
    gan_he = GAN_HE.get(b_a.day[0]) == b_b.day[0]
    gan_chong = GAN_CHONG.get(b_a.day[0]) == b_b.day[0]
    god_ab = ten_god(b_a.day[0], b_b.day[0])
    god_ba = ten_god(b_b.day[0], b_a.day[0])

    notes: list[str] = []
    if clash:
        notes.append(_NOTE_CLASH)
    if combine:
        notes.append(_NOTE_COMBINE)
    if half:
        notes.append("年支半合：三分合意，不是最强的合")
    # R3308（审-低5）：年支害/刑/破次级因素补报（与冲/合不互斥——
    # 卯辰既相害又可能同宫半合，传统判词两头都算）。
    if is_harm(za, zb):
        notes.append("年支相害：传统上属根基小磕绊，权重轻于冲")
    if is_xing(za, zb):
        notes.append("年支相刑：传统上属根基摩擦，权重轻于冲")
    if is_break(za, zb):
        notes.append("年支相破：传统上属根基小磨损，权重轻于冲")
    if dz_rel == "冲":
        notes.append("日支相冲：夫妻宫相顶，传统合婚权重最高的一支扣分项")
    elif dz_rel == "合":
        notes.append("日支六合：夫妻宫相合，传统上最看重的一支对上了")
    elif dz_rel == "半合":
        notes.append("日支半合：夫妻宫有合意，相处里有天然的合拍")
    # 夫妻宫次级因素同口径补报
    _d_harm, _d_xing, _d_break = (is_harm(dza, dzb), is_xing(dza, dzb),
                                is_break(dza, dzb))
    _y_harm, _y_xing, _y_break = (is_harm(za, zb), is_xing(za, zb),
                                is_break(za, zb))
    if _d_harm:
        notes.append("日支相害：夫妻宫小磕绊，传统上属次级扣分")
    if _d_xing:
        notes.append("日支相刑：夫妻宫有摩擦位，传统上属次级扣分")
    if _d_break:
        notes.append("日支相破：夫妻宫小磨损，传统上属次级扣分")
    if nayin_rel == "比和":
        notes.append("年命纳音同命：同气相属，底色相近")
    elif nayin_rel == "相生":
        notes.append(f"年命纳音相生（{na}与{nb}），传统上主互相滋养")
    elif nayin_rel == "相克":
        notes.append(f"年命纳音相克（{na}与{nb}），命底小名也对冲，权重轻")
    notes.append(_NOTE_DAY_WX_SAME if same
                 else (_NOTE_DAY_WX if sheng else _NOTE_DAY_WX_CLASH))
    if gan_he:
        notes.append(_GAN_HE_NOTE)
    if gan_chong:
        notes.append(_GAN_CHONG_NOTE)
    if god_ab and god_ba:
        notes.append(_GOD_NOTE.format(
            b_a.day[0], b_b.day[0], god_ab, b_b.day[0], b_a.day[0], god_ba))
    if peach_same:
        notes.append(_NOTE_PEACH)
    if not notes:
        notes.append("盘面坐标层无冲无合：书上说平淡局，判词见上面段落")

    return Hehun(
        year_zhi_a=za, year_zhi_b=zb, clash=clash, combine=combine,
        day_gz_a=b_a.day, day_gz_b=b_b.day,
        day_wx_a=wxa, day_wx_b=wxb, day_wx_sheng=sheng,
        peach_a=pa, peach_b=pb, peach_same=peach_same,
        day_wx_same=same,
        day_zhi_a=dza, day_zhi_b=dzb, day_zhi_rel=dz_rel,
        nayin_a=na, nayin_b=nb, nayin_rel=nayin_rel,
        year_zhi_rel="半合" if half else "",
        year_harm=_y_harm, year_xing=_y_xing, year_break=_y_break,
        day_harm=_d_harm, day_xing=_d_xing, day_break=_d_break,
        gan_he=gan_he, gan_chong=gan_chong,
        god_a_sees_b=god_ab, god_b_sees_a=god_ba,
        gender_a=getattr(b_a, "gender", ""), gender_b=getattr(b_b, "gender", ""),
        notes=notes,
    )


def dayun_relation(b_a: Bazi, birth_a: int, b_b: Bazi, birth_b: int) -> list[dict]:
    """大运冲合应期（R138b，D-184b）：两人大运逐运比较地支冲合。

    复用 `bazi_calc.calc_life` 的两人大运表（每运 10 年 + year_start 约略
    公历年份段起点），同 index 逐运比较（复用 SIX_CLASH/SIX_COMBINE 静态
    表）。纯坐标计算，固定两人生日 → 固定应期，可命令复验。
    实测（命令实跑）：1990-05-15 男 vs 1992-08-20 女 → 8 运全部"合"
    （壬午×丁未 1997 … 己丑×庚子 2067）。
    """
    from .bazi_calc import calc_life

    la = calc_life(b_a, birth_a)["dayun"]
    lb = calc_life(b_b, birth_b)["dayun"]
    out: list[dict] = []
    # R233u（R53-P2-2）：按年份窗口对齐而非 zip 序号——两人起运年龄
    # 不同时，序号配对会把相差数年的两段运拿来比冲合。
    # R12：旧实现只取甲运起点落在乙哪步运里，甲乙互换结果会翻转，也会
    # 漏掉同两段大运长达数年的真实重叠。改为对称区间重叠；重叠不足 2
    # 年视为擦边，不拿来做应期判断。
    for da in la:
        ya = da.get("year_start")
        if ya is None:
            continue
        for db in lb:
            yb = db.get("year_start")
            if yb is None:
                continue
            overlap_start = max(ya, yb)
            overlap_end = min(ya + 10, yb + 10)
            if overlap_end - overlap_start < 2:
                continue
            za, zb = da["pillar"][1], db["pillar"][1]
            if SIX_CLASH.get(za) == zb:
                rel = "冲"
            elif SIX_COMBINE.get(za) == zb:
                rel = "合"
            else:
                continue
            out.append({
                "index": da["index"],
                "pillar_a": da["pillar"], "pillar_b": db["pillar"],
                "relation": rel,
                "year_start": overlap_start,
                "year_end": overlap_end,
                "start_age_a": da["start_age"], "end_age_a": da["end_age"],
                # R232c（contract 闸抓出）：乙侧岁数此前没随响应回吐——
                # 前端「约几岁」列读不到恒显 '—'。
                "start_age_b": db["start_age"], "end_age_b": db["end_age"],
            })
    out.sort(key=lambda d: (d["year_start"], d["index"]))
    return out
